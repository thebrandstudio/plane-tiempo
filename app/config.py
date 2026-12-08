"""Configuración leída de variables de entorno (Easypanel → Environment)."""
import os
from zoneinfo import ZoneInfo


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "si", "sí", "on")


def _list(name: str) -> list[str]:
    return [x.strip().lower() for x in os.environ.get(name, "").split(",") if x.strip()]


# --- Plane ---
PLANE_URL = os.environ.get("PLANE_URL", "https://panel.thebrandstudio.mx").rstrip("/")
PUBLIC_URL = os.environ.get("PUBLIC_URL", PLANE_URL).rstrip("/")
PLANE_API_KEY = os.environ.get("PLANE_API_KEY", "")
PLANE_WORKSPACE = os.environ.get("PLANE_WORKSPACE", "thebrandstudio")
# Webhook de Plane (proyectos nuevos): secreto que muestra Plane al crear el webhook
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")
# Cuenta técnica dueña de la API key y rol con el que se intenta agregar (15 = Member, 20 = Admin)
BOT_EMAIL = os.environ.get("BOT_EMAIL", "").strip().lower()
BOT_ROLE = int(os.environ.get("BOT_ROLE", "15") or 15)

# --- Datos ---
DB_PATH = os.environ.get("DB_PATH", "/data/tiempo.db")
TZ = ZoneInfo(os.environ.get("TZ_NAME", "America/Mexico_City"))

# --- Personas ---
ADMIN_EMAILS = _list("ADMIN_EMAILS")          # ven el reporte global
TEAM_EMAILS = _list("TEAM_EMAILS")            # reciben aviso de "día sin registro"
REPORT_EMAILS = _list("REPORT_EMAILS") or ADMIN_EMAILS  # reciben el resumen semanal

# --- SMTP (mismos datos que god-mode → Email de Plane) ---
SMTP_HOST = os.environ.get("SMTP_HOST", "")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587") or 587)
SMTP_USER = os.environ.get("SMTP_USER", "")
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
SMTP_FROM = os.environ.get("SMTP_FROM", SMTP_USER)
LOGO_URL = os.environ.get("LOGO_URL", "").strip()  # PNG público para el encabezado de los correos (opcional)
SMTP_SECURITY = os.environ.get("SMTP_SECURITY", "starttls").strip().lower()  # starttls | ssl | none

# --- Notificaciones ---
NOTIFY_FORGOTTEN = _bool("NOTIFY_FORGOTTEN", True)
NOTIFY_DAY = _bool("NOTIFY_DAY", True)
NOTIFY_WEEKLY = _bool("NOTIFY_WEEKLY", True)
FORGOTTEN_MAX_HOURS = float(os.environ.get("FORGOTTEN_MAX_HOURS", "5") or 5)
FORGOTTEN_LATE_TIME = os.environ.get("FORGOTTEN_LATE_TIME", "18:30")
DAY_END_TIME = os.environ.get("DAY_END_TIME", "17:30")
# Paro automático: todo timer iniciado antes de esta hora se detiene a esta hora (vacío = desactivado)
AUTO_STOP_TIME = os.environ.get("AUTO_STOP_TIME", "19:00").strip()
WEEKLY_TIME = os.environ.get("WEEKLY_TIME", "08:30")  # lunes
HOLIDAYS = set(x.strip() for x in os.environ.get("HOLIDAYS", "").split(",") if x.strip())  # AAAA-MM-DD

SCHEDULER_ENABLED = _bool("SCHEDULER_ENABLED", True)


def hhmm(value: str) -> tuple[int, int]:
    h, m = value.split(":")
    return int(h), int(m)
