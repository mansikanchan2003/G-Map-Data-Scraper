"""
Chat with DISHA's knowledge of the project, read from the code itself so it never goes stale
(23 Dec 2026).

What it holds, all worked out when it is first asked for and then kept in memory:
- every file under src/ with its module (src/architecture/modules.py), the first line of its
  docstring and its public functions with theirs (read with `ast`, nothing is imported);
- every API route of the FastAPI app (method, path, the file it lives in);
- every database table from SQLAlchemy's metadata (model class, file, columns, purpose) and,
  on request, how many rows each has (cached for a minute);
- every agent: the switches (agent_controls), the agents telemetry follows (agent_telemetry)
  and the worker types (template_workers.WorkerType) with the parent agents that may run them,
  read from the allowlist in template_workers.execute();
- the website's tabs, views and components, and the headings of README.md and knowledge/*.md.

The website and the docs are not inside the app's image (the Dockerfile copies src/ only), so
those last parts come from a snapshot, disha_chat_static.json, written by

    python -m src.services.disha_chat_index --write-static

A test fails when the snapshot no longer matches frontend/ and knowledge/, so it is refreshed in
the same commit that changes them. `python -m src.services.disha_chat_index` prints the counts.
"""
import ast
import hashlib
import json
import os
import re
import sys
import threading
import time
from typing import Dict, List, Optional

SRC = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
REPO = os.path.normpath(os.path.join(SRC, ".."))
STATIC = os.path.join(os.path.dirname(__file__), "disha_chat_static.json")

_lock = threading.Lock()
_index: Optional[dict] = None
_rows: Dict[str, object] = {"at": 0.0, "counts": {}}
ROWS_TTL = 60.0


def first_line(doc: Optional[str]) -> str:
    for line in (doc or "").strip().splitlines():
        line = line.strip()
        if line:
            return line[:240]
    return ""


def _doc_summary(doc: Optional[str]) -> str:
    """The docstring's first paragraph in one line (at most 240 characters)."""
    para = re.split(r"\n\s*\n", (doc or "").strip(), maxsplit=1)[0]
    return " ".join(para.split())[:240]


# --- Python files and their public functions ---------------------------------------------

def _py_files() -> List[str]:
    out = []
    for root, dirs, files in os.walk(SRC):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for f in files:
            if f.endswith(".py"):
                out.append(os.path.relpath(os.path.join(root, f), SRC).replace(os.sep, "/")[:-3])
    return sorted(out)


def scan_python() -> dict:
    from src.architecture.boundaries import module_of
    files, functions = [], []
    for rel in _py_files():
        path = os.path.join(SRC, rel + ".py")
        try:
            tree = ast.parse(open(path, encoding="utf-8").read(), filename=path)
        except (SyntaxError, OSError, UnicodeDecodeError):
            continue
        names = []
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
                names.append(node.name)
                functions.append({"name": node.name, "file": f"src/{rel}.py", "line": node.lineno,
                                  "doc": first_line(ast.get_docstring(node))})
        files.append({"path": f"src/{rel}.py", "module": module_of(rel) or "", "doc": _doc_summary(ast.get_docstring(tree)),
                      "functions": len(names)})
    return {"files": files, "functions": functions}


# --- Tables -------------------------------------------------------------------------------

def scan_tables() -> List[dict]:
    import src.models  # noqa: F401  (registers every model on the metadata)
    from src.database import Base
    by_table = {}
    for mapper in Base.registry.mappers:
        cls = mapper.class_
        table = getattr(cls, "__tablename__", None)
        if table:
            by_table[table] = cls
    out = []
    for t in sorted(Base.metadata.tables.values(), key=lambda t: t.name):
        cls = by_table.get(t.name)
        module = getattr(cls, "__module__", "") if cls else ""
        out.append({"name": t.name, "model": cls.__name__ if cls else "",
                    "file": (module.replace(".", "/") + ".py") if module else "",
                    "purpose": _doc_summary(cls.__doc__) if cls and cls.__doc__ else "",
                    "columns": [c.name for c in t.columns]})
    return out


