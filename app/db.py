"""Almacenamiento en SQLite. Un archivo en el volumen /data."""
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,            -- id de usuario en Plane
    email TEXT NOT NULL,
    name TEXT NOT NULL,
    last_seen TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    workspace TEXT NOT NULL,
    project_id TEXT NOT NULL,
    issue_id TEXT NOT NULL,
    issue_key TEXT,                 -- p. ej. VITT-42 (copia al registrar)
    issue_name TEXT,
    project_name TEXT,              -- copia de nombres al registrar (respaldo para el reporte)
    modules TEXT,                   -- JSON: nombres de módulos
    labels TEXT,                    -- JSON: nombres de etiquetas
    started_at TEXT NOT NULL,       -- UTC ISO-8601
    ended_at TEXT,                  -- NULL = timer corriendo
    seconds INTEGER,
    note TEXT,
    source TEXT NOT NULL DEFAULT 'timer',   -- timer | manual
    forgotten_notified INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_entries_user ON entries(user_id, started_at);
CREATE INDEX IF NOT EXISTS ix_entries_started ON entries(started_at);
CREATE INDEX IF NOT EXISTS ix_entries_running ON entries(ended_at);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def parse(s: str) -> datetime:
    return datetime.fromisoformat(s)


@contextmanager
def conn():
    c = sqlite3.connect(config.DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init() -> None:
    os.makedirs(os.path.dirname(config.DB_PATH) or ".", exist_ok=True)
    with conn() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA)
        cols = {r["name"] for r in c.execute("PRAGMA table_info(entries)")}
        for col in ("project_name", "modules", "labels"):
            if col not in cols:
                c.execute(f"ALTER TABLE entries ADD COLUMN {col} TEXT")


# ---------- usuarios ----------
def upsert_user(user: dict) -> None:
    with conn() as c:
        c.execute(
            """INSERT INTO users(id, email, name, last_seen) VALUES(?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET email=excluded.email, name=excluded.name,
               last_seen=excluded.last_seen""",
            (user["id"], user["email"], user["name"], iso(now_utc())),
        )


def users() -> dict[str, dict]:
    with conn() as c:
        return {r["id"]: dict(r) for r in c.execute("SELECT * FROM users")}


def user_by_email(email: str) -> dict | None:
    with conn() as c:
        r = c.execute("SELECT * FROM users WHERE lower(email)=?", (email.lower(),)).fetchone()
        return dict(r) if r else None


# ---------- registros ----------
def _close(c, row, end: datetime) -> None:
    start = parse(row["started_at"])
    secs = max(0, int((end - start).total_seconds()))
    c.execute("UPDATE entries SET ended_at=?, seconds=? WHERE id=?", (iso(end), secs, row["id"]))


def running(user_id: str) -> dict | None:
    with conn() as c:
        r = c.execute(
            "SELECT * FROM entries WHERE user_id=? AND ended_at IS NULL ORDER BY id DESC LIMIT 1",
            (user_id,),
        ).fetchone()
        return dict(r) if r else None


def running_all() -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM entries WHERE ended_at IS NULL")]


def _snap(item: dict) -> tuple:
    return (item["project_id"], item["issue_id"], item.get("key"), item.get("name"), item.get("project_name"),
            json.dumps(item.get("modules") or [], ensure_ascii=False),
            json.dumps(item.get("labels") or [], ensure_ascii=False))


_SNAP_COLS = "project_id, issue_id, issue_key, issue_name, project_name, modules, labels"


