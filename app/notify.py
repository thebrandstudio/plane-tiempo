"""Correos: timer olvidado, día sin registro y resumen semanal. Corre en un hilo dentro del servicio."""
import html
import logging
import smtplib
import ssl
import threading
import time
from datetime import date, datetime, timedelta
from email.message import EmailMessage

from . import config, db, reports

log = logging.getLogger("tiempo.notify")


# ---------- envío ----------
def send(to: list[str], subject: str, body_html: str) -> bool:
    if not config.SMTP_HOST or not to:
        log.warning("Correo omitido (sin SMTP_HOST o sin destinatarios): %s", subject)
        return False
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = config.SMTP_FROM
    msg["To"] = ", ".join(to)
    msg.set_content("Este correo requiere un cliente con soporte HTML.")
    msg.add_alternative(body_html, subtype="html")
    try:
        if config.SMTP_SECURITY == "ssl":
            s = smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, context=ssl.create_default_context(), timeout=30)
        else:
            s = smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=30)
            if config.SMTP_SECURITY == "starttls":
                s.starttls(context=ssl.create_default_context())
        with s:
            if config.SMTP_USER:
                s.login(config.SMTP_USER, config.SMTP_PASSWORD)
            s.send_message(msg)
        log.info("Correo enviado a %s: %s", to, subject)
        return True
    except Exception:
        log.exception("Error al enviar correo: %s", subject)
        return False


def _wrap(title: str, inner: str) -> str:
    return f"""<div style="font-family:Helvetica,Arial,sans-serif;color:#1f2937;max-width:640px">
<h2 style="font-size:18px;margin:0 0 12px">{html.escape(title)}</h2>{inner}
<p style="color:#6b7280;font-size:12px;margin-top:24px">Registro de tiempo · thebrandstudio®</p></div>"""


def _link(path: str, text: str) -> str:
    return f'<a href="{config.PUBLIC_URL}{path}" style="color:#3f76ff">{html.escape(text)}</a>'


# ---------- reglas ----------
def check_forgotten(now: datetime) -> None:
    late_h, late_m = config.hhmm(config.FORGOTTEN_LATE_TIME)
    local = now.astimezone(config.TZ)
    is_late = (local.hour, local.minute) >= (late_h, late_m)
    users = db.users()
    for e in db.running_all():
        if e["forgotten_notified"]:
            continue
        elapsed_h = (now - db.parse(e["started_at"])).total_seconds() / 3600
        if elapsed_h < config.FORGOTTEN_MAX_HOURS and not (is_late and elapsed_h >= 0.5):
            continue
        u = users.get(e["user_id"])
        if not u:
            continue
        started = db.parse(e["started_at"]).astimezone(config.TZ).strftime("%d/%m %H:%M")
        what = html.escape(f"{e['issue_key'] or ''} {e['issue_name'] or ''}".strip())
        inner = (f"<p>Hola {html.escape(u['name'])}, tu timer sigue corriendo desde el <b>{started}</b> "
                 f"({elapsed_h:.1f} h) en <b>{what}</b>.</p>"
                 f"<p>Si ya terminaste, detenlo y corrige la duración en "
                 f"{_link('/tiempo/', 'Mis registros')} para no inflar las horas del proyecto.</p>")
        if send([u["email"]], f"⏱ Timer olvidado: {e['issue_key'] or 'Plane'}", _wrap("Timer olvidado", inner)):
            db.mark_forgotten(e["id"])


def check_auto_stop(now: datetime) -> None:
    """Detiene a la hora AUTO_STOP_TIME los timers iniciados antes de esa hora y avisa por correo.

    Los timers iniciados después (trabajo nocturno) no se tocan hasta el corte del día siguiente;
    para esos queda el aviso de timer olvidado por duración.
    """
    if not config.AUTO_STOP_TIME:
        return
    h, m = config.hhmm(config.AUTO_STOP_TIME)
    local = now.astimezone(config.TZ)
    cutoff = local.replace(hour=h, minute=m, second=0, microsecond=0)
    if local < cutoff:
        return
    users = db.users()
    label = f"detenido automáticamente a las {config.AUTO_STOP_TIME}"
    for e in db.running_all():
        if db.parse(e["started_at"]) >= cutoff:
            continue
        closed = db.auto_stop(e["id"], cutoff, label)
        if not closed:
            continue
        u = users.get(e["user_id"])
        if not u:
            continue
        started = db.parse(e["started_at"]).astimezone(config.TZ).strftime("%d/%m %H:%M")
        what = html.escape(f"{e['issue_key'] or ''} {e['issue_name'] or ''}".strip())
        inner = (f"<p>Hola {html.escape(u['name'])}, tu timer en <b>{what}</b> seguía corriendo y se detuvo "
                 f"automáticamente a las <b>{config.AUTO_STOP_TIME}</b>.</p>"
                 f"<p>Quedó registrado desde el {started}: <b>{reports.fmt_hm(closed['seconds'] or 0)}</b>.</p>"
                 f"<p>Si dejaste de trabajar antes, corrige la duración en {_link('/tiempo/', 'Mis registros')} "
                 f"para no inflar las horas del proyecto.</p>")
        send([u["email"]], f"⏹ Timer detenido automáticamente: {e['issue_key'] or 'Plane'}",
             _wrap("Timer detenido automáticamente", inner))