def row_counts(db, tables: Optional[List[str]] = None) -> Dict[str, dict]:
    """Rows per table, cached for a minute. On Postgres the planner's estimate for big tables
    (marked approximate) and an exact count(*) for small ones; on SQLite always exact."""
    from sqlalchemy import text
    now = time.time()
    if now - float(_rows["at"]) < ROWS_TTL and _rows["counts"]:
        return _rows["counts"]  # type: ignore[return-value]
    # Every table at once, whatever was asked for, so the minute's cache is complete.
    tables = [t["name"] for t in get()["tables"]]
    counts: Dict[str, dict] = {}
    dialect = db.bind.dialect.name if db.bind is not None else ""
    estimates = {}
    if dialect == "postgresql":
        try:
            for name, est in db.execute(text(
                    "SELECT c.relname, c.reltuples FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE c.relkind = 'r' AND n.nspname = current_schema()")):
                estimates[name] = float(est)
        except Exception:
            db.rollback()
    for name in tables:
        est = estimates.get(name)
        if est is not None and est >= 10_000:
            counts[name] = {"rows": int(est), "approx": True}
            continue
        try:
            counts[name] = {"rows": int(db.execute(text(f'SELECT count(*) FROM "{name}"')).scalar() or 0), "approx": False}
        except Exception:
            db.rollback()
            counts[name] = {"rows": None, "approx": False}
    _rows.update(at=now, counts=counts)
    return counts


# --- Routes -------------------------------------------------------------------------------

def scan_routes(app=None) -> List[dict]:
    from fastapi.routing import APIRoute
    if app is None:
        from src.main import app as main_app
        app = main_app
    def api_routes(routes):
        for r in routes:
            if isinstance(r, APIRoute):
                yield r
            elif hasattr(r, "effective_route_contexts"):
                # Newer FastAPI keeps an included router as one entry (fastapi.routing._IncludedRouter).
                for ctx in r.effective_route_contexts():
                    if getattr(ctx, "endpoint", None) is not None and getattr(ctx, "methods", None):
                        yield ctx

    out = []
    for r in api_routes(app.routes):
        module = getattr(r.endpoint, "__module__", "") or ""
        out.append({"methods": sorted(m for m in r.methods if m not in ("HEAD", "OPTIONS")), "path": r.path,
                    "file": module.replace(".", "/") + ".py", "name": r.name,
                    "doc": first_line(r.endpoint.__doc__) or (r.summary or "")})
    return out


# --- Agents and workers -------------------------------------------------------------------

def _slug(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")


def worker_parents() -> Dict[str, List[str]]:
    """Worker type value -> the parent agents template_workers.execute() lets run it, read from
    the allowlist's own `if` tests (so a change there shows here)."""
    from src.services import template_workers as tw
    path = tw.__file__
    tree = ast.parse(open(path, encoding="utf-8").read(), filename=path)
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "execute")
    all_parents: List[str] = []
    pairs: Dict[str, set] = {}

    def strings(node) -> List[str]:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return [node.value]
        if isinstance(node, (ast.Set, ast.Tuple, ast.List)):
            return [e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
        return []

    for node in fn.body:
        if not isinstance(node, ast.If):
            continue
        workers, parents = set(), []
        for sub in ast.walk(node.test):
            if isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Name) and sub.value.id == "WorkerType":
                workers.add(tw.WorkerType[sub.attr].value)
            if isinstance(sub, ast.Compare) and isinstance(sub.left, ast.Attribute) and sub.left.attr == "parent_agent":
                for c in sub.comparators:
                    parents.extend(strings(c))
        if parents and not workers:
            all_parents.extend(parents)
        for w in workers:
            pairs.setdefault(w, set()).update(parents)
    out = {}
    for w in tw.WorkerType:
        ps = sorted(pairs.get(w.value, set())) or sorted(all_parents)
        out[w.value] = ps
    out["__parents__"] = list(dict.fromkeys(all_parents))
    return out


def switch_for_parent(parent: str) -> Optional[str]:
    """The agent_controls switch a worker's parent agent answers to: the same key, the same name
    (Reply Reader = reply_reader), or a key ending in it (bot_nudges = nudges)."""
    from src.services import agent_controls
    if parent in agent_controls.AGENTS:
        return parent
    for key, meta in agent_controls.AGENTS.items():
        if _slug(meta["label"]) == parent:
            return key
    for key in agent_controls.AGENTS:
        if key.endswith("_" + parent):
            return key
    return None


