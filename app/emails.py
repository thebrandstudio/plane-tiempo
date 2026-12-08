"""Plantillas de correo con la marca thebrandstudio®.

HTML de correo: tablas y estilos en línea (Gmail y Outlook ignoran <style> y flexbox).
"""
import html

from . import config

FONT = "Helvetica,Arial,sans-serif"
INK = "#0b0b0b"
TEXT = "#3d3d3a"
MUTED = "#6b6b68"
FAINT = "#8a8a86"
BOX = "#f4f4f2"
LINE = "#ececea"


def e(text) -> str:
    return html.escape(str(text if text is not None else ""))


def url(path: str) -> str:
    return f"{config.PUBLIC_URL}{path}"


def _logo() -> str:
    if config.LOGO_URL:
        return (f'<img src="{e(config.LOGO_URL)}" width="30" height="30" alt="thebrandstudio®" '
                f'style="display:block;border:0;border-radius:50%">')
    return (f'<table role="presentation" cellpadding="0" cellspacing="0"><tr><td width="30" height="30" align="center" '
            f'style="width:30px;height:30px;border-radius:50%;background:#ffffff;color:{INK};font:500 11px {FONT}">'
            f'tbs</td></tr></table>')


def layout(title: str, body: str, button: tuple[str, str] | None = None, preheader: str = "") -> str:
    """Marco común: encabezado negro con la marca, contenido, botón opcional y pie."""
    btn = ""
    if button:
        label, href = button
        btn = (f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:4px 0 0"><tr>'
               f'<td style="background:{INK};border-radius:6px">'
               f'<a href="{e(href)}" style="display:inline-block;padding:11px 20px;font:500 14px {FONT};'
               f'color:#ffffff;text-decoration:none">{e(label)}</a></td></tr></table>')
    return f"""<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="light">
<title>{e(title)}</title></head>
<body style="margin:0;padding:0;background:#f4f4f2">
<div style="display:none;max-height:0;overflow:hidden;opacity:0">{e(preheader)}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f4f4f2">
<tr><td align="center" style="padding:24px 12px">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"
 style="max-width:560px;background:#ffffff;border-radius:8px;overflow:hidden">
<tr><td style="background:{INK};padding:16px 20px">
 <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
  <td width="40" valign="middle">{_logo()}</td>
  <td valign="middle" style="font:500 14px {FONT};color:#ffffff">thebrandstudio®</td>
  <td valign="middle" align="right" style="font:400 12px {FONT};color:#a0a0a0">Registro de tiempo</td>
 </tr></table>
</td></tr>
<tr><td style="padding:24px 20px 8px;font-family:{FONT};color:#1f1f1f">
 <p style="font:500 19px/1.3 {FONT};margin:0 0 14px;color:{INK}">{e(title)}</p>
 {body}
 {btn}
</td></tr>
<tr><td style="padding:18px 20px 20px">
 <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
  <td style="border-top:1px solid {LINE};padding-top:14px;font:400 11px/1.6 {FONT};color:{FAINT}">
   thebrandstudio® · Pachuca, Hidalgo<br>Estos avisos ayudan a que las cotizaciones reflejen el tiempo real.
  </td></tr></table>
</td></tr>
</table>
</td></tr></table></body></html>"""


def p(text_html: str, color: str = TEXT, size: int = 14, margin: str = "0 0 14px") -> str:
    return f'<p style="font:400 {size}px/1.6 {FONT};color:{color};margin:{margin}">{text_html}</p>'


def strong(text) -> str:
    return f'<span style="font-weight:500;color:{INK}">{e(text)}</span>'


def facts(rows: list[tuple[str, str, bool]]) -> str:
    """Caja gris con pares etiqueta/valor. rows = [(etiqueta, valor, resaltar)]."""
    trs = "".join(
        f'<tr><td style="padding:3px 0;font:400 13px {FONT};color:{MUTED}">{e(k)}</td>'
        f'<td align="right" style="padding:3px 0;font:{500 if bold else 400} 13px {FONT};color:{INK}">{e(v)}</td></tr>'
        for k, v, bold in rows)
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
            f'style="background:{BOX};border-radius:6px;margin:0 0 18px"><tr><td style="padding:12px 14px">'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0">{trs}</table></td></tr></table>')


def table(headers: list[str], rows: list[list[str]], numeric_last: bool = True) -> str:
    th = "".join(f'<th align="{"right" if numeric_last and i == len(headers) - 1 else "left"}" '
                 f'style="padding:6px 8px;border-bottom:2px solid {LINE};font:500 12px {FONT};color:{MUTED}">{e(h)}</th>'
                 for i, h in enumerate(headers))
    trs = ""
    for r in rows:
        trs += "<tr>" + "".join(
            f'<td align="{"right" if numeric_last and i == len(r) - 1 else "left"}" '
            f'style="padding:7px 8px;border-bottom:1px solid {LINE};font:{500 if numeric_last and i == len(r) - 1 else 400} '
            f'13px {FONT};color:{INK if i == len(r) - 1 else TEXT}">{e(c)}</td>'
            for i, c in enumerate(r)) + "</tr>"
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
            f'style="border-collapse:collapse;margin:0 0 18px"><tr>{th}</tr>{trs}</table>')


