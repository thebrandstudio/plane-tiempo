"""Webhook de Plane: al crearse un proyecto, intenta agregar al usuario técnico (dueño de la API key).

Si Plane no lo permite, avisa por correo a ADMIN_EMAILS y a quien creó el proyecto, con el enlace a Miembros.
"""
import hashlib
import hmac
import html
import logging
import threading

import httpx

from . import config, db, notify
from .plane import api

log = logging.getLogger("tiempo.webhook")


def valid_signature(body: bytes, signature: str | None) -> bool:
    if not config.WEBHOOK_SECRET or not signature:
        return False
    expected = hmac.new(config.WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.strip().removeprefix("sha256="))


_bot_id: str | None = None


def bot_user_id() -> str | None:
    """Id en Plane de la cuenta dueña de la API key."""
    global _bot_id
    if _bot_id:
        return _bot_id
    try:
        r = httpx.get(f"{config.PLANE_URL}/api/v1/users/me/",
                      headers={"X-API-Key": config.PLANE_API_KEY, "Accept": "application/json"}, timeout=10)
        if r.status_code == 200:
            _bot_id = str(r.json().get("id") or "") or None
    except httpx.HTTPError:
        log.exception("No se pudo obtener el usuario de la API key")
    return _bot_id


def try_add_member(project_id: str) -> bool:
    """Intenta agregar a la cuenta de la API key como miembro del proyecto. True si quedó con acceso."""
    try:  # ¿ya puede leer sus tareas? (estar en la lista de proyectos no basta)
        if api.has_access(project_id):
            return True
    except Exception:
        log.exception("No se pudo comprobar el acceso al proyecto %s", project_id)
    uid = bot_user_id()
    if not uid:
        return False
    url = f"{config.PLANE_URL}/api/v1/workspaces/{config.PLANE_WORKSPACE}/projects/{project_id}/members/"
    for body in ({"member": uid, "role": config.BOT_ROLE}, {"member_id": uid, "role": config.BOT_ROLE}):
        try:
            r = httpx.post(url, json=body, timeout=15,
                           headers={"X-API-Key": config.PLANE_API_KEY, "Accept": "application/json"})
        except httpx.HTTPError:
            log.exception("Error al agregar miembro")
            return False
        log.info("Agregar miembro al proyecto %s → HTTP %s %s", project_id, r.status_code, r.text[:200])
        if r.status_code in (200, 201):
            return api.has_access(project_id)
        if r.status_code in (401, 403, 404, 405):
            return False  # sin permiso o la API no lo permite: no tiene caso reintentar
    return False


def _creator_email(payload: dict, data: dict) -> str | None:
    actor = (payload.get("activity") or {}).get("actor") or {}
    if isinstance(actor, dict) and actor.get("email"):
        return str(actor["email"]).lower()
    uid = actor.get("id") if isinstance(actor, dict) else None
    uid = uid or data.get("created_by") or data.get("project_lead")
    if uid:
        u = db.users().get(str(uid))
        if u:
            return u["email"]
    return None


def handle_project_created(payload: dict) -> None:
    data = payload.get("data") or {}
    pid = str(data.get("id") or "")
    if not pid:
        log.warning("Evento de proyecto sin id: claves %s", list(data.keys()))
        return
    name = data.get("name") or pid
    if try_add_member(pid):
        log.info("Proyecto nuevo '%s': la cuenta de la API key ya tiene acceso", name)
        return
    members_url = f"{config.PUBLIC_URL}/{config.PLANE_WORKSPACE}/projects/{pid}/settings/members"
    bot = config.BOT_EMAIL or "la cuenta técnica"
    to = list(dict.fromkeys(config.ADMIN_EMAILS + ([e] if (e := _creator_email(payload, data)) else [])))
    inner = (f"<p>Se creó el proyecto <b>{html.escape(name)}</b> en Plane.</p>"
             f"<p>Para que el registro de tiempo y el reporte funcionen completos, agrega a "
             f"<b>{html.escape(bot)}</b> como miembro:</p>"
             f'<p><a href="{members_url}" style="color:#3f76ff">Abrir Miembros del proyecto</a></p>'
             f"<p style='color:#6b7280'>Mientras tanto, el equipo puede registrar tiempo igual; el reporte usará "
             f"los nombres guardados al registrar.</p>")
    notify.send(to, f"Plane: agrega {bot} al proyecto {name}", notify._wrap("Proyecto nuevo", inner))


def process(payload: dict) -> None:
    event = str(payload.get("event") or "").lower()
    action = str(payload.get("action") or "").lower()
    log.info("Webhook recibido: event=%s action=%s", event, action)
    if event == "project" and action in ("create", "created"):
        threading.Thread(target=handle_project_created, args=(payload,), daemon=True).start()