def scan_agents() -> dict:
    from src.services import agent_controls, agent_telemetry
    from src.services import template_workers as tw
    wp = worker_parents()
    parents = wp.pop("__parents__")
    switches = [{"key": k, "label": m["label"], "does": m.get("does", ""), "model": m.get("model", ""),
                 "on_means": m.get("on", ""), "off_means": m.get("off", ""), "default": m.get("default", True)}
                for k, m in agent_controls.AGENTS.items()]
    context = [{"key": k, "label": m["label"], "about": m["about"]} for k, m in agent_controls.CONTEXT.items()]
    workers = [{"key": w.value, "name": w.name, "parents": wp[w.value]} for w in tw.WorkerType]
    parent_rows = []
    for p in parents:
        sw = switch_for_parent(p)
        parent_rows.append({"key": p, "switch": sw,
                            "label": agent_controls.AGENTS[sw]["label"] if sw else p.replace("_", " ").title(),
                            "workers": [w["key"] for w in workers if p in w["parents"]]})
    return {"switches": switches, "context": context, "workers": workers, "parents": parent_rows,
            "telemetry": [{"key": k, "label": v} for k, v in agent_telemetry.AGENTS.items()]}


# --- The website and the docs (a snapshot; see the module docstring) ----------------------

def _read(path: str) -> str:
    try:
        return open(path, encoding="utf-8").read()
    except OSError:
        return ""


def _ts_doc(text: str) -> str:
    """The first line of a file's first /** ... */ or // comment block."""
    m = re.search(r"/\*\*?(.*?)\*/", text, re.S)
    if m:
        lines = [l.strip(" *\t") for l in m.group(1).splitlines()]
        line = next((l for l in lines if l), "")
        if line:
            return line[:200]
    return ""


def build_static(repo: str = REPO) -> dict:
    fe = os.path.join(repo, "frontend", "src")
    header = _read(os.path.join(fe, "components", "Header.tsx"))
    sidebar = _read(os.path.join(fe, "components", "Sidebar.tsx"))
    app_tsx = _read(os.path.join(fe, "App.tsx"))
    union = re.search(r"export type NavTab =([^;]+);", header)
    tab_ids = re.findall(r"'([\w-]+)'", union.group(1)) if union else []
    labels = {m[0]: (m[1], m[2]) for m in re.findall(
        r"\{ id: '([\w-]+)'(?: as NavTab)?, label: '([^']+)', icon: '([^']+)' \}", sidebar)}
    crumbs = {m[0]: (m[1], m[2]) for m in re.findall(
        r"'?([\w-]+)'?: \{ section: '([^']+)', sub: '([^']+)' \}", header)}
    views = {m[0]: m[1] for m in re.findall(r"shownTab === '([\w-]+)'[^<]{0,80}<\s*(\w+View)", app_tsx)}
    view_files = sorted(f[:-4] for f in os.listdir(os.path.join(fe, "views")) if f.endswith(".tsx")) \
        if os.path.isdir(os.path.join(fe, "views")) else []
    tab_of_view = {v: t for t, v in views.items()}
    tabs = []
    for t in tab_ids:
        label = labels.get(t, (None, None))[0] or crumbs.get(t, ("", t))[1].replace("-", " ").title()
        tabs.append({"id": t, "label": label, "icon": labels.get(t, (None, ""))[1] or "",
                     "section": crumbs.get(t, ("", ""))[0], "view": views.get(t, ""),
                     "view_file": f"frontend/src/views/{views[t]}.tsx" if t in views else ""})
    comp_dir = os.path.join(fe, "components")
    components = []
    used_in: Dict[str, List[str]] = {}
    for v in view_files:
        text = _read(os.path.join(fe, "views", v + ".tsx"))
        for c in re.findall(r"from '\.\./components/(\w+)'", text):
            used_in.setdefault(c, []).append(v)
    if os.path.isdir(comp_dir):
        for f in sorted(os.listdir(comp_dir)):
            if f.endswith(".tsx"):
                name = f[:-4]
                vs = sorted(set(used_in.get(name, [])))
                components.append({"name": name, "file": f"frontend/src/components/{f}",
                                   "doc": _ts_doc(_read(os.path.join(comp_dir, f))), "views": vs,
                                   "tabs": sorted({tab_of_view[v] for v in vs if v in tab_of_view})})
    view_rows = [{"name": v, "file": f"frontend/src/views/{v}.tsx", "tab": tab_of_view.get(v, ""),
                  "doc": _ts_doc(_read(os.path.join(fe, "views", v + ".tsx")))} for v in view_files]
    docs = []
    kdir = os.path.join(repo, "knowledge")
    sources = ["README.md"] + ([f"knowledge/{f}" for f in sorted(os.listdir(kdir)) if f.endswith(".md")]
                               if os.path.isdir(kdir) else [])
    # The knowledge packs (Eko's, the Super Admin portal's) are answers of their own, kept whole under
    # "knowledge" (src/services/disha_chat_kb.py); Eko's is Eko's alone, so its headings are not docs.
    from src.services import disha_chat_kb as kb
    packs = set(kb.PACKS.values())
    for rel in sources:
        if rel in packs:
            continue
        for line in _read(os.path.join(repo, rel)).splitlines():
            m = re.match(r"^(#{1,3})\s+(.+)", line)
            if m:
                docs.append({"file": rel, "level": len(m.group(1)), "heading": m.group(2).strip()[:200]})
    knowledge = kb.build_static(lambda rel: _read(os.path.join(repo, rel)))
    return {"tabs": tabs, "views": view_rows, "components": components, "docs": docs, "knowledge": knowledge}


