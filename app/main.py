"""plane-tiempo: registro de tiempo para Plane Community, servido bajo /tiempo/ por el gateway."""
import logging
from datetime import date, datetime, time, timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field

from . import auth, config, db, emails, notify, reports, webhooks
from .plane import NotFound, api, resolve_with_session, start_warmer

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("tiempo")

STATIC = Path(__file__).parent / "static"
P = "/tiempo"

app = FastAPI(title="plane-tiempo", docs_url=None, redoc_url=None, openapi_url=None)


@app.on_event("startup")
def _startup() -> None:
    db.init()
    notify.start_scheduler()
    if config.SCHEDULER_ENABLED:
        start_warmer()


# ---------- utilidades ----------
def user_dep(request: Request) -> dict:
    return auth.current_user(request)


def write_dep(request: Request) -> dict:
    auth.check_origin(request)
    return auth.current_user(request)


def _entry_out(e: dict) -> dict:
    out = dict(e)
    out.pop("forgotten_notified", None)
    for k in ("modules", "labels"):
        out.pop(k, None)
    if not e["ended_at"]:
        out["elapsed"] = max(0, int((db.now_utc() - db.parse(e["started_at"])).total_seconds()))
    return out


def _today_range() -> tuple[datetime, datetime]:
    today = datetime.now(config.TZ).date()
    return reports.local_range(today, today)


def _resolve(request: Request, project_id: str | None, issue_id: str | None, key: str | None) -> dict:
    """Primero con la API key (API pública, estable); si esa cuenta no ve el proyecto, con la sesión del usuario."""
    api_error = None
    try:
        return api.resolve(project_id=project_id, issue_id=issue_id, key=key)
    except NotFound:
        pass
    except Exception as exc:  # API key ausente, vencida o Plane caído
        api_error = exc
        log.warning("API key no pudo resolver el elemento: %s", exc)
    try:
        item = resolve_with_session(request.headers.get("cookie", ""), project_id, issue_id, key)
    except NotFound:
        raise HTTPException(404, "No se encontró el elemento en Plane")
    except Exception:
        log.exception("Error consultando Plane con la sesión del usuario")
        raise HTTPException(502, "No se pudo consultar Plane")
    if api_error is None:
        notify.project_without_key_member(item)
    return item


def _parse_date(s: str | None, default: date) -> date:
    if not s:
        return default
    try:
        return date.fromisoformat(s)
    except ValueError:
        raise HTTPException(400, "Fecha inválida (usa AAAA-MM-DD)")


# ---------- estáticos ----------
@app.get(P + "/widget.js")
def widget_js() -> Response:
    return FileResponse(STATIC / "widget.js", media_type="application/javascript; charset=utf-8",
                        headers={"Cache-Control": "public, max-age=300"})


@app.get(P + "/")
@app.get(P)
def page_registros() -> Response:
    return FileResponse(STATIC / "registros.html", headers={"Cache-Control": "no-cache"})


@app.get(P + "/reporte")
def page_reporte() -> Response:
    return FileResponse(STATIC / "reporte.html", headers={"Cache-Control": "no-cache"})


@app.get(P + "/health")
def health() -> dict:
    db.meta_get("x")
    return {"ok": True}


# ---------- API ----------
@app.get(P + "/api/me")
def me(user: dict = Depends(user_dep)) -> dict:
    run = db.running(user["id"])
    a, b = _today_range()
    return {"user": user, "is_admin": auth.is_admin(user), "workspace": config.PLANE_WORKSPACE,
            "running": _entry_out(run) if run else None,
            "today_seconds": db.seconds_between(user["id"], a, b)}


class ResolveIn(BaseModel):
    project_id: str | None = None
    issue_id: str | None = None
    key: str | None = None


@app.post(P + "/api/resolve")
def resolve(body: ResolveIn, request: Request, user: dict = Depends(write_dep)) -> dict:
    return _resolve(request, body.project_id, body.issue_id, body.key)


class StartIn(BaseModel):
    project_id: str | None = None
    issue_id: str | None = None
    key: str | None = None


@app.post(P + "/api/start")
def start(body: StartIn, request: Request, user: dict = Depends(write_dep)) -> dict:
    item = _resolve(request, body.project_id, body.issue_id, body.key)
    e = db.start(user["id"], config.PLANE_WORKSPACE, item)
    return {"running": _entry_out(e)}


