"""Correos: timer olvidado, día sin registro y resumen semanal. Corre en un hilo dentro del servicio."""
import html
import logging
import smtplib
import ssl
import threading
import time
from datetime import date, datetime, timedelta
from email.message import EmailMessage

from . import config, db, emails, reports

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
        started = db.parse(e["started_at"]).astimezone(config.TZ).strftime("%d/%m · %H:%M")
        subject, body = emails.timer_forgotten(u["name"], e["issue_key"] or "", e["issue_name"] or "", started,
                                               reports.fmt_hm(int(elapsed_h * 3600)))
        if send([u["email"]], subject, body):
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
        started = db.parse(e["started_at"]).astimezone(config.TZ).strftime("%d/%m · %H:%M")
        subject, body = emails.timer_auto_stopped(u["name"], e["issue_key"] or "", e["issue_name"] or "", started,
                                                  reports.fmt_hm(closed["seconds"] or 0), config.AUTO_STOP_TIME)
        send([u["email"]], subject, body)


def project_without_key_member(item: dict) -> None:
    """Avisa una vez por proyecto que la cuenta de la API key no es miembro (en segundo plano)."""
    pid = item["project_id"]
    if db.meta_get(f"proj_sin_key:{pid}"):
        return
    db.meta_set(f"proj_sin_key:{pid}", db.iso(db.now_utc()))
    bot = config.BOT_EMAIL or "la cuenta técnica"
    members = f"{config.PUBLIC_URL}/{config.PLANE_WORKSPACE}/projects/{pid}/settings/members"
    subject, body = emails.project_needs_bot(item.get("project_name") or pid, bot, members, reason="no_access")
    threading.Thread(target=send, args=(config.ADMIN_EMAILS, subject, body), daemon=True).start()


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
        subject, body = emails.day_without_log(u["name"] if u else "", fecha_larga(today))
        send([email], subject, body)


MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def fecha_larga(d: date) -> str:
    return f"{DIAS[d.weekday()]} {d.day} de {MESES[d.month - 1]}"


def periodo(start: date, end: date) -> str:
    if start.month == end.month:
        return f"{start.day} al {end.day} de {MESES[end.month - 1]}"
    return f"{start.day} de {MESES[start.month - 1]} al {end.day} de {MESES[end.month - 1]}"


def weekly_summary_html(start: date, end: date) -> tuple[str, str]:
    by_project = reports.build(start, end, ["project"])
    by_module = reports.build(start, end, ["project", "module"])
    by_user = reports.build(start, end, ["user"])
    hm = reports.fmt_hm
    return emails.weekly_summary(
        periodo(start, end), hm(by_project["total_seconds"]), by_project["entries"],
        [[g["keys"][0], hm(g["seconds"])] for g in by_project["rows"]],
        [[g["keys"][0], g["keys"][1], hm(g["seconds"])] for g in by_module["rows"]],
        [[g["keys"][0], hm(g["seconds"])] for g in by_user["rows"]],
        f"{config.PUBLIC_URL}/tiempo/reporte?from={start}&to={end}")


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
    subject, body = weekly_summary_html(start, end)
    send(config.REPORT_EMAILS, subject, body)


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