def load_static() -> dict:
    try:
        with open(STATIC, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {"tabs": [], "views": [], "components": [], "docs": [], "knowledge": {}}


def write_static() -> dict:
    data = build_static()
    with open(STATIC, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1, sort_keys=True)
        fh.write("\n")
    return data


# --- The whole index ----------------------------------------------------------------------

def build(app=None) -> dict:
    from src.architecture.modules import MODULES
    started = time.perf_counter()
    py = scan_python()
    static = load_static()
    idx = {
        "modules": [{"name": m, "entries": len(e),
                     "files": [f["path"] for f in py["files"] if f["module"] == m]} for m, e in MODULES.items()],
        "files": py["files"], "functions": py["functions"],
        "tables": scan_tables(), "routes": scan_routes(app), "agents": scan_agents(),
        "tabs": static.get("tabs", []), "views": static.get("views", []),
        "components": static.get("components", []), "docs": static.get("docs", []),
        "knowledge": static.get("knowledge", {}),
    }
    blob = json.dumps(idx, sort_keys=True, default=str).encode()
    idx["version"] = hashlib.sha1(blob).hexdigest()[:12]
    idx["counts"] = counts(idx)
    idx["built_ms"] = round((time.perf_counter() - started) * 1000)
    return idx


def counts(idx: dict) -> dict:
    a = idx["agents"]
    return {"modules": len(idx["modules"]), "files": len(idx["files"]), "functions": len(idx["functions"]),
            "tables": len(idx["tables"]), "routes": len(idx["routes"]), "agents": len(a["switches"]),
            "context_sources": len(a["context"]), "workers": len(a["workers"]), "parent_agents": len(a["parents"]),
            "tabs": len(idx["tabs"]), "components": len(idx["components"])}


def get(app=None) -> dict:
    """The index, built once per process (a few hundred milliseconds) and then kept."""
    global _index
    if _index is None:
        with _lock:
            if _index is None:
                _index = build(app)
    return _index


def reset() -> None:
    global _index
    with _lock:
        _index = None
    _rows.update(at=0.0, counts={})


def warm_in_background() -> None:
    threading.Thread(target=lambda: get(), name="disha-chat-index", daemon=True).start()


def main(argv: List[str]) -> int:
    if "--write-static" in argv:
        data = write_static()
        sys.stdout.write(f"wrote {STATIC}: {len(data['tabs'])} tabs, {len(data['components'])} components, "
                         f"{len(data['docs'])} headings\n")
        return 0
    idx = build()
    if "--json" in argv:
        sys.stdout.write(json.dumps(idx, ensure_ascii=False, default=str) + "\n")
    else:
        sys.stdout.write(json.dumps({"version": idx["version"], "built_ms": idx["built_ms"], **idx["counts"]}, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