@app.post(P + "/api/stop")
def stop(user: dict = Depends(write_dep)) -> dict:
    e = db.stop(user["id"])
    return {"stopped": _entry_out(e) if e else None}


class ManualIn(BaseModel):
    project_id: str | None = None
    issue_id: str | None = None
    key: str | None = None
    minutes: float = Field(gt=0, le=24 * 60)
    date: str | None = None          # AAAA-MM-DD, por defecto hoy
    note: str | None = None


@app.post(P + "/api/entries")
def add_entry(body: ManualIn, request: Request, user: dict = Depends(write_dep)) -> dict:
    item = _resolve(request, body.project_id, body.issue_id, body.key)
    today = datetime.now(config.TZ).date()
    d = _parse_date(body.date, today)
    if d > today:
        raise HTTPException(400, "No se puede registrar en fechas futuras")
    secs = int(round(body.minutes * 60))
    if d == today:
        started = db.now_utc() - timedelta(seconds=secs)
        if started.astimezone(config.TZ).date() != today:
            started = datetime.combine(today, time.min, tzinfo=config.TZ)
    else:
        started = datetime.combine(d, time(9, 0), tzinfo=config.TZ)
    e = db.add_manual(user["id"], config.PLANE_WORKSPACE, item, started, secs, (body.note or "").strip() or None)
    return {"entry": _entry_out(e)}


@app.get(P + "/api/entries")
def list_entries(from_: str | None = Query(None, alias="from"), to: str | None = None,
                 user: dict = Depends(user_dep)) -> dict:
    today = datetime.now(config.TZ).date()
    start_d = _parse_date(from_, today - timedelta(days=today.weekday()))
    end_d = _parse_date(to, start_d + timedelta(days=6))
    a, b = reports.local_range(start_d, end_d)
    items = [_entry_out(e) for e in db.list_entries(user["id"], a, b)]
    total = sum(e.get("seconds") or e.get("elapsed") or 0 for e in items)
    return {"from": start_d.isoformat(), "to": end_d.isoformat(), "entries": items, "total_seconds": total,
            "workspace": config.PLANE_WORKSPACE, "is_admin": auth.is_admin(user)}


class PatchIn(BaseModel):
    minutes: float | None = Field(default=None, ge=0, le=24 * 60)
    note: str | None = None


@app.patch(P + "/api/entries/{entry_id}")
def patch_entry(entry_id: int, body: PatchIn, user: dict = Depends(write_dep)) -> dict:
    e = db.update_entry(user["id"], entry_id, body.minutes, body.note)
    if not e:
        raise HTTPException(404, "Registro no encontrado")
    return {"entry": _entry_out(e)}


@app.delete(P + "/api/entries/{entry_id}")
def delete_entry(entry_id: int, user: dict = Depends(write_dep)) -> dict:
    if not db.delete_entry(user["id"], entry_id):
        raise HTTPException(404, "Registro no encontrado")
    return {"deleted": entry_id}


# ---------- reporte (solo administradores) ----------
def _report_args(from_: str | None, to: str | None) -> tuple[date, date]:
    today = datetime.now(config.TZ).date()
    start_d = _parse_date(from_, today.replace(day=1))
    end_d = _parse_date(to, today)
    if end_d < start_d:
        raise HTTPException(400, "El rango de fechas está invertido")
    return start_d, end_d


@app.get(P + "/api/projects")
def projects(user: dict = Depends(user_dep)) -> list[dict]:
    auth.require_admin(user)
    try:
        return sorted(api.projects().values(), key=lambda p: p["name"].lower())
    except Exception:
        raise HTTPException(502, "No se pudo consultar Plane")


@app.get(P + "/api/report")
def report(from_: str | None = Query(None, alias="from"), to: str | None = None,
           group: str = "project", project_id: str | None = None,
           user: dict = Depends(user_dep)) -> dict:
    auth.require_admin(user)
    dims = [d for d in group.split(",") if d][:2]
    if not dims or any(d not in reports.DIMENSIONS for d in dims) or len(set(dims)) != len(dims):
        raise HTTPException(400, "Agrupación inválida")
    s, e = _report_args(from_, to)
    return reports.build(s, e, dims, project_id or None)


