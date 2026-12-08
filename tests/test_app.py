"""Pruebas con Plane simulado (sin red)."""
import os
import tempfile
from datetime import datetime, timedelta

os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")
os.environ["SCHEDULER_ENABLED"] = "false"
os.environ["ADMIN_EMAILS"] = "allan@bstt.mx"
os.environ["TEAM_EMAILS"] = "allan@bstt.mx,diego@bstt.mx"
os.environ["PLANE_URL"] = "https://panel.thebrandstudio.mx"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import auth, config, db, notify, reports  # noqa: E402
from app.main import app  # noqa: E402
from app.plane import api  # noqa: E402

P1 = "11111111-1111-1111-1111-111111111111"
I1 = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
I2 = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
ORIGIN = {"Origin": "https://panel.thebrandstudio.mx"}

USERS = {
    "allan": {"id": "u-allan", "email": "allan@bstt.mx", "name": "Allan"},
    "diego": {"id": "u-diego", "email": "diego@bstt.mx", "name": "Diego"},
}


@pytest.fixture(autouse=True)
def fake_plane(monkeypatch):
    db.init()
    monkeypatch.setattr(auth, "fetch_me", lambda cookie: USERS.get(cookie.split("=", 1)[-1]))
    auth._CACHE.clear()
    monkeypatch.setattr(api, "projects", lambda force=False: {P1: {"id": P1, "name": "Vittali", "identifier": "VITT"}})
    idx = {"issues": {I1: {"name": "Diseño home", "seq": 42, "labels": ["l1"]},
                      I2: {"name": "Maquetar footer", "seq": 43, "labels": []}},
           "labels": {"l1": "Insumo"}, "modules": {"m1": "Diseño", "m2": "Desarrollo"},
           "issue_modules": {I1: ["m1"], I2: ["m2"]}, "loaded_at": 1e12}
    monkeypatch.setattr(api, "project_index", lambda pid, force=False: idx)
    monkeypatch.setattr(api, "_cached_index", lambda pid: idx if pid == P1 else None)
    monkeypatch.setattr(api, "_get", lambda path, params=None: (_ for _ in ()).throw(__import__("app.plane", fromlist=["NotFound"]).NotFound(path)))
    sent = []
    monkeypatch.setattr(notify, "send", lambda to, subject, body: sent.append((to, subject, body)) or True)
    yield sent


def client(who):
    c = TestClient(app)
    c.cookies.set("session-id", who)
    return c


def test_flujo_timer_y_reporte():
    with client("allan") as c:
        assert c.get("/tiempo/api/me").status_code == 200
        # Sin Origin se rechaza (CSRF)
        assert c.post("/tiempo/api/start", json={"project_id": P1, "issue_id": I1}).status_code == 403
        r = c.post("/tiempo/api/start", json={"project_id": P1, "issue_id": I1}, headers=ORIGIN)
        assert r.status_code == 200, r.text
        assert r.json()["running"]["issue_key"] == "VITT-42"
        # Iniciar otro detiene el primero
        r = c.post("/tiempo/api/start", json={"key": "VITT-43"}, headers=ORIGIN)
        assert r.json()["running"]["issue_id"] == I2
        assert c.post("/tiempo/api/stop", headers=ORIGIN).json()["stopped"]["seconds"] >= 0
        assert c.get("/tiempo/api/me").json()["running"] is None
        # Manual 90 min en VITT-42
        r = c.post("/tiempo/api/entries", json={"project_id": P1, "issue_id": I1, "minutes": 90, "note": "boceto"},
                   headers=ORIGIN)
        assert r.status_code == 200, r.text
        eid = r.json()["entry"]["id"]
        # Corrige a 120
        assert c.patch(f"/tiempo/api/entries/{eid}", json={"minutes": 120}, headers=ORIGIN).json()["entry"]["seconds"] == 7200
        lst = c.get("/tiempo/api/entries").json()
        assert len(lst["entries"]) == 3
        # Reporte por proyecto y módulo
        rep = c.get("/tiempo/api/report?group=project,module").json()
        keys = {tuple(r["keys"]): r["seconds"] for r in rep["rows"]}
        assert keys[("Vittali", "Diseño")] >= 7200
        assert c.get("/tiempo/api/report.csv").text.startswith("﻿fecha")


