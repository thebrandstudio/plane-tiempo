"""Cliente de la API pública de Plane (v1) para nombres de proyectos, módulos, etiquetas y elementos.

Usa una API key de un administrador que sea miembro de todos los proyectos.
Todo se guarda en caché para respetar el límite de ~60 peticiones/minuto de Plane.
"""
import os
import threading
import time

import httpx

from . import config

UUID_LEN = 36
_CACHE_TTL = 1800       # 30 min
_MIN_INTERVAL = 1.1     # s entre peticiones (límite de Plane)
# La API de Plane puede tener un solo worker (GUNICORN_WORKERS=1): la precarga en segundo plano
# deja más aire entre peticiones para no hacer esperar al equipo.
_BG_INTERVAL = float(os.environ.get("PLANE_BG_INTERVAL", "4") or 4)
_WARM_EVERY = int(os.environ.get("PLANE_WARM_EVERY", "1800") or 1800)  # s entre precargas
_DENIED_TTL = 3600      # no reintentar proyectos sin acceso durante 1 h


class NotFound(Exception):
    pass


class PlaneAPI:
    def __init__(self) -> None:
        self.base = f"{config.PLANE_URL}/api/v1/workspaces/{config.PLANE_WORKSPACE}"
        self._client = httpx.Client(timeout=20, headers={"X-API-Key": config.PLANE_API_KEY,
                                                         "Accept": "application/json"})
        self._last = 0.0
        self._local = threading.local()      # .background = True en el hilo de precarga
        self._denied: dict[str, float] = {}  # proyectos sin acceso → hasta cuándo no reintentar
        self._req_lock = threading.Lock()
        self._lock = threading.Lock()
        self._projects: tuple[float, dict] | None = None
        self._indexes: dict[str, tuple[float, dict]] = {}

    # ---------- HTTP ----------
    def _get(self, path: str, params: dict | None = None):
        if not config.PLANE_API_KEY:
            raise RuntimeError("Falta PLANE_API_KEY")
        for attempt in range(4):
            with self._req_lock:
                gap = _BG_INTERVAL if getattr(self._local, "background", False) else _MIN_INTERVAL
                wait = self._last + gap - time.time()
                if wait > 0:
                    time.sleep(wait)
                self._last = time.time()
                r = self._client.get(self.base + path, params=params)
            if r.status_code in (403, 404):  # 403: la cuenta de la key no es miembro del proyecto
                raise NotFound(path)
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(2 * (attempt + 1))
                continue
            r.raise_for_status()
            return r.json()
        r.raise_for_status()

    def _list(self, path: str, params: dict | None = None) -> list:
        """Lista completa, siguiendo la paginación por cursor de Plane."""
        params = dict(params or {})
        params.setdefault("per_page", 100)
        out: list = []
        for _ in range(200):  # tope de seguridad
            data = self._get(path, params)
            if isinstance(data, list):
                return out + data
            out.extend(data.get("results", []))
            if not data.get("next_page_results") or not data.get("next_cursor"):
                break
            params["cursor"] = data["next_cursor"]
        return out

    # ---------- caché ----------
    def projects(self, force: bool = False) -> dict[str, dict]:
        with self._lock:
            if not force and self._projects and self._projects[0] > time.time():
                return self._projects[1]
        data = {str(p["id"]): {"id": str(p["id"]), "name": p.get("name", ""),
                               "identifier": (p.get("identifier") or "").upper()}
                for p in self._list("/projects/")}
        with self._lock:
            self._projects = (time.time() + _CACHE_TTL, data)
        return data

    def project_index(self, project_id: str, force: bool = False) -> dict:
        """Elementos, etiquetas y módulos de un proyecto, con el módulo de cada elemento."""
        with self._lock:
            hit = self._indexes.get(project_id)
            if not force and hit and hit[0] > time.time():
                return hit[1]
            if self._denied.get(project_id, 0) > time.time():
                raise NotFound(project_id)
        try:
            return self._load_index(project_id)
        except NotFound:
            with self._lock:
                self._denied[project_id] = time.time() + _DENIED_TTL
            raise

    def _load_index(self, project_id: str) -> dict:
        issues = {str(it["id"]): self._info(it) for it in self._list(f"/projects/{project_id}/issues/")}
        labels = {str(l["id"]): l.get("name", "") for l in self._list(f"/projects/{project_id}/labels/")}
        modules: dict[str, str] = {}
        issue_modules: dict[str, list[str]] = {}
        for m in self._list(f"/projects/{project_id}/modules/"):
            mid = str(m["id"])
            modules[mid] = m.get("name", "")
            for mi in self._list(f"/projects/{project_id}/modules/{mid}/module-issues/"):
                iid = mi.get("issue") or mi.get("issue_id") or mi.get("id")
                if isinstance(iid, dict):
                    iid = iid.get("id")
                if iid:
                    issue_modules.setdefault(str(iid), []).append(mid)
        idx = {"issues": issues, "labels": labels, "modules": modules, "issue_modules": issue_modules,
               "loaded_at": time.time()}
        with self._lock:
            self._indexes[project_id] = (time.time() + _CACHE_TTL, idx)
        return idx

    def has_access(self, project_id: str) -> bool:
        """True si la cuenta de la key puede leer las tareas del proyecto.

        Ojo: un admin del workspace ve TODOS los proyectos en /projects/, aunque no sea miembro;
        estar en esa lista no significa poder leer sus tareas.
        """
        try:
            self._get(f"/projects/{project_id}/issues/", {"per_page": 1})
            with self._lock:
                self._denied.pop(project_id, None)
            return True
        except NotFound:
            return False

    def _key(self, project_id: str, seq) -> str | None:
        p = self.projects().get(project_id)
        if p and p["identifier"] and seq is not None:
            return f"{p['identifier']}-{seq}"
        return None

    def _cached_index(self, project_id: str) -> dict | None:
        """Índice en caché (aunque esté vencido) sin pedir nada a Plane."""
        with self._lock:
            hit = self._indexes.get(project_id)
        return hit[1] if hit else None

    def _result(self, project_id: str, issue_id: str, info: dict) -> dict:
        idx = self._cached_index(project_id) or {"modules": {}, "issue_modules": {}, "labels": {}}
        mods = info.get("modules")
        if mods is None:
            mods = [idx["modules"].get(m, "") for m in idx["issue_modules"].get(issue_id, [])]
        return {"project_id": project_id, "issue_id": issue_id, "name": info["name"],
                "key": self._key(project_id, info["seq"]),
                "project_name": self.projects().get(project_id, {}).get("name", ""),
                "modules": [m for m in mods if m],
                "labels": [idx["labels"].get(l, "") for l in info["labels"] if idx["labels"].get(l)],
                "via": "api_key"}

    @staticmethod
    def _info(it: dict) -> dict:
        labels = it.get("labels") or it.get("label_ids") or []
        return {"name": it.get("name", ""), "seq": it.get("sequence_id"),
                "labels": [str(l["id"] if isinstance(l, dict) else l) for l in labels]}

    def _remember(self, project_id: str, issue_id: str, info: dict) -> None:
        idx = self._cached_index(project_id)
        if idx is not None:
            with self._lock:
                idx["issues"][issue_id] = info

    def _fetch_issue(self, project_id: str, issue_id: str) -> dict | None:
        """Una sola petición por el elemento (nunca se descarga el proyecto completo por una tarea)."""
        if self._denied.get(project_id, 0) > time.time():
            raise NotFound(project_id)
        try:
            it = self._get(f"/projects/{project_id}/issues/{issue_id}/")
        except NotFound:
            return None
        info = self._info(it)
        self._remember(project_id, issue_id, info)
        return info

    def resolve(self, project_id: str | None = None, issue_id: str | None = None,
                key: str | None = None) -> dict:
        """Encuentra un elemento por (proyecto, id), por id solo, o por clave tipo VITT-42.

        Usa lo que haya en caché y, si falta, pide solo ese elemento: abrir tareas y subtareas no debe
        cargar a la API de Plane (que puede tener un solo worker).
        """
        if issue_id and project_id:
            idx = self._cached_index(project_id)
            info = idx["issues"].get(issue_id) if idx else None
            if info is None:
                info = self._fetch_issue(project_id, issue_id)
            if info:
                return self._result(project_id, issue_id, info)
            raise NotFound(issue_id)
        if key:
            ident, _, seq = key.upper().rpartition("-")
            if not ident or not seq.isdigit():
                raise NotFound(key)
            pid = next((p["id"] for p in self.projects().values() if p["identifier"] == ident), None)
            if pid is None:
                raise NotFound(key)
            idx = self._cached_index(pid)
            if idx:
                for iid, info in idx["issues"].items():
                    if str(info["seq"]) == seq:
                        return self._result(pid, iid, info)
            if self._denied.get(pid, 0) > time.time():
                raise NotFound(key)
            for path in (f"/work-items/{key.upper()}/", f"/issues/{key.upper()}/"):
                try:
                    it = self._get(path)
                except NotFound:
                    continue
                except Exception:
                    break
                if it and it.get("id"):
                    info = self._info(it)
                    iid = str(it["id"])
                    self._remember(pid, iid, info)
                    return self._result(pid, iid, info)
            raise NotFound(key)
        if issue_id:
            # sin proyecto (vistas del workspace): solo lo que ya está en caché; si no, el respaldo
            # con la sesión de la persona lo busca
            with self._lock:
                cached = [(pid, v[1]) for pid, v in self._indexes.items()]
            for pid, idx in cached:
                info = idx["issues"].get(issue_id)
                if info:
                    return self._result(pid, issue_id, info)
            raise NotFound(issue_id)
        raise NotFound("sin datos")