def project_without_key_member(item: dict) -> None:
    """Avisa una vez por proyecto que la cuenta de la API key no es miembro (en segundo plano)."""
    pid = item["project_id"]
    if db.meta_get(f"proj_sin_key:{pid}"):
        return
    db.meta_set(f"proj_sin_key:{pid}", db.iso(db.now_utc()))
    name = html.escape(item.get("project_name") or pid)
    inner = (f"<p>Se registró tiempo en el proyecto <b>{name}</b>, pero la cuenta dueña de la API key "
             f"no es miembro de ese proyecto.</p>"
             f"<p>El registro funciona igual (se identificó con la sesión de la persona) y el reporte usa los "
             f"nombres guardados al registrar. Para que los módulos y etiquetas se mantengan al día, agrega a "
             f"{html.escape(config.BOT_EMAIL or 'esa cuenta')} como miembro del proyecto en Plane → Settings → Members.</p>")
    bot = config.BOT_EMAIL or "la cuenta de la API key"
    threading.Thread(target=send, args=(config.ADMIN_EMAILS, f"Plane: agrega {bot} al proyecto {item.get('project_name') or ''}",
                                        _wrap("Proyecto sin acceso de la API key", inner)), daemon=True).start()


def is_workday(d: date) -> bool:
    return d.weekday() < 5 and d.isoformat() not in config.HOLIDAYS


def check_day_without_log(now: datetime) -> None:
    local = now.astimezone(config.TZ)
    today = local.date()
    if not is_workday(today) or (local.hour, local.minute) < config.hhmm(config.DAY_END_TIME):
        return
    if db.meta_get("day_notice") == today.isoformat():
        return
    db.meta_set("day_notice", today.isoformat())
    a, b = reports.local_range(today, today)
    for email in config.TEAM_EMAILS:
        u = db.user_by_email(email)
        if u and db.seconds_between(u["id"], a, b) > 0:
            continue
        name = html.escape(u["name"]) if u else ""
        inner = (f"<p>Hola {name}, hoy no hay horas registradas a tu nombre.</p>"
                 f"<p>Si trabajaste en algún elemento, agrégalo desde el botón ⏱ en Plane "
                 f"(opción <b>+ manual</b>) o revisa {_link('/tiempo/', 'Mis registros')}.</p>")
        send([email], "⏱ Hoy no registraste horas", _wrap("Día sin registro", inner))


def _table(headers: list[str], rows: list[list[str]]) -> str:
    th = "".join(f'<th style="text-align:left;padding:6px 8px;border-bottom:2px solid #e5e7eb">{html.escape(h)}</th>'
                 for h in headers)
    trs = "".join("<tr>" + "".join(f'<td style="padding:6px 8px;border-bottom:1px solid #f3f4f6">{html.escape(c)}</td>'
                                   for c in r) + "</tr>" for r in rows)
    return f'<table style="border-collapse:collapse;width:100%;font-size:14px"><tr>{th}</tr>{trs}</table>'


def weekly_summary_html(start: date, end: date) -> tuple[str, str]:
    by_project = reports.build(start, end, ["project"])
    by_module = reports.build(start, end, ["project", "module"])
    by_user = reports.build(start, end, ["user"])
    title = f"Resumen de horas · {start.strftime('%d/%m')} al {end.strftime('%d/%m/%Y')}"
    if not by_project["entries"]:
        inner = "<p>No hubo horas registradas la semana pasada.</p>"
    else:
        inner = (f"<p>Total: <b>{reports.fmt_hm(by_project['total_seconds'])}</b> "
                 f"en {by_project['entries']} registros.</p>"
                 "<h3 style='font-size:15px'>Por proyecto</h3>"
                 + _table(["Proyecto", "Horas"], [[g["keys"][0], reports.fmt_hm(g["seconds"])]
                                                   for g in by_project["rows"]])
                 + "<h3 style='font-size:15px'>Por proyecto y módulo</h3>"
                 + _table(["Proyecto", "Módulo", "Horas"], [[g["keys"][0], g["keys"][1], reports.fmt_hm(g["seconds"])]
                                                            for g in by_module["rows"]])
                 + "<h3 style='font-size:15px'>Por persona</h3>"
                 + _table(["Persona", "Horas"], [[g["keys"][0], reports.fmt_hm(g["seconds"])]
                                                 for g in by_user["rows"]])
                 + f"<p style='margin-top:16px'>Detalle y CSV: "
                   f"{_link(f'/tiempo/reporte?from={start}&to={end}', 'abrir reporte')}</p>")
    return title, _wrap(title, inner)


def check_weekly(now: datetime) -> None:
    local = now.astimezone(config.TZ)
    if local.weekday() != 0 or (local.hour, local.minute) < config.hhmm(config.WEEKLY_TIME):
        return
    week_tag = local.date().isoformat()
    if db.meta_get("weekly") == week_tag:
        return
    db.meta_set("weekly", week_tag)
    end = local.date() - timedelta(days=1)       # domingo
    start = end - timedelta(days=6)              # lunes anterior
    title, body = weekly_summary_html(start, end)
    send(config.REPORT_EMAILS, f"📊 {title}", body)


# ---------- bucle ----------
def _loop() -> None:
    log.info("Programador de notificaciones activo")
    while True:
        now = db.now_utc()
        for enabled, fn in ((True, check_auto_stop),
                            (config.NOTIFY_FORGOTTEN, check_forgotten),
                            (config.NOTIFY_DAY, check_day_without_log),
                            (config.NOTIFY_WEEKLY, check_weekly)):
            if not enabled:
                continue
            try:
                fn(now)
            except Exception:
                log.exception("Error en %s", fn.__name__)
        time.sleep(60)


def start_scheduler() -> None:
    if config.SCHEDULER_ENABLED:
        threading.Thread(target=_loop, name="tiempo-scheduler", daemon=True).start()