def test_permisos():
    with client("diego") as c:
        assert c.get("/tiempo/api/report").status_code == 403
        r = c.post("/tiempo/api/entries", json={"project_id": P1, "issue_id": I1, "minutes": 30}, headers=ORIGIN)
        eid = r.json()["entry"]["id"]
    with client("allan") as c:
        # Allan no puede borrar registros de Diego
        assert c.delete(f"/tiempo/api/entries/{eid}", headers=ORIGIN).status_code == 404
    with client("nadie") as c:
        assert c.get("/tiempo/api/me").status_code == 401
    with client("diego") as c:
        assert c.post("/tiempo/api/entries", json={"key": "VITT-999", "minutes": 5}, headers=ORIGIN).status_code == 404
        assert c.post("/tiempo/api/entries", json={"key": "VITT-42", "minutes": 5,
                                                   "date": "2999-01-01"}, headers=ORIGIN).status_code == 400


def test_timer_olvidado(fake_plane):
    with client("diego") as c:
        c.post("/tiempo/api/start", json={"project_id": P1, "issue_id": I1}, headers=ORIGIN)
    run = db.running("u-diego")
    old = (db.now_utc() - timedelta(hours=5)).isoformat()
    with db.conn() as cx:
        cx.execute("UPDATE entries SET started_at=? WHERE id=?", (old, run["id"]))
    notify.check_forgotten(db.now_utc())
    notify.check_forgotten(db.now_utc())  # no repite
    olvidos = [s for s in fake_plane if "sigue corriendo" in s[1]]
    assert len(olvidos) == 1 and olvidos[0][0] == ["diego@bstt.mx"]
    db.stop("u-diego")


def test_dia_sin_registro_y_semanal(fake_plane):
    # Un martes a las 19:00 local
    now = datetime(2026, 12, 8, 19, 0, tzinfo=config.TZ)
    db.meta_set("day_notice", "")
    notify.check_day_without_log(now)
    dests = sorted(s[0][0] for s in fake_plane if "no registraste" in s[1])
    # Allan y Diego registraron "hoy" en las pruebas anteriores solo si hoy es 2026-12-08; la regla no debe duplicar
    notify.check_day_without_log(now)
    assert len([s for s in fake_plane if "no registraste" in s[1]]) == len(dests)
    # Resumen semanal: lunes 08:35
    monday = datetime(2026, 12, 14, 8, 35, tzinfo=config.TZ)
    notify.check_weekly(monday)
    notify.check_weekly(monday)
    semanales = [s for s in fake_plane if s[1].startswith("📊")]
    assert len(semanales) == 1 and semanales[0][0] == ["allan@bstt.mx"]
    assert "Por proyecto" in semanales[0][2] or "No hubo horas" in semanales[0][2]


def test_aggregate_multi():
    rows = [{"project": "A", "module": ["M1", "M2"], "label": [], "user": "x", "issue": "i", "seconds": 3600}]
    res = reports.aggregate(rows, ["module"])
    assert res["total_seconds"] == 3600 and len(res["rows"]) == 2 and res["overlap_note"]


def test_paro_automatico(fake_plane):
    from datetime import time as dtime
    db.stop("u-diego")
    with client("diego") as c:
        c.post("/tiempo/api/start", json={"project_id": P1, "issue_id": I1}, headers=ORIGIN)
    run = db.running("u-diego")
    hoy = datetime.now(config.TZ).date()
    inicio = datetime.combine(hoy, dtime(17, 0), tzinfo=config.TZ)
    with db.conn() as cx:
        cx.execute("UPDATE entries SET started_at=? WHERE id=?", (db.iso(inicio), run["id"]))
    # 18:59: no hace nada
    notify.check_auto_stop(datetime.combine(hoy, dtime(18, 59), tzinfo=config.TZ))
    assert db.running("u-diego") is not None
    # 19:01: lo detiene a las 19:00 exactas (2 h) y avisa una sola vez
    notify.check_auto_stop(datetime.combine(hoy, dtime(19, 1), tzinfo=config.TZ))
    notify.check_auto_stop(datetime.combine(hoy, dtime(19, 2), tzinfo=config.TZ))
    assert db.running("u-diego") is None
    e = db.get_entry(run["id"])
    assert e["seconds"] == 7200 and "automáticamente" in e["note"]
    avisos = [s for s in fake_plane if "detenido" in s[1]]
    assert len(avisos) == 1 and avisos[0][0] == ["diego@bstt.mx"]
    # Un timer iniciado a las 19:30 no se detiene esa noche
    with client("diego") as c:
        c.post("/tiempo/api/start", json={"project_id": P1, "issue_id": I1}, headers=ORIGIN)
    run2 = db.running("u-diego")
    with db.conn() as cx:
        cx.execute("UPDATE entries SET started_at=? WHERE id=?",
                   (db.iso(datetime.combine(hoy, dtime(19, 30), tzinfo=config.TZ)), run2["id"]))
    notify.check_auto_stop(datetime.combine(hoy, dtime(21, 0), tzinfo=config.TZ))
    assert db.running("u-diego") is not None
    db.stop("u-diego")


