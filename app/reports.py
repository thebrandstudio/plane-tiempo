"""Agregación de horas para el reporte, el CSV y el resumen semanal."""
import csv
import json
import io
from datetime import date, datetime, time, timedelta

from . import config, db
from .plane import api

DIMENSIONS = {
    "project": "Proyecto",
    "module": "Módulo",
    "user": "Persona",
    "label": "Etiqueta",
    "issue": "Elemento",
}
SIN = {"project": "(sin proyecto)", "module": "(sin módulo)", "user": "(desconocido)",
       "label": "(sin etiqueta)", "issue": "(sin elemento)"}


def local_range(start: date, end: date) -> tuple[datetime, datetime]:
    """[start, end] en hora local → límites UTC (end inclusivo)."""
    a = datetime.combine(start, time.min, tzinfo=config.TZ)
    b = datetime.combine(end + timedelta(days=1), time.min, tzinfo=config.TZ)
    return a, b


def enrich(entries: list[dict]) -> list[dict]:
    """Agrega nombres de proyecto, módulos, etiquetas y persona a cada registro."""
    users = db.users()
    try:
        projects = api.projects()
    except Exception:
        projects = {}
    indexes: dict[str, dict | None] = {}
    rows = []
    for e in entries:
        pid = e["project_id"]
        if pid not in indexes:
            try:  # primero la caché (la precarga la mantiene); solo si no hay, se pide a Plane
                indexes[pid] = api._cached_index(pid) or api.project_index(pid)
            except Exception:
                indexes[pid] = None
        idx = indexes[pid]
        modules, labels = [], []
        info = idx["issues"].get(e["issue_id"]) if idx else None
        if info:
            modules = [idx["modules"].get(m, "") for m in idx["issue_modules"].get(e["issue_id"], [])]
            labels = [idx["labels"].get(l, "") for l in info["labels"]]
        else:  # la API key no ve el proyecto o el elemento: usa los nombres guardados al registrar
            modules = json.loads(e.get("modules") or "[]")
            labels = json.loads(e.get("labels") or "[]")
        p = projects.get(pid) or {"name": e.get("project_name") or ""}
        u = users.get(e["user_id"], {})
        started = db.parse(e["started_at"]).astimezone(config.TZ)
        rows.append({
            "id": e["id"],
            "date": started.date().isoformat(),
            "start": started.strftime("%H:%M"),
            "project": p.get("name") or "",
            "module": [m for m in modules if m],
            "label": [l for l in labels if l],
            "user": u.get("name") or u.get("email") or "",
            "email": u.get("email", ""),
            "issue": f"{e['issue_key'] or ''} {e['issue_name'] or ''}".strip(),
            "issue_key": e["issue_key"] or "",
            "issue_name": e["issue_name"] or "",
            "seconds": e["seconds"] or 0,
            "note": e["note"] or "",
            "source": e["source"],
            "project_id": pid,
        })
    return rows


def _values(row: dict, dim: str) -> list[str]:
    v = row[dim]
    if isinstance(v, list):
        return v or [SIN[dim]]
    return [v or SIN[dim]]


def aggregate(rows: list[dict], dims: list[str]) -> dict:
    """Suma horas agrupando por 1 o 2 dimensiones.

    Un registro con varios módulos o etiquetas cuenta en cada uno, así que la suma de
    filas puede ser mayor que el total real; el total se calcula aparte.
    """
    groups: dict[tuple, dict] = {}
    for r in rows:
        combos = [()]
        for d in dims:
            combos = [c + (v,) for c in combos for v in _values(r, d)]
        for c in combos:
            g = groups.setdefault(c, {"keys": list(c), "seconds": 0, "entries": 0})
            g["seconds"] += r["seconds"]
            g["entries"] += 1
    out = sorted(groups.values(), key=lambda g: (-g["seconds"]))
    if len(dims) == 2:  # agrupa visualmente por la primera dimensión
        firsts: dict[str, int] = {}
        for g in out:
            firsts[g["keys"][0]] = firsts.get(g["keys"][0], 0) + g["seconds"]
        out.sort(key=lambda g: (-firsts[g["keys"][0]], g["keys"][0], -g["seconds"]))
    for g in out:
        g["hours"] = round(g["seconds"] / 3600, 2)
    total = sum(r["seconds"] for r in rows)
    multi = any(d in ("module", "label") for d in dims)
    return {"dims": dims, "headers": [DIMENSIONS[d] for d in dims], "rows": out,
            "total_seconds": total, "total_hours": round(total / 3600, 2), "entries": len(rows),
            "overlap_note": multi}


def build(start: date, end: date, dims: list[str], project_id: str | None = None) -> dict:
    a, b = local_range(start, end)
    entries = db.closed_between(a, b)
    if project_id:
        entries = [e for e in entries if e["project_id"] == project_id]
    rows = enrich(entries)
    res = aggregate(rows, dims)
    res.update({"from": start.isoformat(), "to": end.isoformat()})
    return res


def csv_detail(start: date, end: date, project_id: str | None = None) -> str:
    a, b = local_range(start, end)
    entries = db.closed_between(a, b)
    if project_id:
        entries = [e for e in entries if e["project_id"] == project_id]
    rows = enrich(entries)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["fecha", "inicio", "persona", "correo", "proyecto", "modulos", "etiquetas", "clave",
                "elemento", "horas", "minutos", "nota", "origen"])
    for r in rows:
        w.writerow([r["date"], r["start"], r["user"], r["email"], r["project"], " | ".join(r["module"]),
                    " | ".join(r["label"]), r["issue_key"], r["issue_name"], round(r["seconds"] / 3600, 2),
                    round(r["seconds"] / 60), r["note"], r["source"]])
    return "﻿" + buf.getvalue()  # BOM para que Excel respete acentos


def fmt_hm(seconds: int) -> str:
    h, m = divmod(int(round(seconds / 60)), 60)
    return f"{h}h {m:02d}m"