def h(text) -> str:
    return f'<p style="font:500 15px {FONT};color:{INK};margin:18px 0 8px">{e(text)}</p>'


def first_name(name: str) -> str:
    return (name or "").split(" ")[0] or "hola"


# ---------- correos ----------
def timer_forgotten(name: str, key: str, item: str, started: str, elapsed: str) -> tuple[str, str]:
    title = "Tu timer sigue corriendo"
    body = (p(f"Hola {e(first_name(name))}, tu timer en {strong(f'{key} · {item}'.strip(' ·'))} lleva "
              f"{strong(elapsed)} encendido. Si ya terminaste, detenlo para no sumar horas de más.")
            + facts([("Elemento", key or "—", False), ("Inicio", started, False), ("Lleva", elapsed, True)])
            + p("Puedes detenerlo desde Plane o corregir la duración en tus registros.", MUTED, 13, "0 0 16px"))
    return f"⏱ Tu timer sigue corriendo · {key or 'Plane'}", layout(
        title, body, ("Revisar mi registro", url("/tiempo/")), f"Lleva {elapsed} encendido")


def timer_auto_stopped(name: str, key: str, item: str, started: str, recorded: str, at: str) -> tuple[str, str]:
    title = f"Tu timer se detuvo a las {at}"
    body = (p(f"Hola {e(first_name(name))}, el timer en {strong(f'{key} · {item}'.strip(' ·'))} seguía corriendo "
              f"y lo detuvimos para que no sume horas de más.")
            + facts([("Inicio", started, False), ("Quedó registrado", recorded, True)])
            + p("Si terminaste antes, ajusta la duración en un clic.", MUTED, 13, "0 0 16px"))
    return f"⏹ Timer detenido a las {at} · {key or 'Plane'}", layout(
        title, body, ("Corregir mi registro", url("/tiempo/")), f"Quedó registrado {recorded}")


def day_without_log(name: str, date_label: str) -> tuple[str, str]:
    title = "Hoy no registraste horas"
    saludo = f"Hola {e(first_name(name))}, hoy" if name else "Hoy"
    body = (p(f"{saludo} ({e(date_label)}) no hay tiempo registrado a tu nombre.")
            + p("Si trabajaste en algún elemento, ábrelo en Plane y usa <b style=\"font-weight:500\">+</b> junto a "
                "▶ Iniciar tiempo para agregarlo en un momento.", MUTED, 13, "0 0 16px"))
    return "⏱ Hoy no registraste horas", layout(title, body, ("Registrar mis horas", url("/tiempo/")),
                                                  "Agrégalo antes de que se te olvide")


def weekly_summary(period: str, total: str, entries: int, by_project: list[list[str]],
                   by_module: list[list[str]], by_user: list[list[str]], report_href: str) -> tuple[str, str]:
    title = "Resumen semanal de horas"
    if not entries:
        body = p(f"No hubo horas registradas en la semana del {e(period)}.")
        return f"📊 Resumen de horas · {period}", layout(title, body, ("Abrir reporte", report_href))
    body = (p(f"Semana del {e(period)}.", MUTED, 13)
            + facts([("Total registrado", total, True), ("Registros", str(entries), False)])
            + h("Por proyecto") + table(["Proyecto", "Horas"], by_project)
            + h("Por proyecto y módulo") + table(["Proyecto", "Módulo", "Horas"], by_module)
            + h("Por persona") + table(["Persona", "Horas"], by_user))
    return f"📊 Resumen de horas · {period}", layout(title, body, ("Abrir reporte", report_href),
                                                     f"Total {total} en {entries} registros")


def project_needs_bot(project: str, bot: str, members_href: str | None, reason: str = "new") -> tuple[str, str]:
    if reason == "new":
        title = "Proyecto nuevo en Plane"
        intro = f"Se creó el proyecto {strong(project)}."
    else:
        title = "Proyecto sin acceso de la cuenta técnica"
        intro = f"Se registró tiempo en el proyecto {strong(project)}, pero {strong(bot)} no es miembro."
    body = (p(intro)
            + p(f"Para que el registro de tiempo y el reporte funcionen completos, agrega a {strong(bot)} "
                f"como miembro del proyecto.")
            + p("Mientras tanto, el equipo puede registrar tiempo igual; el reporte usará los nombres "
                "guardados al registrar.", MUTED, 13, "0 0 16px"))
    button = ("Abrir miembros del proyecto", members_href) if members_href else None
    return f"Plane: agrega {bot} al proyecto {project}", layout(title, body, button, f"Agrega a {bot}")


def test_message() -> tuple[str, str]:
    body = p("Si lees esto, el correo del registro de tiempo está bien configurado.")
    return "Prueba de correo · registro de tiempo", layout("Prueba de correo", body)