def test_respaldo_con_sesion(monkeypatch, fake_plane):
    """Proyecto donde la cuenta de la API key no es miembro: se resuelve con la sesión y el reporte usa la copia."""
    from app import main as m
    from app.plane import NotFound
    P2, I3 = "22222222-2222-2222-2222-222222222222", "cccccccc-cccc-cccc-cccc-cccccccccccc"
    real_resolve = api.resolve

    def resolve(project_id=None, issue_id=None, key=None):
        if project_id == P2 or (key or "").startswith("DIS-"):
            raise NotFound("sin acceso")
        return real_resolve(project_id=project_id, issue_id=issue_id, key=key)

    monkeypatch.setattr(api, "resolve", resolve)
    calls = []

    def by_session(cookie, project_id, issue_id, key):
        calls.append(cookie)
        return {"project_id": P2, "issue_id": I3, "name": "Logotipo", "key": "DIS-7", "project_name": "Diseño Marca",
                "modules": ["Branding"], "labels": ["Decisión"], "via": "session"}

    monkeypatch.setattr(m, "resolve_with_session", by_session)
    real_index = api.project_index
    monkeypatch.setattr(api, "project_index",
                        lambda pid, force=False: (_ for _ in ()).throw(NotFound(pid)) if pid == P2 else real_index(pid))
    real_cached = api._cached_index
    monkeypatch.setattr(api, "_cached_index", lambda pid: None if pid == P2 else real_cached(pid))
    with client("diego") as c:
        r = c.post("/tiempo/api/entries", json={"project_id": P2, "issue_id": I3, "minutes": 60}, headers=ORIGIN)
        assert r.status_code == 200, r.text
        assert r.json()["entry"]["issue_key"] == "DIS-7"
        r = c.post("/tiempo/api/entries", json={"key": "DIS-7", "minutes": 30}, headers=ORIGIN)
        assert r.status_code == 200, r.text
    assert calls and "session-id=diego" in calls[0]
    with client("allan") as c:
        rep = c.get("/tiempo/api/report?group=project,module").json()
    keys = {tuple(r["keys"]): r["seconds"] for r in rep["rows"]}
    assert keys.get(("Diseño Marca", "Branding")) == 5400
    import time
    time.sleep(0.2)
    avisos = [s for s in fake_plane if "Diseño Marca" in s[1]]
    assert len(avisos) == 1 and avisos[0][0] == ["allan@bstt.mx"]


def test_webhook_proyecto_nuevo(monkeypatch, fake_plane):
    import hashlib
    import hmac
    import json
    import time
    from app import webhooks
    monkeypatch.setattr(config, "WEBHOOK_SECRET", "s3cr3t")
    monkeypatch.setattr(config, "BOT_EMAIL", "desarrollo@bstt.mx")
    intentos = []
    monkeypatch.setattr(webhooks, "try_add_member", lambda pid: intentos.append(pid) or False)
    body = json.dumps({"event": "project", "action": "create",
                       "data": {"id": "33333333-3333-3333-3333-333333333333", "name": "Cliente Nuevo",
                                "created_by": "u-diego"}}).encode()
    firma = hmac.new(b"s3cr3t", body, hashlib.sha256).hexdigest()
    c = TestClient(app)
    assert c.post("/tiempo/webhook", content=body, headers={"X-Plane-Signature": "mala"}).status_code == 401
    assert c.post("/tiempo/webhook", content=body, headers={"X-Plane-Signature": firma}).status_code == 200
    time.sleep(0.3)
    assert intentos == ["33333333-3333-3333-3333-333333333333"]
    avisos = [s for s in fake_plane if "Cliente Nuevo" in s[1]]
    assert len(avisos) == 1 and set(avisos[0][0]) == {"allan@bstt.mx", "diego@bstt.mx"}
    assert "desarrollo@bstt.mx" in avisos[0][1]
    # Si sí se pudo agregar, no hay correo
    monkeypatch.setattr(webhooks, "try_add_member", lambda pid: True)
    body2 = body.replace(b"Cliente Nuevo", b"Otro Cliente")
    c.post("/tiempo/webhook", content=body2,
           headers={"X-Plane-Signature": hmac.new(b"s3cr3t", body2, hashlib.sha256).hexdigest()})
    time.sleep(0.3)
    assert not [s for s in fake_plane if "Otro Cliente" in s[1]]