@app.get(P + "/api/report.csv")
def report_csv(from_: str | None = Query(None, alias="from"), to: str | None = None,
               project_id: str | None = None, user: dict = Depends(user_dep)) -> Response:
    auth.require_admin(user)
    s, e = _report_args(from_, to)
    body = reports.csv_detail(s, e, project_id or None)
    return PlainTextResponse(body, media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="horas_{s}_{e}.csv"'})


@app.post(P + "/api/test-email")
def test_email(user: dict = Depends(write_dep)) -> dict:
    """Envía un correo de prueba al administrador que lo pide (para validar SMTP)."""
    auth.require_admin(user)
    subject, body = emails.test_message()
    ok = notify.send([user["email"]], subject, body)
    if not ok:
        raise HTTPException(502, "No se pudo enviar; revisa los logs del servicio")
    return {"sent_to": user["email"]}


def _samples(user: dict) -> list[tuple[str, str]]:
    """Las cinco plantillas con datos de ejemplo (para revisarlas en Gmail o en el celular)."""
    today = datetime.now(config.TZ).date()
    bot = config.BOT_EMAIL or "desarrollo@bstt.mx"
    members = f"{config.PUBLIC_URL}/{config.PLANE_WORKSPACE}/projects"
    return [
        emails.timer_forgotten(user["name"], "VITTALI-115", "Agendar la sesión con el cliente", "08/12 · 09:40", "5h 05m"),
        emails.timer_auto_stopped(user["name"], "VITTALI-115", "Agendar la sesión con el cliente", "08/12 · 16:10",
                                  "2h 50m", config.AUTO_STOP_TIME or "19:00"),
        emails.day_without_log(user["name"], notify.fecha_larga(today)),
        emails.weekly_summary(
            notify.periodo(today - timedelta(days=7), today - timedelta(days=1)), "38h 20m", 41,
            [["Vittali × thebrandstudio® — Sitio web", "22h 10m"], ["CIFUNHI × thebrandstudio® — Sitio web", "16h 10m"]],
            [["Vittali × thebrandstudio® — Sitio web", "Diseño", "14h 30m"],
             ["Vittali × thebrandstudio® — Sitio web", "Desarrollo", "7h 40m"],
             ["CIFUNHI × thebrandstudio® — Sitio web", "Desarrollo", "16h 10m"]],
            [["Diego", "18h 05m"], ["Rodrigo", "12h 45m"], ["Allan", "7h 30m"]],
            f"{config.PUBLIC_URL}/tiempo/reporte"),
        emails.project_needs_bot("Cliente nuevo × thebrandstudio® — Sitio web", bot, members, reason="new"),
    ]


@app.post(P + "/api/test-email/samples")
def test_email_samples(user: dict = Depends(write_dep)) -> dict:
    """Envía al administrador las cinco plantillas con datos de ejemplo."""
    auth.require_admin(user)
    sent = 0
    for subject, body in _samples(user):
        if notify.send([user["email"]], f"[Muestra] {subject}", body):
            sent += 1
    if not sent:
        raise HTTPException(502, "No se pudo enviar; revisa los logs del servicio")
    return {"sent_to": user["email"], "sent": sent}


@app.get(P + "/api/email-preview/{n}")
def email_preview(n: int, user: dict = Depends(user_dep)) -> Response:
    """Vista previa en el navegador de la plantilla n (1 a 5), solo administradores."""
    auth.require_admin(user)
    samples = _samples(user)
    if not 1 <= n <= len(samples):
        raise HTTPException(404, "No existe esa plantilla")
    return Response(samples[n - 1][1], media_type="text/html; charset=utf-8")


@app.post(P + "/webhook")
async def plane_webhook(request: Request) -> dict:
    """Eventos de Plane (Workspace settings → Webhooks). Se valida la firma con WEBHOOK_SECRET."""
    body = await request.body()
    if not webhooks.valid_signature(body, request.headers.get("x-plane-signature")):
        raise HTTPException(401, "Firma inválida")
    try:
        import json
        payload = json.loads(body or b"{}")
    except ValueError:
        raise HTTPException(400, "JSON inválido")
    webhooks.process(payload)
    return {"ok": True}


@app.exception_handler(HTTPException)
def _http_error(_: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code)
