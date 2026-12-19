"""Game Asset Manager: a small Flask + SQLite app to review generated game assets.

Everything an asset consists of (concept picture, 3D model picture, GLB, sprite sheets, GIFs) is uploaded
through the HTTP API, so the app can run on a server without file access. See README.md.
"""
import hmac
import io
import json
import mimetypes
import os
import re
import shutil
import sqlite3
import time
from datetime import datetime

from flask import Flask, Response, abort, g, jsonify, request, send_file, send_from_directory

try:  # optional: thumbnails
    from PIL import Image
except Exception:  # pragma: no cover
    Image = None

ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._~-]{0,79}$")
KINDS = ("concept_image", "model_image", "model_glb", "sprite_sheet", "sprite_atlas", "gif", "other")
IMG_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
ASSET_FIELDS = (
    "name", "description", "entity", "entity_name", "category", "generator", "generator_code", "style", "variant", "seed",
    "concept_prompt", "negative_prompt", "model_prompt", "model_method", "status", "source", "original_code", "notes",
)
JSON_FIELDS = ("tags", "games", "meta")
FB_STATUSES = ("open", "done", "wontfix")  # open = not worked in yet, done = worked into the asset, wontfix = decided against
ENTITY_ASSET_FIELDS = ("entity", "entity_name", "category")  # owned by the entity once an asset has one

SCHEMA = """
CREATE TABLE IF NOT EXISTS assets(
  id TEXT PRIMARY KEY, name TEXT, entity TEXT, entity_name TEXT, category TEXT, generator TEXT, generator_code TEXT,
  style TEXT, variant TEXT, seed TEXT, concept_prompt TEXT, negative_prompt TEXT, model_prompt TEXT, model_method TEXT,
  status TEXT DEFAULT 'concept', source TEXT, original_code TEXT, notes TEXT,
  tags TEXT DEFAULT '[]', games TEXT DEFAULT '[]', meta TEXT DEFAULT '{}', created_at REAL, updated_at REAL);
CREATE TABLE IF NOT EXISTS files(
  id INTEGER PRIMARY KEY AUTOINCREMENT, asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, name TEXT NOT NULL, label TEXT, mime TEXT, size INTEGER, width INTEGER, height INTEGER,
  sort INTEGER DEFAULT 0, meta TEXT DEFAULT '{}', created_at REAL, UNIQUE(asset_id, kind, name));
CREATE TABLE IF NOT EXISTS ratings(
  asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE, voter TEXT NOT NULL, stars INTEGER NOT NULL, ts REAL,
  PRIMARY KEY(asset_id, voter));
CREATE TABLE IF NOT EXISTS feedback(
  id INTEGER PRIMARY KEY AUTOINCREMENT, asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
  author TEXT, text TEXT NOT NULL, ts REAL);
CREATE TABLE IF NOT EXISTS collections(
  slug TEXT PRIMARY KEY, title TEXT, description TEXT, generator TEXT, game TEXT, source TEXT, site_index TEXT,
  meta TEXT DEFAULT '{}', created_at REAL, updated_at REAL);
CREATE TABLE IF NOT EXISTS collection_assets(
  slug TEXT NOT NULL REFERENCES collections(slug) ON DELETE CASCADE, asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
  position INTEGER DEFAULT 0, PRIMARY KEY(slug, asset_id));
CREATE TABLE IF NOT EXISTS pictures(
  id INTEGER PRIMARY KEY AUTOINCREMENT, slug TEXT NOT NULL REFERENCES collections(slug) ON DELETE CASCADE,
  path TEXT NOT NULL, caption TEXT, kind TEXT DEFAULT 'picture', mime TEXT, size INTEGER, width INTEGER, height INTEGER,
  position INTEGER DEFAULT 0, created_at REAL, UNIQUE(slug, path));
CREATE TABLE IF NOT EXISTS picture_assets(
  picture_id INTEGER NOT NULL REFERENCES pictures(id) ON DELETE CASCADE, asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
  PRIMARY KEY(picture_id, asset_id));
CREATE TABLE IF NOT EXISTS entities(
  code TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT);
CREATE INDEX IF NOT EXISTS i_files_asset ON files(asset_id);
CREATE INDEX IF NOT EXISTS i_fb_asset ON feedback(asset_id);
"""


VERSION = "1.4.0"   # shown by /api/health so a deployment can be told apart from an older image