def start(user_id: str, workspace: str, item: dict) -> dict:
    """Inicia un timer. Si había otro corriendo, lo cierra primero (un timer por persona)."""
    now = now_utc()
    with conn() as c:
        for r in c.execute("SELECT * FROM entries WHERE user_id=? AND ended_at IS NULL", (user_id,)).fetchall():
            _close(c, r, now)
        cur = c.execute(
            f"""INSERT INTO entries(user_id, workspace, {_SNAP_COLS}, started_at, source, created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (user_id, workspace, *_snap(item), iso(now), "timer", iso(now)),
        )
        return dict(c.execute("SELECT * FROM entries WHERE id=?", (cur.lastrowid,)).fetchone())


def stop(user_id: str) -> dict | None:
    now = now_utc()
    with conn() as c:
        rows = c.execute("SELECT * FROM entries WHERE user_id=? AND ended_at IS NULL", (user_id,)).fetchall()
        for r in rows:
            _close(c, r, now)
        if not rows:
            return None
        return dict(c.execute("SELECT * FROM entries WHERE id=?", (rows[-1]["id"],)).fetchone())


def add_manual(user_id: str, workspace: str, item: dict, started_at: datetime, seconds: int,
               note: str | None) -> dict:
    from datetime import timedelta
    end = started_at + timedelta(seconds=seconds)
    with conn() as c:
        cur = c.execute(
            f"""INSERT INTO entries(user_id, workspace, {_SNAP_COLS}, started_at, ended_at, seconds, note,
                   source, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (user_id, workspace, *_snap(item), iso(started_at), iso(end), seconds, note, "manual", iso(now_utc())),
        )
        return dict(c.execute("SELECT * FROM entries WHERE id=?", (cur.lastrowid,)).fetchone())


def list_entries(user_id: str, start_utc: datetime, end_utc: datetime) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM entries WHERE user_id=? AND started_at>=? AND started_at<? ORDER BY started_at DESC",
            (user_id, iso(start_utc), iso(end_utc)),
        )]


def get_entry(entry_id: int) -> dict | None:
    with conn() as c:
        r = c.execute("SELECT * FROM entries WHERE id=?", (entry_id,)).fetchone()
        return dict(r) if r else None


def update_entry(user_id: str, entry_id: int, minutes: float | None, note: str | None) -> dict | None:
    """Corrige un registro propio. Si se da duración a uno que sigue corriendo, se cierra con esa duración."""
    from datetime import timedelta
    with conn() as c:
        r = c.execute("SELECT * FROM entries WHERE id=? AND user_id=?", (entry_id, user_id)).fetchone()
        if not r:
            return None
        if minutes is not None:
            secs = max(0, int(round(minutes * 60)))
            end = parse(r["started_at"]) + timedelta(seconds=secs)
            c.execute("UPDATE entries SET seconds=?, ended_at=? WHERE id=?", (secs, iso(end), entry_id))
        if note is not None:
            c.execute("UPDATE entries SET note=? WHERE id=?", (note.strip() or None, entry_id))
        return dict(c.execute("SELECT * FROM entries WHERE id=?", (entry_id,)).fetchone())


def delete_entry(user_id: str, entry_id: int) -> bool:
    with conn() as c:
        return c.execute("DELETE FROM entries WHERE id=? AND user_id=?", (entry_id, user_id)).rowcount > 0


def closed_between(start_utc: datetime, end_utc: datetime) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM entries WHERE ended_at IS NOT NULL AND started_at>=? AND started_at<? ORDER BY started_at",
            (iso(start_utc), iso(end_utc)),
        )]


def seconds_between(user_id: str, start_utc: datetime, end_utc: datetime) -> int:
    """Segundos registrados (incluye el timer en curso hasta ahora)."""
    now = now_utc()
    total = 0
    for e in list_entries(user_id, start_utc, end_utc):
        if e["ended_at"]:
            total += e["seconds"] or 0
        else:
            total += max(0, int((now - parse(e["started_at"])).total_seconds()))
    return total


def auto_stop(entry_id: int, end: datetime, label: str) -> dict | None:
    """Cierra un timer que sigue corriendo a la hora `end` y lo marca en la nota."""
    with conn() as c:
        r = c.execute("SELECT * FROM entries WHERE id=? AND ended_at IS NULL", (entry_id,)).fetchone()
        if not r:
            return None
        _close(c, r, max(end, parse(r["started_at"])))
        note = f"{r['note']} · {label}" if r["note"] else label
        c.execute("UPDATE entries SET note=?, forgotten_notified=1 WHERE id=?", (note, entry_id))
        return dict(c.execute("SELECT * FROM entries WHERE id=?", (entry_id,)).fetchone())


def mark_forgotten(entry_id: int) -> None:
    with conn() as c:
        c.execute("UPDATE entries SET forgotten_notified=1 WHERE id=?", (entry_id,))


def meta_get(key: str) -> str | None:
    with conn() as c:
        r = c.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return r["value"] if r else None


def meta_set(key: str, value: str) -> None:
    with conn() as c:
        c.execute("INSERT INTO meta(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (key, value))