def test_precarga_sigue_con_proyecto_sin_acceso(monkeypatch):
    from app import plane as pl
    from app.plane import NotFound
    vistos = []
    monkeypatch.setattr(api, "projects", lambda force=False: {"a": {"name": "A"}, "b": {"name": "B"}, "c": {"name": "C"}})

    def idx(pid, force=False):
        vistos.append(pid)
        if pid == "b":
            raise NotFound(pid)
        return {}

    monkeypatch.setattr(api, "project_index", idx)
    monkeypatch.setattr(pl.time, "sleep", lambda s: (_ for _ in ()).throw(SystemExit))
    try:
        pl._warm_loop()
    except SystemExit:
        pass
    assert vistos == ["a", "b", "c"]


def test_has_access(monkeypatch):
    from app.plane import NotFound, PlaneAPI
    p = PlaneAPI()
    monkeypatch.setattr(p, "_get", lambda path, params=None: (_ for _ in ()).throw(NotFound(path)) if "sin" in path else {})
    assert p.has_access("con") is True and p.has_access("sin") is False


def test_sesion_sin_proyecto_en_url(monkeypatch):
    """Tarea abierta desde Inicio (?peekId=…): se busca en los proyectos de la persona."""
    from app import plane as pl
    P9, I9 = "99999999-9999-9999-9999-999999999999", "dddddddd-dddd-dddd-dddd-dddddddddddd"
    rutas = {
        "/projects/": [{"id": "otro", "is_member": True}, {"id": P9, "is_member": True}],
        f"/projects/{P9}/issues/{I9}/": {"id": I9, "name": "Prueba", "sequence_id": 3, "module_ids": [], "label_ids": []},
        f"/projects/{P9}/": {"name": "test", "identifier": "TEST"},
    }

    class R:
        def __init__(self, data): self.status_code, self._d = (200, data) if data is not None else (404, None)
        def json(self): return self._d

    class C:
        def __init__(self, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def get(self, url):
            return R(rutas.get(url.split("/api/workspaces/thebrandstudio", 1)[1]))

    monkeypatch.setattr(pl.httpx, "Client", C)
    item = pl.resolve_with_session("session-id=x", None, I9, None)
    assert item["project_id"] == P9 and item["key"] == "TEST-3" and item["project_name"] == "test"


def test_subtarea_nueva_no_recarga_el_proyecto(monkeypatch, fake_plane):
    """Una tarea que no está en caché se pide sola; nunca se vuelve a descargar el proyecto completo."""
    from app.plane import PlaneAPI
    p = PlaneAPI()
    llamadas = []
    idx = {"issues": {}, "labels": {"l1": "Insumo"}, "modules": {}, "issue_modules": {}, "loaded_at": 0}
    p._indexes[P1] = (0, idx)  # caché vencida
    monkeypatch.setattr(p, "projects", lambda force=False: {P1: {"id": P1, "name": "Vittali", "identifier": "VITT"}})

    def get(path, params=None):
        llamadas.append(path)
        return {"id": "sub-1", "name": "Subtarea", "sequence_id": 77, "labels": ["l1"]}

    monkeypatch.setattr(p, "_get", get)
    monkeypatch.setattr(p, "project_index", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no debe recargar")))
    r = p.resolve(project_id=P1, issue_id="sub-1")
    assert r["key"] == "VITT-77" and r["labels"] == ["Insumo"] and llamadas == [f"/projects/{P1}/issues/sub-1/"]
    r2 = p.resolve(project_id=P1, issue_id="sub-1")  # ahora sale de caché
    assert r2["key"] == "VITT-77" and len(llamadas) == 1