def create_app(data_dir=None, token=None, protect_read=None):
    data_dir = os.path.abspath(data_dir or os.environ.get("DATA", "data"))
    token = token if token is not None else os.environ.get("TOKEN", "")
    if protect_read is None:
        protect_read = os.environ.get("PROTECT_READ", "") not in ("", "0")
    basic_user = os.environ.get("BASIC_USER", "")
    basic_pass = os.environ.get("BASIC_PASS", "")
    if bool(basic_user) != bool(basic_pass):
        raise RuntimeError("set both BASIC_USER and BASIC_PASS (or neither)")
    os.makedirs(data_dir, exist_ok=True)
    for sub in ("assets", "collections", "thumbs"):
        os.makedirs(os.path.join(data_dir, sub), exist_ok=True)
    db_path = os.path.join(data_dir, "gam.sqlite")
    c = sqlite3.connect(db_path, timeout=60, isolation_level=None)
    try:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA)
        # Migration of a database from an earlier release, in one write transaction: several gunicorn workers start at once and
        # must not both ALTER the same table.
        c.execute("BEGIN IMMEDIATE")
        for table, col, decl in (("assets", "description", "TEXT"), ("feedback", "status", "TEXT DEFAULT 'open'"),
                                 ("feedback", "resolved_at", "REAL"), ("feedback", "note", "TEXT"),
                                 ("collections", "date", "REAL")):
            if col not in [r[1] for r in c.execute(f"PRAGMA table_info({table})")]:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        c.execute("UPDATE feedback SET status='open' WHERE status IS NULL")
        c.execute("CREATE INDEX IF NOT EXISTS i_fb_status ON feedback(status)")
        # entities: one row per game object; every entity code that assets already use gets a row
        c.execute("""INSERT OR IGNORE INTO entities(code, name, category)
                     SELECT entity, COALESCE(MAX(NULLIF(entity_name, '')), entity), MAX(category) FROM assets
                     WHERE entity IS NOT NULL AND entity != '' GROUP BY entity""")
        c.execute("COMMIT")
    finally:
        c.close()

    app = Flask(__name__, static_folder=os.path.join(os.path.dirname(__file__), "static"), static_url_path="/static")
    app.config["MAX_CONTENT_LENGTH"] = int(os.environ.get("MAX_UPLOAD_MB", "200")) * 1024 * 1024
    app.config["DATA_DIR"] = data_dir
    app.json.sort_keys = False

    # ------------------------------------------------------------------ helpers
    def db():
        if "db" not in g:
            g.db = sqlite3.connect(db_path, timeout=30, isolation_level=None)
            g.db.row_factory = sqlite3.Row
            g.db.execute("PRAGMA foreign_keys=ON")
        return g.db

    @app.teardown_appcontext
    def _close(_):
        d = g.pop("db", None)
        if d is not None:
            d.close()

    def supplied_token():
        h = request.headers.get("Authorization", "")
        if h.lower().startswith("bearer "):
            return h[7:].strip()
        return request.headers.get("X-GAM-Token") or request.cookies.get("gam_token") or ""

    def basic_ok():
        a = request.authorization
        if not basic_user or not a or a.type != "basic":
            return False
        u = hmac.compare_digest((a.username or "").encode(), basic_user.encode())
        pw = hmac.compare_digest((a.password or "").encode(), basic_pass.encode())
        return u and pw

    def authed():
        return (not token) or basic_ok() or hmac.compare_digest(supplied_token(), token)

    @app.before_request
    def _basic_wall():
        """Login wall (BASIC_USER / BASIC_PASS): everything except /api/health needs HTTP basic auth, or the API token
        (Authorization: Bearer / X-GAM-Token) for scripts. The browser asks once and then sends the credentials by itself.
        Whoever passes the wall may also write; the token is then not needed for the browser."""
        if not basic_user or request.path == "/api/health" or request.method == "OPTIONS":
            return None
        if basic_ok() or (token and hmac.compare_digest(supplied_token(), token)):
            return None
        return Response("login required", 401, {"WWW-Authenticate": 'Basic realm="Game Asset Manager", charset="UTF-8"',
                                                "Cache-Control": "no-store"})

    @app.before_request
    def _auth():
        p = request.path
        if p in ("/api/login", "/api/health", "/api/session"):
            return None
        needs = request.method not in ("GET", "HEAD", "OPTIONS")
        if protect_read and (p.startswith("/api/") or p.startswith("/files/") or p.startswith("/thumb/")):
            needs = True
        if needs and not authed():
            return jsonify(error="unauthorized", hint="send Authorization: Bearer <token>"), 401
        return None

    @app.before_request
    def _begin_write():
        """Writers take SQLite's write lock up front (after the body has been read) so concurrent uploads queue instead of failing."""
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.path not in ("/api/login", "/api/logout"):
            request.get_data(parse_form_data=True)
            db().execute("BEGIN IMMEDIATE")

    @app.after_request
    def _finish_write(resp):
        d = g.get("db")
        if d is not None and d.in_transaction:
            (d.commit if resp.status_code < 500 else d.rollback)()
        return resp

    @app.errorhandler(413)
    def _toobig(_):
        return jsonify(error="upload too large"), 413

    def err(msg, code=400, **extra):
        return jsonify(error=msg, **extra), code

    def jl(s, default):
        try:
            return json.loads(s) if s else default
        except Exception:
            return default

    def asset_dir(aid):
        return os.path.join(data_dir, "assets", aid)

    def safe_name(name):
        name = os.path.basename((name or "").replace("\\", "/"))
        name = re.sub(r"[^A-Za-z0-9._~ +()-]", "_", name).strip(" .")
        return name or "file"

    def safe_rel(path):
        parts = [p for p in (path or "").replace("\\", "/").split("/") if p not in ("", ".")]
        if not parts or any(p == ".." or p.startswith(".") for p in parts):
            return None
        return "/".join(re.sub(r"[^A-Za-z0-9._~ +()-]", "_", p) for p in parts)

    def now():
        return time.time()

    # --------------------------------------------------------------- serialisers
    def asset_row(r, full=False):
        d = {k: r[k] for k in r.keys()}
        for f in JSON_FIELDS:
            d[f] = jl(d.get(f), [] if f != "meta" else {})
        return d

    def file_row(r):
        d = {k: r[k] for k in r.keys()}
        d["meta"] = jl(d.get("meta"), {})
        d["url"] = f"/files/{d['asset_id']}/{d['kind']}/{d['name']}"
        if (d.get("mime") or "").startswith("image/"):
            d["thumb"] = f"/thumb/{d['id']}"
        return d

    def rating_of(aid):
        r = db().execute("SELECT AVG(stars) a, COUNT(*) n FROM ratings WHERE asset_id=?", (aid,)).fetchone()
        return {"avg": round(r["a"], 2) if r["a"] is not None else None, "count": r["n"]}

    def list_item(r, files_by_asset, rat, fbn, cols, mine=None, fbo=None):
        fbo = fbo or {}
        d = asset_row(r)
        d["excerpt"] = (d.get("concept_prompt") or "")[:400]
        for k in ("concept_prompt", "negative_prompt", "model_prompt", "notes"):
            d.pop(k, None)
        files = files_by_asset.get(d["id"], [])
        gf = [f for f in files if f["kind"] == "gif"]
        gpick = next((f for f in gf if f["name"] in ("blue_move.gif", "move.gif", "walk.gif")), gf[0] if gf else None)
        d["gif"] = f"/files/{d['id']}/gif/{gpick['name']}" if gpick else None
        kinds = {}
        for f in files:
            kinds[f["kind"]] = kinds.get(f["kind"], 0) + 1
        d["counts"] = kinds
        first = lambda k: next((f for f in files if f["kind"] == k), None)
        cimg = first("concept_image")
        mimg = first("model_image")
        d["concept_thumb"] = f"/thumb/{cimg['id']}" if cimg else None
        d["model_thumb"] = f"/thumb/{mimg['id']}" if mimg else None
        sheet = first("sprite_sheet")
        d["has"] = {"concept": bool(cimg), "model_image": bool(mimg), "glb": "model_glb" in kinds,
                    "sprites": "sprite_sheet" in kinds, "gif": "gif" in kinds}
        d["rating"] = rat.get(d["id"], {"avg": None, "count": 0})
        d["mine"] = (mine or {}).get(d["id"], 0)
        d["feedback_count"] = fbn.get(d["id"], 0)
        d["feedback_open"] = fbo.get(d["id"], 0)
        d["collections"] = cols.get(d["id"], [])
        return d

    def bulk_context(ids=None):
        con = db()
        files = {}
        for r in con.execute("SELECT id,asset_id,kind,name,mime,sort FROM files ORDER BY sort,id"):
            files.setdefault(r["asset_id"], []).append({k: r[k] for k in r.keys()})
        rat = {r["asset_id"]: {"avg": round(r["a"], 2), "count": r["n"]}
               for r in con.execute("SELECT asset_id, AVG(stars) a, COUNT(*) n FROM ratings GROUP BY asset_id")}
        fbn = {r["asset_id"]: r["n"] for r in con.execute("SELECT asset_id, COUNT(*) n FROM feedback GROUP BY asset_id")}
        fbo = {r["asset_id"]: r["n"] for r in con.execute("SELECT asset_id, COUNT(*) n FROM feedback WHERE COALESCE(status,'open')='open' GROUP BY asset_id")}
        cols = {}
        for r in con.execute("SELECT ca.asset_id, c.slug FROM collection_assets ca JOIN collections c USING(slug) ORDER BY c.slug"):
            cols.setdefault(r["asset_id"], []).append(r["slug"])
        return files, rat, fbn, cols, fbo

    # ------------------------------------------------------------------ session
    @app.get("/api/health")
    def health():
        n = db().execute("SELECT COUNT(*) FROM assets").fetchone()[0]
        return jsonify(ok=True, assets=n, thumbnails=Image is not None, version=VERSION, features=["pipeline"])

    @app.get("/api/session")
    def session():
        return jsonify(auth_required=bool(token), authed=authed(), protect_read=protect_read)

    @app.post("/api/login")
    def login():
        body = request.get_json(silent=True) or {}
        if token and not hmac.compare_digest(str(body.get("token", "")), token):
            return err("wrong token", 401)
        resp = jsonify(ok=True)
        if token:
            resp.set_cookie("gam_token", token, httponly=True, samesite="Strict", max_age=3600 * 24 * 365)
        return resp

    @app.post("/api/logout")
    def logout():
        resp = jsonify(ok=True)
        resp.delete_cookie("gam_token")
        return resp

    # ------------------------------------------------------------------- assets
    @app.get("/api/meta")
    def meta():
        con = db()
        def distinct(col):
            return [r[0] for r in con.execute(f"SELECT DISTINCT {col} FROM assets WHERE {col} IS NOT NULL AND {col}!='' ORDER BY {col}")]
        ents = [{"entity": r["code"], "code": r["code"], "name": r["name"], "category": r["category"], "count": r["n"]}
                for r in con.execute("""SELECT e.*, (SELECT COUNT(*) FROM assets a WHERE a.entity=e.code) n FROM entities e
                                        ORDER BY e.category, e.name""")]
        cats = sorted({c for c in distinct("category")} | {e["category"] for e in ents if e["category"]})
        return jsonify(generators=distinct("generator"), categories=cats, entities=ents,
                       statuses=distinct("status"), sources=distinct("source"),
                       collections=[{"slug": r["slug"], "title": r["title"], "date": r["date"]} for r in con.execute("SELECT slug,title,date FROM collections ORDER BY COALESCE(date,0) DESC, title")],
                       feedback={r["status"]: r["n"] for r in con.execute("SELECT COALESCE(status,'open') status, COUNT(*) n FROM feedback GROUP BY 1")},
                       tags=sorted({t for r in con.execute("SELECT tags FROM assets") for t in jl(r[0], [])}))

    # ----------------------------------------------------------------- entities
    @app.get("/api/entities")
    def list_entities():
        con = db()
        cover = {}
        for r in con.execute("""SELECT a.entity e, f.id fid, f.kind k FROM files f JOIN assets a ON a.id=f.asset_id
                                WHERE f.kind IN ('concept_image','model_image') ORDER BY a.id, f.sort, f.id"""):
            c = cover.get(r["e"])
            if c is None or (c[1] != "concept_image" and r["k"] == "concept_image"):
                cover[r["e"]] = (r["fid"], r["k"])
        items = []
        for r in con.execute("SELECT e.*, (SELECT COUNT(*) FROM assets a WHERE a.entity=e.code) n FROM entities e ORDER BY e.category, e.name"):
            d = {k: r[k] for k in r.keys() if k != "n"}
            d["count"] = r["n"]
            d["cover"] = f"/thumb/{cover[r['code']][0]}" if r["code"] in cover else None
            items.append(d)
        return jsonify(items=items)

    @app.put("/api/entities/<code>")
    def put_entity(code):
        """Create or rename an entity / change its category; all assets of the entity follow."""
        if not ID_RE.match(code):
            return err("code must match " + ID_RE.pattern)
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return err("JSON object body required")
        con = db()
        r = con.execute("SELECT * FROM entities WHERE code=?", (code,)).fetchone()
        name = str(body.get("name") or (r["name"] if r else code)).strip()
        cat = body.get("category", r["category"] if r else None)
        other = con.execute("SELECT code FROM entities WHERE lower(name)=lower(?) AND code!=?", (name, code)).fetchone()
        if other:
            return err("another entity already has this name", 409, existing=other["code"], hint="merge with POST /api/entities/<code>/merge")
        con.execute("INSERT INTO entities(code,name,category) VALUES(?,?,?) ON CONFLICT(code) DO UPDATE SET name=excluded.name, category=excluded.category",
                    (code, name, cat))
        con.execute("UPDATE assets SET entity_name=?, category=?, updated_at=? WHERE entity=?", (name, cat, now(), code))
        con.commit()
        return jsonify(code=code, name=name, category=cat)

    @app.post("/api/entities/<code>/merge")
    def merge_entity(code):
        """Move all assets of `code` to the entity `into` (same game object under two names) and drop `code`.
        meta.original_entity keeps the old code on every moved asset; `variant` (optional) fills an empty variant."""
        body = request.get_json(silent=True) or {}
        con = db()
        src = con.execute("SELECT * FROM entities WHERE code=?", (code,)).fetchone()
        dst = entity_by(str(body.get("into") or ""))
        if not src or not dst:
            return err("unknown entity", 404)
        if src["code"] == dst["code"]:
            return err("same entity")
        n = 0
        for a in con.execute("SELECT id, meta, variant, entity_name FROM assets WHERE entity=?", (code,)).fetchall():
            m = jl(a["meta"], {})
            m.setdefault("original_entity", {"code": src["code"], "name": a["entity_name"] or src["name"]})
            var = a["variant"] or (str(body["variant"]) if body.get("variant") else None)
            con.execute("UPDATE assets SET entity=?, entity_name=?, category=?, meta=?, variant=?, updated_at=? WHERE id=?",
                        (dst["code"], dst["name"], dst["category"], json.dumps(m, ensure_ascii=False), var, now(), a["id"]))
            n += 1
        con.execute("DELETE FROM entities WHERE code=?", (code,))
        con.commit()
        return jsonify(ok=True, moved=n, into=dst["code"])

    @app.delete("/api/entities/<code>")
    def delete_entity(code):
        con = db()
        if con.execute("SELECT 1 FROM assets WHERE entity=?", (code,)).fetchone():
            return err("entity still has assets (merge it instead)", 409)
        con.execute("DELETE FROM entities WHERE code=?", (code,))
        con.commit()
        return jsonify(ok=True)

    @app.get("/api/assets")
    def list_assets():
        con = db()
        where, args = [], []
        q = (request.args.get("q") or "").strip()
        if q:
            where.append("(id LIKE ? OR name LIKE ? OR description LIKE ? OR entity_name LIKE ? OR concept_prompt LIKE ? OR notes LIKE ? OR tags LIKE ? OR style LIKE ? OR generator LIKE ?)")
            args += [f"%{q}%"] * 9
        for key in ("entity", "category", "generator", "status", "source", "style"):
            v = request.args.getlist(key)
            if v:
                where.append(f"{key} IN ({','.join('?' * len(v))})")
                args += v
        tag = request.args.get("tag")
        if tag:
            where.append("tags LIKE ?")
            args.append(f'%"{tag}"%')
        game = request.args.get("game")
        if game:
            where.append("games LIKE ?")
            args.append(f'%"{game}"%')
        col = request.args.get("collection")
        if col:
            where.append("id IN (SELECT asset_id FROM collection_assets WHERE slug=?)")
            args.append(col)
        has = request.args.get("has")
        kindmap = {"concept": "concept_image", "model_image": "model_image", "3d": "model_glb", "glb": "model_glb",
                   "sprites": "sprite_sheet", "gif": "gif"}
        if has in kindmap:
            where.append("id IN (SELECT asset_id FROM files WHERE kind=?)")
            args.append(kindmap[has])
        minr = request.args.get("min_rating")
        if minr:
            where.append("id IN (SELECT asset_id FROM ratings GROUP BY asset_id HAVING AVG(stars)>=?)")
            args.append(float(minr))
        if request.args.get("unrated") == "1":
            where.append("id NOT IN (SELECT asset_id FROM ratings)")
        wf = request.args.get("with_feedback")
        if wf == "1":
            where.append("id IN (SELECT asset_id FROM feedback)")
        elif wf == "open":
            where.append("id IN (SELECT asset_id FROM feedback WHERE COALESCE(status,'open')='open')")
        sql = "SELECT * FROM assets" + (" WHERE " + " AND ".join(where) if where else "")
        rows = con.execute(sql, args).fetchall()
        files, rat, fbn, cols, fbo = bulk_context()
        voter = request.args.get("voter")
        mine = {x["asset_id"]: x["stars"] for x in con.execute("SELECT asset_id, stars FROM ratings WHERE voter=?", (voter,))} if voter else {}
        items = [list_item(r, files, rat, fbn, cols, mine, fbo) for r in rows]
        sort = request.args.get("sort", "id")
        if sort == "rating":
            items.sort(key=lambda d: (-(d["rating"]["avg"] or 0), d["id"]))
        elif sort == "newest":
            items.sort(key=lambda d: -(d["created_at"] or 0))
        else:
            items.sort(key=lambda d: natural(d["id"]))
        return jsonify(total=len(items), items=items)

    def natural(s):
        return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]

    def full_asset(aid):
        con = db()
        r = con.execute("SELECT * FROM assets WHERE id=?", (aid,)).fetchone()
        if not r:
            return None
        d = asset_row(r)
        d["files"] = [file_row(f) for f in con.execute("SELECT * FROM files WHERE asset_id=? ORDER BY kind, sort, name", (aid,))]
        d["rating"] = rating_of(aid)
        d["ratings"] = [{"voter": x["voter"], "stars": x["stars"], "ts": x["ts"]} for x in con.execute("SELECT * FROM ratings WHERE asset_id=?", (aid,))]
        d["feedback"] = [{k: x[k] for k in x.keys()} for x in con.execute("SELECT * FROM feedback WHERE asset_id=? ORDER BY ts DESC, id DESC", (aid,))]
        d["collections"] = [{"slug": c["slug"], "title": c["title"], "game": c["game"], "generator": c["generator"]}
                            for c in con.execute("SELECT c.* FROM collection_assets ca JOIN collections c USING(slug) WHERE ca.asset_id=? ORDER BY c.title", (aid,))]
        d["pictures"] = [{"id": p["id"], "slug": p["slug"], "caption": p["caption"], "kind": p["kind"], "mime": p["mime"],
                          "url": f"/files/_c/{p['slug']}/{p['path']}", "thumb": f"/thumb/c/{p['id']}", "collection_title": p["title"]}
                         for p in con.execute("""SELECT p.*, c.title FROM picture_assets pa JOIN pictures p ON p.id=pa.picture_id
                                                 JOIN collections c ON c.slug=p.slug WHERE pa.asset_id=? ORDER BY c.title, p.position, p.id""", (aid,))]
        return d

    @app.get("/api/assets/<aid>")
    def get_asset(aid):
        d = full_asset(aid)
        if d is None:
            return err("not found", 404)
        return jsonify(d)

    # --------------------------------------------------------------- entities
    def derive_code(name):
        """A short unique entity code from a name: 'Archery range' -> 'AR', 'Tank' -> 'TANK' (never an existing code)."""
        words = re.findall(r"[A-Za-z0-9]+", name or "")
        base = ("".join(w[0] for w in words) if len(words) > 1 else (words[0][:4] if words else "ENT")).upper()
        if len(base) < 2 and words:
            base = words[0][:3].upper()
        code, n = base, 2
        while db().execute("SELECT 1 FROM entities WHERE lower(code)=lower(?)", (code,)).fetchone():
            code, n = f"{base}{n}", n + 1
        return code

    def entity_by(code=None, name=None):
        con = db()
        if code:
            r = (con.execute("SELECT * FROM entities WHERE code=?", (code,)).fetchone()
                 or con.execute("SELECT * FROM entities WHERE lower(code)=lower(?)", (code,)).fetchone())
            if r:
                return r
        if name:
            return con.execute("SELECT * FROM entities WHERE lower(name)=lower(?)", (name,)).fetchone()
        return None

    def resolve_entity(body, current_category=None):
        """Turn the entity part of a request into (entity, entity_name, category), creating the entity when it is new.
        `entity` is a code (or an existing name), `entity_name` a display name. Returns None if the body says nothing about it."""
        if "entity" not in body and "entity_name" not in body:
            return None
        code = str(body.get("entity") or "").strip()
        name = str(body.get("entity_name") or "").strip()
        if "entity" in body and not code and not name:
            return (None, None, body["category"] if "category" in body else current_category)  # explicitly cleared
        row = entity_by(code or None, name or code or None)
        if row is None:
            if not code:
                code = derive_code(name)
            if not ID_RE.match(code):
                raise ValueError("entity code must match " + ID_RE.pattern)
            db().execute("INSERT INTO entities(code,name,category) VALUES(?,?,?)",
                         (code, name or code, body.get("category") or current_category or "Other"))
            row = entity_by(code)
        return (row["code"], row["name"], row["category"])

    def apply_fields(aid, body, creating):
        sets, vals = [], []
        cur = db().execute("SELECT entity, category FROM assets WHERE id=?", (aid,)).fetchone()
        ent = resolve_entity(body, cur["category"] if cur else None)
        has_entity = ent[0] if ent else (cur["entity"] if cur else None)
        for f in ASSET_FIELDS:
            if f in ENTITY_ASSET_FIELDS and (ent or (has_entity and f in ("category", "entity_name"))):
                continue  # the entity decides these once an asset has one
            if f in body:
                v = body[f]
                sets.append(f"{f}=?")
                vals.append(None if v is None else str(v))
        if ent:
            for f, v in zip(ENTITY_ASSET_FIELDS, ent):
                sets.append(f"{f}=?")
                vals.append(v)
        for f in JSON_FIELDS:
            if f in body:
                v = body[f]
                if f != "meta" and not isinstance(v, list):
                    raise ValueError(f"{f} must be a list")
                if f == "meta" and not isinstance(v, dict):
                    raise ValueError("meta must be an object")
                sets.append(f"{f}=?")
                vals.append(json.dumps(v, ensure_ascii=False))
        sets.append("updated_at=?")
        vals.append(now())
        if sets:
            db().execute(f"UPDATE assets SET {', '.join(sets)} WHERE id=?", vals + [aid])

    def next_id(code):
        """<CODE>-<NNN> with NNN one above the highest numeric suffix already used for that code (legacy ids like TNK-017 count)."""
        pref = re.sub(r"[^A-Za-z0-9._~-]", "", str(code).upper())
        rx = re.compile("^" + re.escape(pref) + r"-(\d+)$")
        top = 0
        for (i,) in db().execute("SELECT id FROM assets WHERE id LIKE ?", (pref + "-%",)):
            m = rx.match(i)
            if m:
                top = max(top, int(m.group(1)))
        n = top + 1
        while db().execute("SELECT 1 FROM assets WHERE id=?", (f"{pref}-{n:03d}",)).fetchone():
            n += 1
        return f"{pref}-{n:03d}"

    @app.post("/api/assets")
    def create_asset():
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return err("JSON object body required")
        aid = str(body.get("id") or "").strip()
        con = db()
        generated = False
        if not aid:  # no id: the system makes <ENTITY>-<NNN>
            try:
                ent = resolve_entity(body)
            except ValueError as e:
                return err(str(e))
            if not ent or not ent[0]:
                return err("id or entity required (the id is generated from the entity code)")
            aid, generated = next_id(ent[0]), True
        if not ID_RE.match(aid):
            return err("id must match " + ID_RE.pattern)
        mode = request.args.get("on_conflict", "error")
        renamed_from = None
        exists = con.execute("SELECT 1 FROM assets WHERE id=?", (aid,)).fetchone()
        if exists:
            if mode == "skip":
                return jsonify(id=aid, created=False, skipped=True)
            if mode == "update":
                try:
                    apply_fields(aid, body, False)
                except ValueError as e:
                    return err(str(e))
                con.commit()
                return jsonify(id=aid, created=False, updated=True)
            if mode == "rename":
                n = 2
                while con.execute("SELECT 1 FROM assets WHERE id=?", (f"{aid}-v{n}",)).fetchone():
                    n += 1
                renamed_from, aid = aid, f"{aid}-v{n}"
                body = dict(body)
                body.setdefault("original_code", renamed_from)
            else:
                return err("id exists", 409, id=aid, hint="use ?on_conflict=update|skip|rename")
        con.execute("INSERT INTO assets(id, created_at, updated_at) VALUES(?,?,?)", (aid, now(), now()))
        try:
            apply_fields(aid, body, True)
        except ValueError as e:
            con.rollback()
            return err(str(e))
        con.commit()
        resp = jsonify(id=aid, created=True, renamed_from=renamed_from, generated=generated)
        resp.status_code = 201
        return resp

    @app.route("/api/assets/<aid>", methods=["PUT", "PATCH"])
    def update_asset(aid):
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return err("JSON object body required")
        con = db()
        if not con.execute("SELECT 1 FROM assets WHERE id=?", (aid,)).fetchone():
            if request.method == "PUT" and ID_RE.match(aid):  # PUT = upsert
                con.execute("INSERT INTO assets(id, created_at, updated_at) VALUES(?,?,?)", (aid, now(), now()))
            else:
                return err("not found", 404)
        try:
            apply_fields(aid, body, False)
        except ValueError as e:
            con.rollback()
            return err(str(e))
        con.commit()
        return jsonify(full_asset(aid))

    @app.delete("/api/assets/<aid>")
    def delete_asset(aid):
        con = db()
        if not con.execute("SELECT 1 FROM assets WHERE id=?", (aid,)).fetchone():
            return err("not found", 404)
        con.execute("DELETE FROM assets WHERE id=?", (aid,))
        con.commit()
        shutil.rmtree(asset_dir(aid), ignore_errors=True)
        return jsonify(ok=True)

    # -------------------------------------------------------------------- files
    def probe(path, mime):
        if Image is None or not (mime or "").startswith("image/"):
            return None, None
        try:
            with Image.open(path) as im:
                return im.size
        except Exception:
            return None, None

    def read_upload():
        """Return (bytes, filename, content_type, form) from multipart or raw body."""
        if request.files:
            f = request.files.get("file") or next(iter(request.files.values()))
            return f.read(), f.filename, f.mimetype, request.form
        return request.get_data(), None, request.mimetype, request.args

    def parse_meta(form):
        raw = form.get("meta")
        if raw:
            try:
                m = json.loads(raw)
                if isinstance(m, dict):
                    return m
            except Exception:
                pass
        return {}

    def store_file(aid, kind, name, data, mime, label=None, sort=0, meta=None, replace=True):
        name = safe_name(name)
        d = os.path.join(asset_dir(aid), kind)
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, name)
        with open(path, "wb") as fh:
            fh.write(data)
        mime = mime if mime and mime != "application/octet-stream" else (mimetypes.guess_type(name)[0] or "application/octet-stream")
        if name.lower().endswith(".glb"):
            mime = "model/gltf-binary"
        w, h = probe(path, mime)
        con = db()
        old = con.execute("SELECT id FROM files WHERE asset_id=? AND kind=? AND name=?", (aid, kind, name)).fetchone()
        if old:
            con.execute("UPDATE files SET mime=?,size=?,width=?,height=?,label=COALESCE(?,label),sort=?,meta=?,created_at=? WHERE id=?",
                        (mime, len(data), w, h, label, sort, json.dumps(meta or {}), now(), old["id"]))
            fid = old["id"]
            for t in os.listdir(os.path.join(data_dir, "thumbs")) if os.path.isdir(os.path.join(data_dir, "thumbs")) else []:
                if t.startswith(f"f{fid}_"):
                    os.remove(os.path.join(data_dir, "thumbs", t))
        else:
            cur = con.execute("INSERT INTO files(asset_id,kind,name,label,mime,size,width,height,sort,meta,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                              (aid, kind, name, label, mime, len(data), w, h, sort, json.dumps(meta or {}), now()))
            fid = cur.lastrowid
        con.execute("UPDATE assets SET updated_at=? WHERE id=?", (now(), aid))
        con.commit()
        return file_row(con.execute("SELECT * FROM files WHERE id=?", (fid,)).fetchone())

    @app.post("/api/assets/<aid>/files")
    def upload_multipart(aid):
        if not db().execute("SELECT 1 FROM assets WHERE id=?", (aid,)).fetchone():
            return err("asset not found", 404)
        data, fname, mime, form = read_upload()
        kind = form.get("kind", "other")
        if kind not in KINDS:
            return err("kind must be one of " + ", ".join(KINDS))
        name = form.get("name") or fname
        if not name or not data:
            return err("file and name required")
        rec = store_file(aid, kind, name, data, mime, form.get("label"), int(form.get("sort", 0) or 0), parse_meta(form))
        return jsonify(rec), 201

    @app.put("/api/assets/<aid>/files/<kind>/<path:name>")
    def upload_raw(aid, kind, name):
        if kind not in KINDS:
            return err("kind must be one of " + ", ".join(KINDS))
        if not db().execute("SELECT 1 FROM assets WHERE id=?", (aid,)).fetchone():
            return err("asset not found", 404)
        data = request.get_data()
        if not data:
            return err("empty body")
        rec = store_file(aid, kind, name, data, request.mimetype, request.args.get("label"), int(request.args.get("sort", 0) or 0),
                         parse_meta(request.args))
        return jsonify(rec), 201

    @app.delete("/api/files/<int:fid>")
    def delete_file(fid):
        con = db()
        r = con.execute("SELECT * FROM files WHERE id=?", (fid,)).fetchone()
        if not r:
            return err("not found", 404)
        con.execute("DELETE FROM files WHERE id=?", (fid,))
        con.commit()
        try:
            os.remove(os.path.join(asset_dir(r["asset_id"]), r["kind"], r["name"]))
        except OSError:
            pass
        return jsonify(ok=True)

    @app.get("/files/<aid>/<kind>/<path:name>")
    def serve_file(aid, kind, name):
        if aid == "_c":
            abort(404)
        base = os.path.join(asset_dir(aid), kind)
        resp = send_from_directory(base, name, conditional=True, max_age=3600)
        return resp

    @app.get("/files/_c/<slug>/<path:path>")
    def serve_cfile(slug, path):
        resp = send_from_directory(os.path.join(data_dir, "collections", slug), path, conditional=True, max_age=300)
        return resp

    def thumb_response(src, key, w):
        w = max(48, min(int(w), 1600))
        out = os.path.join(data_dir, "thumbs", f"{key}_{w}.webp")
        if not os.path.exists(out):
            if Image is None:
                return send_file(src, conditional=True, max_age=3600)
            try:
                with Image.open(src) as im:
                    im.seek(0)
                    im = im.convert("RGBA")
                    im.thumbnail((w, w), Image.LANCZOS)
                    im.save(out, "WEBP", quality=82, method=4)
            except Exception:
                return send_file(src, conditional=True, max_age=3600)
        return send_file(out, mimetype="image/webp", conditional=True, max_age=86400)

    @app.get("/thumb/<int:fid>")
    def thumb(fid):
        r = db().execute("SELECT * FROM files WHERE id=?", (fid,)).fetchone()
        if not r:
            abort(404)
        return thumb_response(os.path.join(asset_dir(r["asset_id"]), r["kind"], r["name"]), f"f{fid}_{int(r['created_at'])}", request.args.get("w", 320))

    @app.get("/thumb/c/<int:pid>")
    def cthumb(pid):
        r = db().execute("SELECT * FROM pictures WHERE id=?", (pid,)).fetchone()
        if not r:
            abort(404)
        return thumb_response(os.path.join(data_dir, "collections", r["slug"], r["path"]), f"c{pid}_{int(r['created_at'])}", request.args.get("w", 320))

    # ----------------------------------------------------------- rating/feedback
    def need_asset(aid):
        return db().execute("SELECT 1 FROM assets WHERE id=?", (aid,)).fetchone()

    @app.post("/api/assets/<aid>/rating")
    def set_rating(aid):
        if not need_asset(aid):
            return err("not found", 404)
        body = request.get_json(silent=True) or {}
        voter = str(body.get("voter") or "me")[:40]
        try:
            stars = int(body.get("stars"))
        except (TypeError, ValueError):
            return err("stars 0-5 required")
        con = db()
        if stars == 0:
            con.execute("DELETE FROM ratings WHERE asset_id=? AND voter=?", (aid, voter))
        elif 1 <= stars <= 5:
            con.execute("INSERT INTO ratings(asset_id,voter,stars,ts) VALUES(?,?,?,?) ON CONFLICT(asset_id,voter) DO UPDATE SET stars=excluded.stars, ts=excluded.ts",
                        (aid, voter, stars, now()))
        else:
            return err("stars 0-5 required")
        con.commit()
        return jsonify(rating=rating_of(aid), voter=voter, stars=stars)

    @app.post("/api/assets/<aid>/feedback")
    def add_feedback(aid):
        if not need_asset(aid):
            return err("not found", 404)
        body = request.get_json(silent=True) or {}
        text = str(body.get("text") or "").strip()
        if not text:
            return err("text required")
        con = db()
        cur = con.execute("INSERT INTO feedback(asset_id,author,text,ts) VALUES(?,?,?,?)", (aid, str(body.get("author") or "me")[:40], text[:5000], now()))
        con.commit()
        return jsonify({k: v for k, v in dict(con.execute("SELECT * FROM feedback WHERE id=?", (cur.lastrowid,)).fetchone()).items()}), 201

    @app.get("/api/feedback")
    def list_feedback():
        """All feedback, newest first, with the asset it belongs to. ?status=open|done|wontfix  ?asset=ID  ?q=text"""
        con = db()
        where, args = [], []
        st = request.args.get("status")
        if st in FB_STATUSES:
            where.append("COALESCE(f.status,'open')=?")
            args.append(st)
        if request.args.get("asset"):
            where.append("f.asset_id=?")
            args.append(request.args["asset"])
        q = (request.args.get("q") or "").strip()
        if q:
            where.append("(f.text LIKE ? OR f.asset_id LIKE ? OR a.entity_name LIKE ?)")
            args += [f"%{q}%"] * 3
        thumbs = {}
        for r in con.execute("SELECT asset_id, kind, MIN(id) id FROM files WHERE kind IN ('concept_image','model_image') GROUP BY asset_id, kind"):
            thumbs.setdefault(r["asset_id"], {})[r["kind"]] = r["id"]
        items = []
        for r in con.execute(f"""SELECT f.*, COALESCE(f.status,'open') st, a.entity_name, a.name, a.description, a.generator
                                 FROM feedback f JOIN assets a ON a.id=f.asset_id {'WHERE ' + ' AND '.join(where) if where else ''}
                                 ORDER BY f.ts DESC, f.id DESC""", args):
            d = {k: r[k] for k in r.keys() if k != "st"}
            d["status"] = r["st"]
            t = thumbs.get(r["asset_id"], {})
            fid = t.get("concept_image") or t.get("model_image")
            d["thumb"] = f"/thumb/{fid}" if fid else None
            items.append(d)
        counts = {r["status"]: r["n"] for r in con.execute("SELECT COALESCE(status,'open') status, COUNT(*) n FROM feedback GROUP BY 1")}
        return jsonify(total=len(items), counts={k: counts.get(k, 0) for k in FB_STATUSES}, items=items)

    @app.patch("/api/feedback/<int:fid>")
    def patch_feedback(fid):
        """Set the status (open = not worked in yet, done = worked into the asset, wontfix) and an optional note."""
        body = request.get_json(silent=True) or {}
        con = db()
        r = con.execute("SELECT * FROM feedback WHERE id=?", (fid,)).fetchone()
        if not r:
            return err("not found", 404)
        sets, vals = [], []
        if "status" in body:
            if body["status"] not in FB_STATUSES:
                return err("status must be one of " + ", ".join(FB_STATUSES))
            sets += ["status=?", "resolved_at=?"]
            vals += [body["status"], None if body["status"] == "open" else now()]
        if "note" in body:
            sets.append("note=?")
            vals.append(None if body["note"] in (None, "") else str(body["note"])[:2000])
        if "text" in body and str(body["text"]).strip():
            sets.append("text=?")
            vals.append(str(body["text"]).strip()[:5000])
        if sets:
            con.execute(f"UPDATE feedback SET {', '.join(sets)} WHERE id=?", vals + [fid])
        con.commit()
        x = con.execute("SELECT * FROM feedback WHERE id=?", (fid,)).fetchone()
        return jsonify({k: x[k] for k in x.keys()})

    @app.delete("/api/feedback/<int:fid>")
    def del_feedback(fid):
        con = db()
        con.execute("DELETE FROM feedback WHERE id=?", (fid,))
        con.commit()
        return jsonify(ok=True)

    # -------------------------------------------------------------- collections
    def coll_row(r):
        d = {k: r[k] for k in r.keys()}
        d["meta"] = jl(d.get("meta"), {})
        if d.get("site_index"):
            d["site_url"] = f"/files/_c/{d['slug']}/{d['site_index']}"
        return d

    def parse_date(v):
        """unix seconds, or an ISO date/datetime (naive = server local time, 'Z' = UTC); empty clears."""
        if v in (None, ""):
            return None
        if isinstance(v, (int, float)):
            return float(v)
        t = str(v).strip()
        try:
            return float(t)
        except ValueError:
            pass
        return datetime.fromisoformat(t.replace("Z", "+00:00").replace(" ", "T", 1)).timestamp()

    def slugify(title):
        base = re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-")[:60] or "collection"
        slug, n = base, 2
        while db().execute("SELECT 1 FROM collections WHERE slug=?", (slug,)).fetchone():
            slug, n = f"{base}-{n}", n + 1
        return slug

    @app.post("/api/collections")
    def create_collection():
        """Create a collection without choosing a slug: {title, description, generator, game, source, date, assets}; the slug is made from the title."""
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not str(body.get("title") or "").strip():
            return err("title required")
        slug = slugify(body["title"])
        body = {**body, "title": str(body["title"]).strip()}
        body.setdefault("date", now())
        con = db()
        con.execute("INSERT INTO collections(slug,created_at,updated_at) VALUES(?,?,?)", (slug, now(), now()))
        bad = apply_collection(slug, body)
        if bad:
            con.rollback()
            return bad
        con.commit()
        out = get_collection(slug).get_json()
        out["slug"] = slug
        r = jsonify(out)
        r.status_code = 201
        return r

    @app.get("/api/collections")
    def list_collections():
        con = db()
        out = []
        for r in con.execute("SELECT * FROM collections ORDER BY COALESCE(date,0) DESC, title"):
            d = coll_row(r)
            d["asset_count"] = con.execute("SELECT COUNT(*) FROM collection_assets WHERE slug=?", (r["slug"],)).fetchone()[0]
            d["picture_count"] = con.execute("SELECT COUNT(*) FROM pictures WHERE slug=? AND kind!='download'", (r["slug"],)).fetchone()[0]
            first = con.execute("SELECT id FROM pictures WHERE slug=? AND kind='picture' ORDER BY position,id LIMIT 1", (r["slug"],)).fetchone()
            d["cover"] = f"/thumb/c/{first['id']}" if first else None
            if not d["cover"]:
                a = con.execute("""SELECT f.id FROM collection_assets ca JOIN files f ON f.asset_id=ca.asset_id AND f.kind='concept_image'
                                   WHERE ca.slug=? ORDER BY ca.position LIMIT 1""", (r["slug"],)).fetchone()
                d["cover"] = f"/thumb/{a['id']}" if a else None
            out.append(d)
        return jsonify(items=out)

    @app.get("/api/collections/<slug>")
    def get_collection(slug):
        con = db()
        r = con.execute("SELECT * FROM collections WHERE slug=?", (slug,)).fetchone()
        if not r:
            return err("not found", 404)
        d = coll_row(r)
        files, rat, fbn, cols, fbo = bulk_context()
        ids = [x["asset_id"] for x in con.execute("SELECT asset_id FROM collection_assets WHERE slug=? ORDER BY position, asset_id", (slug,))]
        rows = {x["id"]: x for x in con.execute("SELECT * FROM assets WHERE id IN (%s)" % ",".join("?" * len(ids)), ids)} if ids else {}
        d["assets"] = [list_item(rows[i], files, rat, fbn, cols, None, fbo) for i in ids if i in rows]
        pics = []
        for p in con.execute("SELECT * FROM pictures WHERE slug=? ORDER BY position, id", (slug,)):
            pd = {k: p[k] for k in p.keys()}
            pd["url"] = f"/files/_c/{slug}/{p['path']}"
            pd["thumb"] = f"/thumb/c/{p['id']}" if (p["mime"] or "").startswith("image/") else None
            pd["assets"] = [x["asset_id"] for x in con.execute("SELECT asset_id FROM picture_assets WHERE picture_id=?", (p["id"],))]
            pics.append(pd)
        d["pictures"] = pics
        return jsonify(d)

    def apply_collection(slug, body):
        """Write the fields of a collection (the row must exist). Returns an error response or None."""
        con = db()
        sets, vals = [], []
        for f in ("title", "description", "generator", "game", "source", "site_index"):
            if f in body:
                sets.append(f"{f}=?")
                vals.append(body[f])
        if "date" in body:
            try:
                vals.append(parse_date(body["date"]))
                sets.append("date=?")
            except ValueError:
                return err("date must be a unix time or an ISO date like 2026-12-11 or 2026-12-11T06:30")
        if "meta" in body:
            sets.append("meta=?")
            vals.append(json.dumps(body["meta"]))
        sets.append("updated_at=?")
        vals.append(now())
        con.execute(f"UPDATE collections SET {', '.join(sets)} WHERE slug=?", vals + [slug])
        if "assets" in body:  # replace asset membership
            con.execute("DELETE FROM collection_assets WHERE slug=?", (slug,))
            add_assets(slug, body["assets"])
        return None

    @app.route("/api/collections/<slug>", methods=["PUT", "PATCH"])
    def put_collection(slug):
        if not ID_RE.match(slug):
            return err("slug must match " + ID_RE.pattern)
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return err("JSON object body required")
        con = db()
        if not con.execute("SELECT 1 FROM collections WHERE slug=?", (slug,)).fetchone():
            con.execute("INSERT INTO collections(slug,created_at,updated_at,date) VALUES(?,?,?,?)", (slug, now(), now(), now()))
        bad = apply_collection(slug, body)
        if bad:
            con.rollback()
            return bad
        con.commit()
        return get_collection(slug)

    def add_assets(slug, ids):
        con = db()
        pos = con.execute("SELECT COALESCE(MAX(position),-1)+1 FROM collection_assets WHERE slug=?", (slug,)).fetchone()[0]
        missing = []
        for i in ids:
            if not con.execute("SELECT 1 FROM assets WHERE id=?", (i,)).fetchone():
                missing.append(i)
                continue
            con.execute("INSERT OR IGNORE INTO collection_assets(slug,asset_id,position) VALUES(?,?,?)", (slug, i, pos))
            pos += 1
        return missing

    @app.post("/api/collections/<slug>/assets")
    def coll_add_assets(slug):
        if not db().execute("SELECT 1 FROM collections WHERE slug=?", (slug,)).fetchone():
            return err("collection not found", 404)
        ids = (request.get_json(silent=True) or {}).get("ids") or []
        missing = add_assets(slug, ids)
        db().commit()
        return jsonify(ok=True, missing=missing)

    @app.delete("/api/collections/<slug>/assets/<aid>")
    def coll_remove_asset(slug, aid):
        db().execute("DELETE FROM collection_assets WHERE slug=? AND asset_id=?", (slug, aid))
        db().commit()
        return jsonify(ok=True)

    @app.delete("/api/collections/<slug>")
    def delete_collection(slug):
        db().execute("DELETE FROM collections WHERE slug=?", (slug,))
        db().commit()
        shutil.rmtree(os.path.join(data_dir, "collections", slug), ignore_errors=True)
        return jsonify(ok=True)

    @app.put("/api/collections/<slug>/files/<path:path>")
    def coll_put_file(slug, path):
        """Upload a collection file. ?picture=1 registers it as a picture (caption=, assets=A,B,C, position=)
        ?kind=download registers a non-picture download (e.g. the PDF). Without these it is just a file of the
        collection's static site (demo pages): reference it relatively from index.html."""
        if not db().execute("SELECT 1 FROM collections WHERE slug=?", (slug,)).fetchone():
            return err("collection not found", 404)
        rel = safe_rel(path)
        if not rel:
            return err("bad path")
        dest = os.path.join(data_dir, "collections", slug, rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        data = request.get_data()
        if not data:
            return err("empty body")
        with open(dest, "wb") as fh:
            fh.write(data)
        mime = request.mimetype if request.mimetype != "application/octet-stream" else (mimetypes.guess_type(rel)[0] or "application/octet-stream")
        out = {"path": rel, "url": f"/files/_c/{slug}/{rel}", "size": len(data)}
        kind = request.args.get("kind") or ("picture" if request.args.get("picture") == "1" else None)
        if kind:
            w, h = probe(dest, mime)
            con = db()
            old = con.execute("SELECT id FROM pictures WHERE slug=? AND path=?", (slug, rel)).fetchone()
            pos = int(request.args.get("position", 0) or 0)
            if old:
                con.execute("UPDATE pictures SET caption=?,kind=?,mime=?,size=?,width=?,height=?,position=?,created_at=? WHERE id=?",
                            (request.args.get("caption"), kind, mime, len(data), w, h, pos, now(), old["id"]))
                pid = old["id"]
            else:
                pid = con.execute("INSERT INTO pictures(slug,path,caption,kind,mime,size,width,height,position,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                                  (slug, rel, request.args.get("caption"), kind, mime, len(data), w, h, pos, now())).lastrowid
            con.execute("DELETE FROM picture_assets WHERE picture_id=?", (pid,))
            for a in [x for x in (request.args.get("assets") or "").split(",") if x]:
                if con.execute("SELECT 1 FROM assets WHERE id=?", (a,)).fetchone():
                    con.execute("INSERT OR IGNORE INTO picture_assets(picture_id,asset_id) VALUES(?,?)", (pid, a))
            con.commit()
            out["picture_id"] = pid
        return jsonify(out), 201

    @app.delete("/api/pictures/<int:pid>")
    def del_picture(pid):
        con = db()
        r = con.execute("SELECT * FROM pictures WHERE id=?", (pid,)).fetchone()
        if r:
            con.execute("DELETE FROM pictures WHERE id=?", (pid,))
            con.commit()
            try:
                os.remove(os.path.join(data_dir, "collections", r["slug"], r["path"]))
            except OSError:
                pass
        return jsonify(ok=True)

    # ------------------------------------------------------------------- export
    # ----------------------------------------------------------------- pipeline
    # One JSON document describing how assets are made (stages, tools, order, loops). It lives in a file, not in SQLite,
    # so it can be edited by hand or replaced over the API. Read on every request: several gunicorn workers share it.
    pipeline_path = os.environ.get("PIPELINE_FILE") or os.path.join(data_dir, "pipeline.json")
    STAGE_STATUS = ("live", "planned", "optional", "manual", "deprecated")
    STAGE_KINDS = ("generate", "process", "review", "gate", "output", "manual")

    def read_pipeline():
        try:
            with open(pipeline_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return None
        except ValueError:
            return None

    def check_pipeline(doc):
        """Return an error message, or None when the document is usable."""
        if not isinstance(doc, dict):
            return "the body must be a JSON object"
        for k in ("title", "description", "updated"):
            if k in doc and not isinstance(doc[k], str):
                return f"{k} must be a string"
        stages = doc.get("stages")
        if not isinstance(stages, list) or not stages:
            return "stages must be a non-empty list"
        if len(stages) > 200:
            return "too many stages (max 200)"
        ids = set()
        for i, st in enumerate(stages):
            if not isinstance(st, dict):
                return f"stages[{i}] must be an object"
            sid = st.get("id")
            if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._~-]{0,63}", sid):
                return f"stages[{i}].id must match [A-Za-z0-9][A-Za-z0-9._~-]* (max 64 characters)"
            if sid in ids:
                return f"duplicate stage id {sid}"
            ids.add(sid)
            if not isinstance(st.get("title"), str) or not st["title"].strip():
                return f"stage {sid}: title is required"
            for k in ("summary", "tool", "runs_on", "docs", "phase"):
                if k in st and not isinstance(st[k], str):
                    return f"stage {sid}: {k} must be a string"
            if "status" in st and st["status"] not in STAGE_STATUS:
                return f"stage {sid}: status must be one of {', '.join(STAGE_STATUS)}"
            if "kind" in st and st["kind"] not in STAGE_KINDS:
                return f"stage {sid}: kind must be one of {', '.join(STAGE_KINDS)}"
            for k in ("inputs", "outputs", "produces", "tags"):
                if k in st and not (isinstance(st[k], list) and all(isinstance(x, str) for x in st[k])):
                    return f"stage {sid}: {k} must be a list of strings"
            for ln in st.get("links", []) if isinstance(st.get("links", []), list) else [None]:
                if not isinstance(ln, dict) or not isinstance(ln.get("url"), str) or not re.match(r"(https?://|/|#)", ln["url"]):
                    return f"stage {sid}: links must be a list of {{label, url}} with an http(s), relative or # url"
        edges = doc.get("edges")
        if edges is not None:
            if not isinstance(edges, list) or len(edges) > 1000:
                return "edges must be a list (max 1000)"
            for i, e in enumerate(edges):
                if not isinstance(e, dict) or e.get("from") not in ids or e.get("to") not in ids:
                    return f"edges[{i}]: from and to must be existing stage ids"
                if "label" in e and not isinstance(e["label"], str):
                    return f"edges[{i}].label must be a string"
        sections = doc.get("sections", [])
        if not isinstance(sections, list) or not all(isinstance(x, dict) and isinstance(x.get("title", ""), str) and isinstance(x.get("body", ""), str) for x in sections):
            return "sections must be a list of {title, body}"
        return None

    @app.get("/api/pipeline")
    def get_pipeline():
        doc = read_pipeline()
        if doc is None:
            return err("no pipeline configured", 404, hint="PUT /api/pipeline with a JSON document (see pipeline.example.json and the README)")
        return jsonify(doc)

    @app.put("/api/pipeline")
    def put_pipeline():
        doc = request.get_json(silent=True)
        if doc is None:
            return err("the body must be JSON")
        msg = check_pipeline(doc)
        if msg:
            return err(msg)
        raw = json.dumps(doc, ensure_ascii=False, indent=2)
        if len(raw.encode()) > 512 * 1024:
            return err("pipeline document too large (max 512 KB)", 413)
        os.makedirs(os.path.dirname(os.path.abspath(pipeline_path)), exist_ok=True)
        tmp = f"{pipeline_path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(raw)
        os.replace(tmp, pipeline_path)
        return jsonify(ok=True, stages=len(doc["stages"]))

    @app.delete("/api/pipeline")
    def delete_pipeline():
        try:
            os.remove(pipeline_path)
        except FileNotFoundError:
            return err("no pipeline configured", 404)
        return jsonify(ok=True)

    @app.get("/api/export")
    def export():
        con = db()
        out = {"assets": [], "collections": [], "pipeline": read_pipeline()}
        for r in con.execute("SELECT id FROM assets ORDER BY id"):
            out["assets"].append(full_asset(r["id"]))
        for r in con.execute("SELECT slug FROM collections ORDER BY slug"):
            out["collections"].append(get_collection(r["slug"]).get_json())
        return jsonify(out)

    @app.get("/")
    def index():
        return send_from_directory(app.static_folder, "index.html", max_age=0)

    return app


def main():
    app = create_app()
    app.run(host=os.environ.get("HOST", "0.0.0.0"), port=int(os.environ.get("PORT", "8850")), threaded=True)


if __name__ == "__main__":
    main()