api = PlaneAPI()


def _items(data) -> list:
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return data.get("results") or []
    return []


def resolve_with_session(cookie: str, project_id: str | None, issue_id: str | None, key: str | None) -> dict:
    """Plan B: identifica el elemento con la sesión de quien usa el widget (API interna de Plane).

    Sirve cuando la cuenta de la API key no es miembro del proyecto. La API interna puede cambiar
    entre versiones de Plane; por eso solo se usa como respaldo.
    """
    base = f"{config.PLANE_URL}/api/workspaces/{config.PLANE_WORKSPACE}"
    with httpx.Client(timeout=10, headers={"Cookie": cookie, "Accept": "application/json"}) as c:
        def get(path):
            r = c.get(base + path)
            return r.json() if r.status_code == 200 else None

        d = None
        if not issue_id and key:
            for path in (f"/work-items/{key}/", f"/issues/{key}/"):
                d = get(path)
                if d and d.get("id"):
                    issue_id = str(d["id"])
                    project_id = str(d.get("project_id") or d.get("project") or "") or None
                    break
                d = None
        if issue_id and not project_id:
            # Vistas del workspace (Inicio, Tu trabajo…): la URL no trae el proyecto. Se busca en los
            # proyectos de la persona, con su sesión.
            for p in _items(get("/projects/")):
                pid = str(p.get("id") or "")
                if not pid or p.get("is_member") is False:
                    continue
                for path in (f"/projects/{pid}/issues/{issue_id}/", f"/projects/{pid}/work-items/{issue_id}/"):
                    cand = get(path)
                    if cand and cand.get("id"):
                        d, project_id = cand, pid
                        break
                if project_id:
                    break
        if not issue_id or not project_id:
            raise NotFound(key or issue_id or "sin datos")
        if d is None:
            for path in (f"/projects/{project_id}/issues/{issue_id}/", f"/projects/{project_id}/work-items/{issue_id}/"):
                d = get(path)
                if d and d.get("id"):
                    break
                d = None
        if not d:
            raise NotFound(issue_id)
        project = get(f"/projects/{project_id}/") or {}
        mod_ids = [str(m) for m in (d.get("module_ids") or [])]
        lab_ids = [str(l["id"] if isinstance(l, dict) else l) for l in (d.get("label_ids") or d.get("labels") or [])]
        modules = {str(m["id"]): m.get("name", "") for m in _items(get(f"/projects/{project_id}/modules/"))} if mod_ids else {}
        labels = {str(l["id"]): l.get("name", "") for l in _items(get(f"/projects/{project_id}/issue-labels/"))} if lab_ids else {}
    ident = (project.get("identifier") or "").upper()
    seq = d.get("sequence_id")
    return {"project_id": str(project_id), "issue_id": str(issue_id), "name": d.get("name", ""),
            "key": f"{ident}-{seq}" if ident and seq is not None else key,
            "project_name": project.get("name", ""),
            "modules": [modules.get(m, "") for m in mod_ids if modules.get(m)],
            "labels": [labels.get(l, "") for l in lab_ids if labels.get(l)],
            "via": "session"}


def _warm_loop() -> None:
    """Precarga proyectos y elementos (cada PLANE_WARM_EVERY s), despacio para no saturar la API de Plane."""
    import logging
    log = logging.getLogger("tiempo.plane")
    while True:
        sin_acceso = []
        api._local.background = True
        try:
            for pid, p in api.projects(force=True).items():
                try:
                    api.project_index(pid, force=True)
                except NotFound:
                    sin_acceso.append(p.get("name") or pid)
                except Exception:
                    log.exception("No se pudo precargar el proyecto %s", p.get("name") or pid)
        except Exception:
            log.exception("No se pudo obtener la lista de proyectos de Plane")
        finally:
            api._local.background = False
        if sin_acceso:
            log.info("La cuenta de la API key no es miembro de: %s", ", ".join(sorted(sin_acceso)))
        time.sleep(_WARM_EVERY)


def start_warmer() -> None:
    if config.PLANE_API_KEY:
        threading.Thread(target=_warm_loop, name="tiempo-warmer", daemon=True).start()
