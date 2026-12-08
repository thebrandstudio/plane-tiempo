"""Identifica al usuario con su propia sesión de Plane (cookie), sin API keys por persona."""
import hashlib
import threading
import time

import httpx
from fastapi import HTTPException, Request

from . import config, db

_CACHE: dict[str, tuple[float, dict]] = {}
_LOCK = threading.Lock()
_TTL = 300  # segundos


def fetch_me(cookie: str) -> dict | None:
    """Pregunta a Plane quién es el dueño de esta cookie. None si la sesión no es válida."""
    try:
        r = httpx.get(
            f"{config.PLANE_URL}/api/users/me/",
            headers={"Cookie": cookie, "Accept": "application/json"},
            timeout=10,
            follow_redirects=False,
        )
    except httpx.HTTPError:
        raise HTTPException(503, "No se pudo contactar a Plane para validar la sesión")
    if r.status_code != 200:
        return None
    d = r.json()
    name = (d.get("display_name") or " ".join(filter(None, [d.get("first_name"), d.get("last_name")]))
            or d.get("email", ""))
    return {"id": str(d["id"]), "email": (d.get("email") or "").lower(), "name": name}


def current_user(request: Request) -> dict:
    cookie = request.headers.get("cookie", "")
    if not cookie:
        raise HTTPException(401, "Sin sesión de Plane")
    key = hashlib.sha256(cookie.encode()).hexdigest()
    now = time.time()
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and hit[0] > now:
            return hit[1]
    user = fetch_me(cookie)
    if not user:
        raise HTTPException(401, "Sesión de Plane no válida")
    db.upsert_user(user)
    with _LOCK:
        if len(_CACHE) > 500:
            _CACHE.clear()
        _CACHE[key] = (now + _TTL, user)
    return user


def is_admin(user: dict) -> bool:
    return user["email"] in config.ADMIN_EMAILS


def require_admin(user: dict) -> None:
    if not is_admin(user):
        raise HTTPException(403, "Solo administradores")


def check_origin(request: Request) -> None:
    """Protección CSRF: las escrituras solo se aceptan desde el propio dominio de Plane."""
    origin = (request.headers.get("origin") or "").rstrip("/")
    if origin:
        if origin != config.PUBLIC_URL:
            raise HTTPException(403, "Origen no permitido")
        return
    if request.headers.get("sec-fetch-site") == "same-origin":
        return
    raise HTTPException(403, "Origen no permitido")
