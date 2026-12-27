"""Game Asset Manager 2: a small Flask + SQLite app to review generated game assets.

Data model: universe (style world) and entity -> variant -> build -> stage outputs, plus released assets and review boards. Everything is uploaded
through the HTTP API, so the app can run on a server without file access. See README.md.
"""
import hmac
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

from .schema import FILE_DIR, file_path, open_database

VERSION = "2.1.0"   # shown by /api/health so a deployment can be told apart from an older image
FEATURES = ["pipeline", "builds", "universes"]

ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._~-]{0,79}$")
KIND_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
STAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._~-]{0,63}$")
IMG_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
VARIANT_FIELDS = (
    "name", "description", "label", "generator", "generator_code", "style", "seed", "concept_prompt", "negative_prompt",
    "model_prompt", "model_method", "status", "parent", "source", "original_code", "notes",
)
VARIANT_STATUSES = ("explore", "picked", "in build", "released", "rejected")
BUILD_STATUSES = ("running", "done", "failed")
STAGE_STATUSES = ("pass", "flag", "fail", "pending", "skipped")
FB_STATUSES = ("open", "done", "wontfix")  # open = not worked in yet, done = worked into the asset, wontfix = decided against
ENTITY_FIELDS = ("name", "category", "description", "role", "anim_spec")
OWNER_URL = {"variant": "v", "stage": "s", "asset": "a"}
URL_OWNER = {v: k for k, v in OWNER_URL.items()}
RELEASE_KINDS = ("sprite_sheet", "sprite_atlas", "gif", "model_glb", "model_image", "ingame")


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
    for sub in (FILE_DIR, "collections", "thumbs"):
        os.makedirs(os.path.join(data_dir, sub), exist_ok=True)
    db_path = os.path.join(data_dir, "gam.sqlite")
    open_database(db_path, data_dir)   # creates the schema or migrates a 1.x database (nothing is deleted)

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
        (Authorization: Bearer / X-GAM-Token) for scripts. Whoever passes the wall may also write."""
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
            (d.commit if resp.status_code < 400 else d.rollback)()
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

    def now():
        return time.time()

    def natural(s):
        return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", str(s))]

    def safe_name(name):
        name = os.path.basename((name or "").replace("\\", "/"))
        name = re.sub(r"[^A-Za-z0-9._~ +()-]", "_", name).strip(" .")
        return name or "file"

    def safe_rel(path):
        parts = [p for p in (path or "").replace("\\", "/").split("/") if p not in ("", ".")]
        if not parts or any(p == ".." or p.startswith(".") for p in parts):
            return None
        return "/".join(re.sub(r"[^A-Za-z0-9._~ +()-]", "_", p) for p in parts)

    # ------------------------------------------------------------ files (all owners)
    def probe(path, mime):
        if Image is None or not (mime or "").startswith("image/"):
            return None, None
        try:
            with Image.open(path) as im:
                return im.size
        except Exception:
            return None, None

    def file_row(r):
        d = {k: r[k] for k in r.keys()}
        d["meta"] = jl(d.get("meta"), {})
        d["url"] = f"/files/{OWNER_URL[d['owner_type']]}/{d['owner_id']}/{d['kind']}/{d['name']}"
        if (d.get("mime") or "").startswith("image/"):
            d["thumb"] = f"/thumb/{d['id']}"
        return d

    def drop_thumbs(fids):
        td = os.path.join(data_dir, "thumbs")
        want = tuple(f"f{i}_" for i in fids)
        for t in os.listdir(td) if os.path.isdir(td) and want else []:
            if t.startswith(want):
                try:
                    os.remove(os.path.join(td, t))
                except OSError:
                    pass

    def store_file(otype, oid, kind, name, data, mime, label=None, sort=0, meta=None):
        name = safe_name(name)
        path = file_path(data_dir, otype, oid, kind, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data)
        mime = mime if mime and mime != "application/octet-stream" else (mimetypes.guess_type(name)[0] or "application/octet-stream")
        if name.lower().endswith(".glb"):
            mime = "model/gltf-binary"
        w, h = probe(path, mime)
        con = db()
        old = con.execute("SELECT id FROM files WHERE owner_type=? AND owner_id=? AND kind=? AND name=?", (otype, oid, kind, name)).fetchone()
        if old:
            con.execute("UPDATE files SET mime=?,size=?,width=?,height=?,label=COALESCE(?,label),sort=?,meta=?,created_at=? WHERE id=?",
                        (mime, len(data), w, h, label, sort, json.dumps(meta or {}), now(), old["id"]))
            fid = old["id"]
            drop_thumbs([fid])
        else:
            fid = con.execute("INSERT INTO files(owner_type,owner_id,kind,name,label,mime,size,width,height,sort,meta,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                              (otype, oid, kind, name, label, mime, len(data), w, h, sort, json.dumps(meta or {}), now())).lastrowid
        return file_row(con.execute("SELECT * FROM files WHERE id=?", (fid,)).fetchone())

    def delete_owner_files(otype, oid):
        con = db()
        ids = [r["id"] for r in con.execute("SELECT id FROM files WHERE owner_type=? AND owner_id=?", (otype, oid))]
        con.execute("DELETE FROM files WHERE owner_type=? AND owner_id=?", (otype, oid))
        drop_thumbs(ids)
        shutil.rmtree(os.path.join(data_dir, FILE_DIR, otype, oid), ignore_errors=True)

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

    def upload_to(otype, oid):
        """POST multipart (kind, name, label, sort, meta, file) to an owner."""
        data, fname, mime, form = read_upload()
        kind = form.get("kind", "other")
        if not KIND_RE.match(kind):
            return err("kind must match " + KIND_RE.pattern)
        name = form.get("name") or fname
        if not name or not data:
            return err("file and name required")
        rec = store_file(otype, oid, kind, name, data, mime, form.get("label"), int(form.get("sort", 0) or 0), parse_meta(form))
        touch_owner(otype, oid)
        return jsonify(rec), 201

    def put_to(otype, oid, kind, name):
        if not KIND_RE.match(kind):
            return err("kind must match " + KIND_RE.pattern)
        data = request.get_data()
        if not data:
            return err("empty body")
        rec = store_file(otype, oid, kind, name, data, request.mimetype, request.args.get("label"), int(request.args.get("sort", 0) or 0),
                         parse_meta(request.args))
        touch_owner(otype, oid)
        return jsonify(rec), 201

    def touch_owner(otype, oid):
        if otype == "variant":
            db().execute("UPDATE variants SET updated_at=? WHERE id=?", (now(), oid))
        elif otype == "stage":
            db().execute("UPDATE stage_outputs SET updated_at=? WHERE id=?", (now(), int(oid)))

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

    def resolve_entity(body):
        """The entity a request talks about (`entity` = code or name, `entity_name` = display name), created when it is new."""
        code = str(body.get("entity") or "").strip()
        name = str(body.get("entity_name") or "").strip()
        if not code and not name:
            return None
        row = entity_by(code or None, name or code or None)
        if row is None:
            if not code:
                code = derive_code(name)
            if not ID_RE.match(code):
                raise ValueError("entity code must match " + ID_RE.pattern)
            db().execute("INSERT INTO entities(code,name,category,created_at) VALUES(?,?,?,?)", (code, name or code, body.get("category") or "Other", now()))
            row = entity_by(code)
        return row

    def entity_dict(r, extra=None):
        d = {k: r[k] for k in r.keys()}
        d["games"] = jl(d.get("games"), [])
        d["meta"] = jl(d.get("meta"), {})
        d.update(extra or {})
        return d

    def pipeline_order():
        doc = read_pipeline()
        return [s["id"] for s in doc["stages"]] if doc else []

    # ---------------------------------------------------------- bulk summaries
    def bulk():
        """Everything the list views need, in a handful of queries."""
        con = db()
        B = {}
        B["concept"] = {}
        for r in con.execute("SELECT owner_id, id FROM files WHERE owner_type='variant' AND kind='concept_image' ORDER BY sort, id"):
            B["concept"].setdefault(r["owner_id"], r["id"])
        B["rating"] = {r["variant_id"]: {"avg": round(r["a"], 2), "count": r["n"]}
                       for r in con.execute("SELECT variant_id, AVG(stars) a, COUNT(*) n FROM ratings GROUP BY variant_id")}
        B["fb"] = {r["variant_id"]: (r["n"], r["o"]) for r in con.execute(
            "SELECT variant_id, COUNT(*) n, SUM(COALESCE(status,'open')='open') o FROM feedback GROUP BY variant_id")}
        B["boards"] = {}
        for r in con.execute("SELECT variant_id, slug FROM board_variants ORDER BY slug"):
            B["boards"].setdefault(r["variant_id"], []).append(r["slug"])
        B["builds"] = {}
        for r in con.execute("SELECT id, variant_id, n, status, pipeline_version FROM builds ORDER BY variant_id, n"):
            B["builds"].setdefault(r["variant_id"], []).append({"id": r["id"], "n": r["n"], "status": r["status"], "pipeline_version": r["pipeline_version"], "stages": {}})
        by_build = {b["id"]: b for bl in B["builds"].values() for b in bl}
        thumbs = {}
        for r in con.execute("""SELECT owner_id, id FROM files WHERE owner_type='stage' AND mime LIKE 'image/%' AND kind NOT IN ('sprite_sheet','sprite_atlas')
                                ORDER BY sort, id"""):
            thumbs.setdefault(int(r["owner_id"]), r["id"])
        for r in con.execute("SELECT id, build_id, stage, status FROM stage_outputs ORDER BY build_id, sort, id"):
            if r["build_id"] in by_build:
                t = thumbs.get(r["id"])
                by_build[r["build_id"]]["stages"][r["stage"]] = {"id": r["id"], "status": r["status"], "thumb": f"/thumb/{t}" if t else None}
        B["assets"] = {}
        for r in con.execute("SELECT a.id, a.variant_id, a.game, b.n FROM assets a JOIN builds b ON b.id=a.build_id ORDER BY a.id"):
            B["assets"].setdefault(r["variant_id"], []).append({"id": r["id"], "game": r["game"], "build": r["n"]})
        return B

    def variant_item(r, B, mine=None):
        d = {k: r[k] for k in r.keys()}
        for f in ("tags", "games"):
            d[f] = jl(d.get(f), [])
        d["meta"] = jl(d.get("meta"), {})
        d["excerpt"] = (d.get("concept_prompt") or "")[:400]
        for k in ("concept_prompt", "negative_prompt", "model_prompt", "notes"):
            d.pop(k, None)
        i = d["id"]
        c = B["concept"].get(i)
        d["concept_thumb"] = f"/thumb/{c}" if c else None
        d["rating"] = B["rating"].get(i, {"avg": None, "count": 0})
        d["mine"] = (mine or {}).get(i, 0)
        n, o = B["fb"].get(i, (0, 0))
        d["feedback_count"], d["feedback_open"] = n, o or 0
        d["boards"] = d["collections"] = B["boards"].get(i, [])
        d["builds"] = B["builds"].get(i, [])
        d["assets"] = B["assets"].get(i, [])
        return d

    VARIANT_SQL = ("SELECT v.*, e.name entity_name, e.category category, u.name universe_name FROM variants v "
                   "LEFT JOIN entities e ON e.code=v.entity LEFT JOIN universes u ON u.slug=v.universe")

    # ------------------------------------------------------------------ session
    @app.get("/api/health")
    def health():
        con = db()
        n = lambda t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        return jsonify(ok=True, assets=n("assets"), variants=n("variants"), builds=n("builds"), thumbnails=Image is not None,
                       version=VERSION, features=FEATURES)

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

    @app.get("/api/meta")
    def meta():
        con = db()
        distinct = lambda col: [r[0] for r in con.execute(f"SELECT DISTINCT {col} FROM variants WHERE {col} IS NOT NULL AND {col}!='' ORDER BY {col}")]
        ents = [{"entity": r["code"], "code": r["code"], "name": r["name"], "category": r["category"], "count": r["n"]}
                for r in con.execute("SELECT e.*, (SELECT COUNT(*) FROM variants v WHERE v.entity=e.code) n FROM entities e ORDER BY e.category, e.name")]
        cats = sorted({e["category"] for e in ents if e["category"]} | set(distinct_cat()))
        return jsonify(generators=distinct("generator"), categories=cats, entities=ents, statuses=list(VARIANT_STATUSES), sources=distinct("source"),
                       boards=board_list_min(), collections=board_list_min(),
                       feedback={r["status"]: r["n"] for r in con.execute("SELECT COALESCE(status,'open') status, COUNT(*) n FROM feedback GROUP BY 1")},
                       games=sorted({g_ for r in con.execute("SELECT games FROM entities") for g_ in jl(r[0], [])} | {r[0] for r in con.execute("SELECT DISTINCT game FROM assets WHERE game!=''")}),
                       universes=[{"slug": r["slug"], "name": r["name"], "prompt_addition": r["prompt_addition"], "count": r["n"]} for r in con.execute(
                           "SELECT u.*, (SELECT COUNT(*) FROM variants v WHERE v.universe=u.slug) n FROM universes u ORDER BY u.name")],
                       tags=sorted({t for r in con.execute("SELECT tags FROM variants") for t in jl(r[0], [])}),
                       stages=stage_counts())

    def distinct_cat():
        return [r[0] for r in db().execute("SELECT DISTINCT category FROM entities WHERE category IS NOT NULL AND category!=''")]

    def board_list_min():
        return [{"slug": r["slug"], "title": r["title"], "date": r["date"]} for r in db().execute("SELECT slug,title,date FROM boards ORDER BY COALESCE(date,0) DESC, title")]

    def stage_counts():
        out = {}
        for r in db().execute("SELECT stage, status, COUNT(*) n FROM stage_outputs GROUP BY stage, status"):
            s = out.setdefault(r["stage"], {"total": 0})
            s[r["status"]] = r["n"]
            s["total"] += r["n"]
        return out

    # ----------------------------------------------------------------- entities
    @app.get("/api/entities")
    def list_entities():
        con = db()
        B = bulk()
        cover, counts, rel = {}, {}, {}
        for r in con.execute("SELECT id, entity, status FROM variants ORDER BY id"):
            counts[r["entity"]] = counts.get(r["entity"], 0) + 1
            if r["status"] not in ("rejected",) and r["id"] in B["concept"]:
                pref = r["status"] in ("released", "in build", "picked")
                c = cover.get(r["entity"])
                if c is None or (pref and not c[1]):
                    cover[r["entity"]] = (B["concept"][r["id"]], pref)
            rel[r["entity"]] = rel.get(r["entity"], 0) + len(B["assets"].get(r["id"], []))
        items = []
        for r in con.execute("SELECT * FROM entities ORDER BY category, name"):
            c = cover.get(r["code"])
            d = entity_dict(r, {"count": counts.get(r["code"], 0), "variant_count": counts.get(r["code"], 0), "released_count": rel.get(r["code"], 0),
                                "cover": f"/thumb/{c[0]}" if c else None})
            items.append(d)
        return jsonify(items=items)

    @app.get("/api/entities/<code>")
    def get_entity(code):
        r = entity_by(code)
        if not r:
            return err("not found", 404)
        con = db()
        B = bulk()
        rows = con.execute(VARIANT_SQL + " WHERE v.entity=?", (r["code"],)).fetchall()
        items = [variant_item(x, B) for x in rows]
        items.sort(key=lambda d: natural(d["id"]))
        usage = {}
        for v in items:
            for a in v["assets"]:
                usage.setdefault(a["game"] or "(no game set)", []).append(a["id"])
        order = pipeline_order()
        seen = {s for v in items for b in v["builds"] for s in b["stages"]}
        stages = [s for s in order if s in seen] + sorted(seen - set(order))
        return jsonify(entity_dict(r, {"variants": items, "usage": usage, "stages": stages, "stage_order": order}))

    @app.route("/api/entities/<code>", methods=["PUT", "PATCH"])
    def put_entity(code):
        """Create or change an entity (name, category, description, role, games, anim_spec)."""
        if not ID_RE.match(code):
            return err("code must match " + ID_RE.pattern)
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return err("JSON object body required")
        con = db()
        r = con.execute("SELECT * FROM entities WHERE code=?", (code,)).fetchone()
        name = str(body.get("name") or (r["name"] if r else code)).strip()
        other = con.execute("SELECT code FROM entities WHERE lower(name)=lower(?) AND code!=?", (name, code)).fetchone()
        if other:
            return err("another entity already has this name", 409, existing=other["code"], hint="merge with POST /api/entities/<code>/merge")
        if not r:
            con.execute("INSERT INTO entities(code,name,created_at) VALUES(?,?,?)", (code, name, now()))
        sets, vals = [], []
        for f in ENTITY_FIELDS:
            if f in body or (f == "name"):
                sets.append(f"{f}=?")
                vals.append(name if f == "name" else (None if body[f] is None else str(body[f])))
        if "games" in body:
            if not isinstance(body["games"], list):
                return err("games must be a list")
            sets.append("games=?")
            vals.append(json.dumps(body["games"], ensure_ascii=False))
        if "meta" in body and isinstance(body["meta"], dict):
            sets.append("meta=?")
            vals.append(json.dumps(body["meta"], ensure_ascii=False))
        con.execute(f"UPDATE entities SET {', '.join(sets)} WHERE code=?", vals + [code])
        return jsonify(entity_dict(con.execute("SELECT * FROM entities WHERE code=?", (code,)).fetchone()))

    @app.post("/api/entities/<code>/merge")
    def merge_entity(code):
        """Move all variants of `code` to the entity `into` (same game object under two names) and drop `code`."""
        body = request.get_json(silent=True) or {}
        con = db()
        src = con.execute("SELECT * FROM entities WHERE code=?", (code,)).fetchone()
        dst = entity_by(str(body.get("into") or ""))
        if not src or not dst:
            return err("unknown entity", 404)
        if src["code"] == dst["code"]:
            return err("same entity")
        n = 0
        for a in con.execute("SELECT id, meta FROM variants WHERE entity=?", (code,)).fetchall():
            m = jl(a["meta"], {})
            m.setdefault("original_entity", {"code": src["code"], "name": src["name"]})
            con.execute("UPDATE variants SET entity=?, meta=?, updated_at=? WHERE id=?", (dst["code"], json.dumps(m, ensure_ascii=False), now(), a["id"]))
            n += 1
        con.execute("DELETE FROM entities WHERE code=?", (code,))
        return jsonify(ok=True, moved=n, into=dst["code"])

    @app.delete("/api/entities/<code>")
    def delete_entity(code):
        con = db()
        if con.execute("SELECT 1 FROM variants WHERE entity=?", (code,)).fetchone():
            return err("entity still has variants (merge it instead)", 409)
        con.execute("DELETE FROM entities WHERE code=?", (code,))
        return jsonify(ok=True)

    # ---------------------------------------------------------------- universes
    def universe_by(key):
        """A universe by slug or by name (case does not matter)."""
        return db().execute("SELECT * FROM universes WHERE slug=? OR lower(name)=lower(?) ORDER BY slug!=?", (key, key, key)).fetchone()

    def universe_dict(r, extra=None):
        d = {k: r[k] for k in r.keys()}
        d.update(extra or {})
        return d

    @app.get("/api/universes")
    def list_universes():
        con = db()
        B = bulk()
        cover, variants, entities = {}, {}, {}
        for r in con.execute("SELECT id, universe, entity, status FROM variants WHERE universe IS NOT NULL ORDER BY id"):
            u = r["universe"]
            variants[u] = variants.get(u, 0) + 1
            entities.setdefault(u, set()).add(r["entity"])
            if r["status"] != "rejected" and r["id"] in B["concept"]:
                pref = r["status"] in ("released", "in build", "picked")
                if u not in cover or (pref and not cover[u][1]):
                    cover[u] = (B["concept"][r["id"]], pref)
        items = [universe_dict(r, {"variant_count": variants.get(r["slug"], 0), "entity_count": len(entities.get(r["slug"], ())),
                                   "cover": f"/thumb/{cover[r['slug']][0]}" if r["slug"] in cover else None})
                 for r in con.execute("SELECT * FROM universes ORDER BY name")]
        unassigned = con.execute("SELECT COUNT(*) FROM variants WHERE universe IS NULL").fetchone()[0]
        return jsonify(items=items, unassigned=unassigned)

    @app.get("/api/universes/<slug>")
    def get_universe(slug):
        r = db().execute("SELECT * FROM universes WHERE slug=?", (slug,)).fetchone()
        if not r:
            return err("not found", 404)
        B = bulk()
        items = [variant_item(x, B) for x in db().execute(VARIANT_SQL + " WHERE v.universe=?", (slug,))]
        items.sort(key=lambda d: natural(d["id"]))
        return jsonify(universe_dict(r, {"variants": items}))

    def save_universe(slug, body):
        """Create or change one universe. Returns an error response or None."""
        con = db()
        r = con.execute("SELECT * FROM universes WHERE slug=?", (slug,)).fetchone()
        name = str(body.get("name") or (r["name"] if r else slug)).strip()
        other = con.execute("SELECT slug FROM universes WHERE lower(name)=lower(?) AND slug!=?", (name, slug)).fetchone()
        if other:
            return err("another universe already has this name", 409, existing=other["slug"])
        if not r:
            con.execute("INSERT INTO universes(slug,name,created_at) VALUES(?,?,?)", (slug, name, now()))
        sets, vals = ["name=?", "updated_at=?"], [name, now()]
        for f in ("description", "prompt_addition"):
            if f in body:
                sets.append(f"{f}=?")
                vals.append(None if body[f] in (None, "") else str(body[f]))
        con.execute(f"UPDATE universes SET {', '.join(sets)} WHERE slug=?", vals + [slug])
        return None

    @app.post("/api/universes")
    def create_universe():
        """{name, description, prompt_addition}; the slug is made from the name."""
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not str(body.get("name") or "").strip():
            return err("name required")
        base = re.sub(r"[^a-z0-9]+", "-", str(body["name"]).lower()).strip("-")[:60] or "universe"
        slug, n = base, 2
        while db().execute("SELECT 1 FROM universes WHERE slug=?", (slug,)).fetchone():
            slug, n = f"{base}-{n}", n + 1
        bad = save_universe(slug, body)
        if bad:
            return bad
        return jsonify(universe_dict(db().execute("SELECT * FROM universes WHERE slug=?", (slug,)).fetchone())), 201

    @app.route("/api/universes/<slug>", methods=["PUT", "PATCH"])
    def put_universe(slug):
        if not ID_RE.match(slug):
            return err("slug must match " + ID_RE.pattern)
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return err("JSON object body required")
        bad = save_universe(slug, body)
        if bad:
            return bad
        return jsonify(universe_dict(db().execute("SELECT * FROM universes WHERE slug=?", (slug,)).fetchone()))

    @app.delete("/api/universes/<slug>")
    def delete_universe(slug):
        """The variants stay, they just belong to no universe afterwards."""
        con = db()
        if not con.execute("SELECT 1 FROM universes WHERE slug=?", (slug,)).fetchone():
            return err("not found", 404)
        con.execute("DELETE FROM universes WHERE slug=?", (slug,))
        return jsonify(ok=True)

    # ----------------------------------------------------------------- variants
    def full_variant(vid):
        con = db()
        r = con.execute(VARIANT_SQL + " WHERE v.id=?", (vid,)).fetchone()
        if not r:
            return None
        d = {k: r[k] for k in r.keys()}
        for f in ("tags", "games"):
            d[f] = jl(d.get(f), [])
        d["meta"] = jl(d.get("meta"), {})
        er = con.execute("SELECT * FROM entities WHERE code=?", (d["entity"],)).fetchone()
        d["entity_info"] = entity_dict(er) if er else None
        ur = con.execute("SELECT * FROM universes WHERE slug=?", (d["universe"],)).fetchone()
        d["universe_info"] = universe_dict(ur) if ur else None
        d["files"] = [file_row(f) for f in con.execute("SELECT * FROM files WHERE owner_type='variant' AND owner_id=? ORDER BY kind, sort, name", (vid,))]
        d["rating"] = rating_of(vid)
        d["ratings"] = [{"voter": x["voter"], "stars": x["stars"], "ts": x["ts"]} for x in con.execute("SELECT * FROM ratings WHERE variant_id=?", (vid,))]
        d["feedback"] = [fb_dict(x) for x in con.execute(FB_SQL + " WHERE f.variant_id=? ORDER BY f.ts DESC, f.id DESC", (vid,))]
        d["boards"] = d["collections"] = [{"slug": c["slug"], "title": c["title"], "game": c["game"], "generator": c["generator"]}
                                          for c in con.execute("SELECT c.* FROM board_variants bv JOIN boards c USING(slug) WHERE bv.variant_id=? ORDER BY c.title", (vid,))]
        d["pictures"] = [{"id": p["id"], "slug": p["slug"], "caption": p["caption"], "kind": p["kind"], "mime": p["mime"],
                          "url": f"/files/_b/{p['slug']}/{p['path']}", "thumb": f"/thumb/c/{p['id']}", "collection_title": p["title"]}
                         for p in con.execute("""SELECT p.*, c.title FROM picture_variants pv JOIN board_pictures p ON p.id=pv.picture_id
                                                 JOIN boards c ON c.slug=p.slug WHERE pv.variant_id=? ORDER BY c.title, p.position, p.id""", (vid,))]
        d["builds"] = [build_dict(b) for b in con.execute("SELECT * FROM builds WHERE variant_id=? ORDER BY n", (vid,))]
        d["assets"] = [{"id": a["id"], "game": a["game"], "build": a["n"], "name": a["name"]}
                       for a in con.execute("SELECT a.*, b.n FROM assets a JOIN builds b ON b.id=a.build_id WHERE a.variant_id=? ORDER BY a.id", (vid,))]
        d["type"] = "variant"
        return d

    def rating_of(vid):
        r = db().execute("SELECT AVG(stars) a, COUNT(*) n FROM ratings WHERE variant_id=?", (vid,)).fetchone()
        return {"avg": round(r["a"], 2) if r["a"] is not None else None, "count": r["n"]}

    @app.get("/api/variants")
    def list_variants():
        con = db()
        where, args = [], []
        q = (request.args.get("q") or "").strip()
        if q:
            where.append("(v.id LIKE ? OR v.name LIKE ? OR v.description LIKE ? OR e.name LIKE ? OR v.concept_prompt LIKE ? OR v.notes LIKE ? OR v.tags LIKE ? OR v.style LIKE ? OR v.generator LIKE ?)")
            args += [f"%{q}%"] * 9
        for key, col in (("entity", "v.entity"), ("category", "e.category"), ("generator", "v.generator"), ("status", "v.status"), ("source", "v.source"), ("style", "v.style")):
            v = request.args.getlist(key)
            if v:
                where.append(f"{col} IN ({','.join('?' * len(v))})")
                args += v
        uni = request.args.getlist("universe")
        if uni:   # "none" = variants without a universe
            parts = [f"v.universe IN ({','.join('?' * len(uni))})"] + (["v.universe IS NULL"] if "none" in uni else [])
            where.append("(" + " OR ".join(parts) + ")")
            args += uni
        tag = request.args.get("tag")
        if tag:
            where.append("v.tags LIKE ?")
            args.append(f'%"{tag}"%')
        game = request.args.get("game")
        if game:
            where.append("(v.games LIKE ? OR v.id IN (SELECT variant_id FROM assets WHERE game=?))")
            args += [f'%"{game}"%', game]
        col = request.args.get("board") or request.args.get("collection")
        if col:
            where.append("v.id IN (SELECT variant_id FROM board_variants WHERE slug=?)")
            args.append(col)
        if request.args.get("hide_inactive") == "1":
            where.append("v.status NOT IN ('explore','rejected')")
        stage = request.args.get("stage")
        if stage:
            sst = request.args.get("stage_status")
            where.append("v.id IN (SELECT b.variant_id FROM stage_outputs so JOIN builds b ON b.id=so.build_id WHERE so.stage=?" + (" AND so.status=?" if sst else "") + ")")
            args += [stage] + ([sst] if sst else [])
        has = request.args.get("has")
        if has == "build":
            where.append("v.id IN (SELECT variant_id FROM builds)")
        elif has == "asset":
            where.append("v.id IN (SELECT variant_id FROM assets)")
        minr = request.args.get("min_rating")
        if minr:
            where.append("v.id IN (SELECT variant_id FROM ratings GROUP BY variant_id HAVING AVG(stars)>=?)")
            args.append(float(minr))
        if request.args.get("unrated") == "1":
            where.append("v.id NOT IN (SELECT variant_id FROM ratings)")
        wf = request.args.get("with_feedback")
        if wf == "1":
            where.append("v.id IN (SELECT variant_id FROM feedback)")
        elif wf == "open":
            where.append("v.id IN (SELECT variant_id FROM feedback WHERE COALESCE(status,'open')='open')")
        rows = con.execute(VARIANT_SQL + (" WHERE " + " AND ".join(where) if where else ""), args).fetchall()
        B = bulk()
        voter = request.args.get("voter")
        mine = {x["variant_id"]: x["stars"] for x in con.execute("SELECT variant_id, stars FROM ratings WHERE voter=?", (voter,))} if voter else {}
        items = [variant_item(r, B, mine) for r in rows]
        sort = request.args.get("sort", "id")
        if sort == "rating":
            items.sort(key=lambda d: (-(d["rating"]["avg"] or 0), natural(d["id"])))
        elif sort == "newest":
            items.sort(key=lambda d: -(d["created_at"] or 0))
        else:
            items.sort(key=lambda d: natural(d["id"]))
        return jsonify(total=len(items), items=items)

    def apply_variant(vid, body):
        sets, vals = [], []
        ent = resolve_entity(body)
        if ent:
            sets.append("entity=?")
            vals.append(ent["code"])
        for f in VARIANT_FIELDS:
            if f in body:
                v = body[f]
                if f == "status" and v not in VARIANT_STATUSES:
                    raise ValueError("status must be one of " + ", ".join(VARIANT_STATUSES))
                sets.append(f"{f}=?")
                vals.append(None if v is None else str(v))
        if "universe" in body:   # slug or name of an existing universe; empty = none
            key = str(body["universe"] or "").strip()
            u = universe_by(key) if key else None
            if key and not u:
                raise ValueError(f"unknown universe: {key} (create it first: PUT /api/universes/<slug>)")
            sets.append("universe=?")
            vals.append(u["slug"] if u else None)
        if "variant" in body and "label" not in body:   # 1.x field name
            sets.append("label=?")
            vals.append(None if body["variant"] is None else str(body["variant"]))
        for f in ("tags", "games", "meta"):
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
        db().execute(f"UPDATE variants SET {', '.join(sets)} WHERE id=?", vals + [vid])

    def next_id(code):
        """<CODE>-<NNN> with NNN one above the highest numeric suffix already used for that code (legacy ids like TNK-017 count)."""
        pref = re.sub(r"[^A-Za-z0-9._~-]", "", str(code).upper())
        rx = re.compile("^" + re.escape(pref) + r"-(\d+)$")
        top = 0
        for (i,) in db().execute("SELECT id FROM variants WHERE id LIKE ?", (pref + "-%",)):
            m = rx.match(i)
            if m:
                top = max(top, int(m.group(1)))
        n = top + 1
        while db().execute("SELECT 1 FROM variants WHERE id=?", (f"{pref}-{n:03d}",)).fetchone():
            n += 1
        return f"{pref}-{n:03d}"

    def id_taken(i):
        return db().execute("SELECT 1 FROM variants WHERE id=? UNION SELECT 1 FROM assets WHERE id=?", (i, i)).fetchone()

    @app.post("/api/variants")
    def create_variant():
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return err("JSON object body required")
        vid = str(body.get("id") or "").strip()
        con = db()
        generated = False
        try:
            ent = resolve_entity(body)
        except ValueError as e:
            return err(str(e))
        if not vid:  # no id: the system makes <ENTITY>-<NNN>
            if not ent:
                return err("id or entity required (the id is generated from the entity code)")
            vid, generated = next_id(ent["code"]), True
        if not ID_RE.match(vid):
            return err("id must match " + ID_RE.pattern)
        if not ent:
            code = (re.split(r"[-_]", vid)[0] or "X").upper()
            ent = resolve_entity({"entity": code, "category": body.get("category")})
        mode = request.args.get("on_conflict", "error")
        renamed_from = None
        if id_taken(vid):
            exists = con.execute("SELECT 1 FROM variants WHERE id=?", (vid,)).fetchone()
            if mode == "skip":
                return jsonify(id=vid, created=False, skipped=True)
            if mode == "update" and exists:
                try:
                    apply_variant(vid, body)
                except ValueError as e:
                    return err(str(e))
                return jsonify(id=vid, created=False, updated=True)
            if mode == "rename":
                n = 2
                while id_taken(f"{vid}-v{n}"):
                    n += 1
                renamed_from, vid = vid, f"{vid}-v{n}"
                body = {**body, "original_code": body.get("original_code") or renamed_from}
            else:
                return err("id exists", 409, id=vid, hint="use ?on_conflict=update|skip|rename")
        con.execute("INSERT INTO variants(id, entity, created_at, updated_at) VALUES(?,?,?,?)", (vid, ent["code"], now(), now()))
        try:
            apply_variant(vid, {**body, "entity": ent["code"]})
        except ValueError as e:
            con.rollback()
            return err(str(e))
        resp = jsonify(id=vid, created=True, renamed_from=renamed_from, generated=generated)
        resp.status_code = 201
        return resp

    def need_variant(vid):
        return db().execute("SELECT 1 FROM variants WHERE id=?", (vid,)).fetchone()

    @app.get("/api/variants/<vid>")
    def get_variant(vid):
        d = full_variant(vid)
        return jsonify(d) if d else err("not found", 404)

    @app.route("/api/variants/<vid>", methods=["PUT", "PATCH"])
    def update_variant(vid):
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return err("JSON object body required")
        con = db()
        if not need_variant(vid):
            if request.method == "PUT" and ID_RE.match(vid) and not id_taken(vid):   # PUT = upsert
                ent = resolve_entity(body) or resolve_entity({"entity": (re.split(r"[-_]", vid)[0] or "X").upper()})
                con.execute("INSERT INTO variants(id, entity, created_at, updated_at) VALUES(?,?,?,?)", (vid, ent["code"], now(), now()))
            else:
                return err("not found", 404)
        try:
            apply_variant(vid, body)
        except ValueError as e:
            con.rollback()
            return err(str(e))
        return jsonify(full_variant(vid))

    @app.delete("/api/variants/<vid>")
    def delete_variant(vid):
        con = db()
        if not need_variant(vid):
            return err("not found", 404)
        for b in con.execute("SELECT id FROM builds WHERE variant_id=?", (vid,)).fetchall():
            drop_build_files(b["id"])
        for a in con.execute("SELECT id FROM assets WHERE variant_id=?", (vid,)).fetchall():
            delete_owner_files("asset", a["id"])
        delete_owner_files("variant", vid)
        con.execute("DELETE FROM variants WHERE id=?", (vid,))
        return jsonify(ok=True)

    @app.post("/api/variants/<vid>/files")
    def variant_upload(vid):
        if not need_variant(vid):
            return err("variant not found", 404)
        return upload_to("variant", vid)

    @app.put("/api/variants/<vid>/files/<kind>/<path:name>")
    def variant_put(vid, kind, name):
        if not need_variant(vid):
            return err("variant not found", 404)
        return put_to("variant", vid, kind, name)

    @app.delete("/api/files/<int:fid>")
    def delete_file(fid):
        con = db()
        r = con.execute("SELECT * FROM files WHERE id=?", (fid,)).fetchone()
        if not r:
            return err("not found", 404)
        con.execute("DELETE FROM files WHERE id=?", (fid,))
        drop_thumbs([fid])
        try:
            os.remove(file_path(data_dir, r["owner_type"], r["owner_id"], r["kind"], r["name"]))
        except OSError:
            pass
        return jsonify(ok=True)

    # ------------------------------------------------------------ ratings, feedback
    @app.post("/api/variants/<vid>/rating")
    def set_rating(vid):
        if not need_variant(vid):
            return err("not found", 404)
        body = request.get_json(silent=True) or {}
        voter = str(body.get("voter") or "me")[:40]
        try:
            stars = int(body.get("stars"))
        except (TypeError, ValueError):
            return err("stars 0-5 required")
        con = db()
        if stars == 0:
            con.execute("DELETE FROM ratings WHERE variant_id=? AND voter=?", (vid, voter))
        elif 1 <= stars <= 5:
            con.execute("INSERT INTO ratings(variant_id,voter,stars,ts) VALUES(?,?,?,?) ON CONFLICT(variant_id,voter) DO UPDATE SET stars=excluded.stars, ts=excluded.ts",
                        (vid, voter, stars, now()))
        else:
            return err("stars 0-5 required")
        return jsonify(rating=rating_of(vid), voter=voter, stars=stars)

    FB_SQL = """SELECT f.*, COALESCE(f.status,'open') st, so.stage stage, b.n build_n FROM feedback f
                LEFT JOIN stage_outputs so ON so.id=f.stage_output_id LEFT JOIN builds b ON b.id=so.build_id"""

    def fb_dict(r):
        d = {k: r[k] for k in r.keys() if k not in ("st", "build_n")}
        d["status"] = r["st"]
        d["asset_id"] = r["variant_id"]    # 1.x name, read by the triage script
        d["build"] = r["build_n"]
        return d

    @app.post("/api/variants/<vid>/feedback")
    def add_feedback(vid):
        if not need_variant(vid):
            return err("not found", 404)
        body = request.get_json(silent=True) or {}
        text = str(body.get("text") or "").strip()
        if not text:
            return err("text required")
        con = db()
        so_id = body.get("stage_output_id")
        if so_id is None and body.get("stage") and body.get("build"):
            r = con.execute("SELECT so.id FROM stage_outputs so JOIN builds b ON b.id=so.build_id WHERE b.variant_id=? AND b.n=? AND so.stage=?",
                            (vid, int(body["build"]), str(body["stage"]))).fetchone()
            so_id = r["id"] if r else None
        if so_id is not None and not con.execute("SELECT 1 FROM stage_outputs so JOIN builds b ON b.id=so.build_id WHERE so.id=? AND b.variant_id=?", (so_id, vid)).fetchone():
            return err("stage output does not belong to this variant", 400)
        cur = con.execute("INSERT INTO feedback(variant_id,author,text,ts,status,stage_output_id) VALUES(?,?,?,?,?,?)",
                          (vid, str(body.get("author") or "me")[:40], text[:5000], now(), "open", so_id))
        return jsonify(fb_dict(con.execute(FB_SQL + " WHERE f.id=?", (cur.lastrowid,)).fetchone())), 201

    @app.get("/api/feedback")
    def list_feedback():
        """All feedback, newest first, with the variant it belongs to. ?status=open|done|wontfix  ?variant=ID (or ?asset=ID)  ?q=text"""
        con = db()
        where, args = [], []
        st = request.args.get("status")
        if st in FB_STATUSES:
            where.append("COALESCE(f.status,'open')=?")
            args.append(st)
        vq = request.args.get("variant") or request.args.get("asset")
        if vq:
            where.append("f.variant_id=?")
            args.append(vq)
        q = (request.args.get("q") or "").strip()
        if q:
            where.append("(f.text LIKE ? OR f.variant_id LIKE ? OR e.name LIKE ?)")
            args += [f"%{q}%"] * 3
        B = bulk()
        items = []
        for r in con.execute(f"""SELECT f.*, COALESCE(f.status,'open') st, so.stage stage, b.n build_n, e.name entity_name, v.name, v.description, v.generator
                                 FROM feedback f JOIN variants v ON v.id=f.variant_id LEFT JOIN entities e ON e.code=v.entity
                                 LEFT JOIN stage_outputs so ON so.id=f.stage_output_id LEFT JOIN builds b ON b.id=so.build_id
                                 {'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY f.ts DESC, f.id DESC""", args):
            d = fb_dict(r)
            d.update(entity_name=r["entity_name"], name=r["name"], description=r["description"], generator=r["generator"])
            t = B["concept"].get(r["variant_id"])
            d["thumb"] = f"/thumb/{t}" if t else None
            items.append(d)
        counts = {r["status"]: r["n"] for r in con.execute("SELECT COALESCE(status,'open') status, COUNT(*) n FROM feedback GROUP BY 1")}
        return jsonify(total=len(items), counts={k: counts.get(k, 0) for k in FB_STATUSES}, items=items)

    @app.patch("/api/feedback/<int:fid>")
    def patch_feedback(fid):
        """Set the status (open = not worked in yet, done = worked into the asset, wontfix) and an optional note."""
        body = request.get_json(silent=True) or {}
        con = db()
        if not con.execute("SELECT 1 FROM feedback WHERE id=?", (fid,)).fetchone():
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
        return jsonify(fb_dict(con.execute(FB_SQL + " WHERE f.id=?", (fid,)).fetchone()))

    @app.delete("/api/feedback/<int:fid>")
    def del_feedback(fid):
        db().execute("DELETE FROM feedback WHERE id=?", (fid,))
        return jsonify(ok=True)

    # ------------------------------------------------------------------- builds
    def build_row(vid, n):
        return db().execute("SELECT * FROM builds WHERE variant_id=? AND n=?", (vid, n)).fetchone()

    def stage_dict(so):
        d = {k: so[k] for k in so.keys()}
        d["gate"] = jl(d.get("gate"), {})
        d["files"] = [file_row(f) for f in db().execute("SELECT * FROM files WHERE owner_type='stage' AND owner_id=? ORDER BY sort, kind, name", (str(so["id"]),))]
        d["feedback_count"] = db().execute("SELECT COUNT(*) FROM feedback WHERE stage_output_id=?", (so["id"],)).fetchone()[0]
        return d

    def build_dict(b):
        d = {k: b[k] for k in b.keys()}
        d["config"] = jl(d.get("config"), {})
        order = pipeline_order()
        stages = [stage_dict(s) for s in db().execute("SELECT * FROM stage_outputs WHERE build_id=?", (b["id"],))]
        stages.sort(key=lambda s: (order.index(s["stage"]) if s["stage"] in order else 999, s["sort"], s["id"]))
        d["stages"] = stages
        d["assets"] = [{"id": a["id"], "game": a["game"]} for a in db().execute("SELECT id, game FROM assets WHERE build_id=?", (b["id"],))]
        return d

    def drop_build_files(bid):
        for s in db().execute("SELECT id FROM stage_outputs WHERE build_id=?", (bid,)).fetchall():
            delete_owner_files("stage", str(s["id"]))

    def set_stage(build, stage, body):
        if not STAGE_RE.match(stage):
            raise ValueError("stage id must match " + STAGE_RE.pattern)
        if not isinstance(body, dict):
            raise ValueError("stage body must be an object")
        st = body.get("status", "pass")
        if st not in STAGE_STATUSES:
            raise ValueError("stage status must be one of " + ", ".join(STAGE_STATUSES))
        gate = body.get("gate", None)
        if gate is not None and not isinstance(gate, dict):
            raise ValueError("gate must be an object")
        con = db()
        old = con.execute("SELECT id FROM stage_outputs WHERE build_id=? AND stage=?", (build["id"], stage)).fetchone()
        if old:
            sets, vals = ["updated_at=?"], [now()]
            if "status" in body:
                sets.append("status=?"); vals.append(st)
            if gate is not None:
                sets.append("gate=?"); vals.append(json.dumps(gate, ensure_ascii=False))
            for f in ("note", "summary"):
                if f in body:
                    sets.append(f"{f}=?"); vals.append(None if body[f] is None else str(body[f]))
            if "sort" in body:
                sets.append("sort=?"); vals.append(int(body["sort"]))
            con.execute(f"UPDATE stage_outputs SET {', '.join(sets)} WHERE id=?", vals + [old["id"]])
            return old["id"]
        return con.execute("INSERT INTO stage_outputs(build_id,stage,status,gate,note,summary,sort,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                           (build["id"], stage, st, json.dumps(gate or {}, ensure_ascii=False), body.get("note"), body.get("summary"),
                            int(body.get("sort", 0) or 0), now(), now())).lastrowid

    def known_stages():
        return set(pipeline_order())

    @app.get("/api/variants/<vid>/builds")
    def list_builds(vid):
        if not need_variant(vid):
            return err("not found", 404)
        return jsonify(items=[build_dict(b) for b in db().execute("SELECT * FROM builds WHERE variant_id=? ORDER BY n", (vid,))])

    @app.get("/api/variants/<vid>/builds/<int:n>")
    def get_build(vid, n):
        b = build_row(vid, n)
        return jsonify(build_dict(b)) if b else err("not found", 404)

    @app.put("/api/variants/<vid>/builds/<n>")
    def put_build(vid, n):
        """Create or update a build: {status, pipeline_version, config, summary, stages: {stage_id: {status, gate, note, summary}}}.
        `n` is a number, or `new` for the next free number. Files go to .../stages/<stage>/files/<kind>/<name>."""
        if not need_variant(vid):
            return err("variant not found", 404)
        body = request.get_json(silent=True)
        if body is None:
            body = {}
        if not isinstance(body, dict):
            return err("JSON object body required")
        con = db()
        if n == "new":
            n = (con.execute("SELECT COALESCE(MAX(n),0)+1 FROM builds WHERE variant_id=?", (vid,)).fetchone()[0])
        else:
            try:
                n = int(n)
            except ValueError:
                return err("n must be a number or 'new'")
            if n < 1:
                return err("n must be 1 or more")
        if "status" in body and body["status"] not in BUILD_STATUSES:
            return err("build status must be one of " + ", ".join(BUILD_STATUSES))
        b = build_row(vid, n)
        if not b:
            con.execute("INSERT INTO builds(variant_id,n,status,created_at,updated_at) VALUES(?,?,?,?,?)", (vid, n, body.get("status", "done"), now(), now()))
            con.execute("UPDATE variants SET status='in build', updated_at=? WHERE id=? AND status IN ('explore','picked')", (now(), vid))
            b = build_row(vid, n)
        sets, vals = ["updated_at=?"], [now()]
        for f in ("status", "pipeline_version", "summary"):
            if f in body:
                sets.append(f"{f}=?"); vals.append(None if body[f] is None else str(body[f]))
        if "config" in body:
            if not isinstance(body["config"], dict):
                return err("config must be an object")
            sets.append("config=?"); vals.append(json.dumps(body["config"], ensure_ascii=False))
        con.execute(f"UPDATE builds SET {', '.join(sets)} WHERE id=?", vals + [b["id"]])
        warnings = []
        known = known_stages()
        for stage, sbody in (body.get("stages") or {}).items():
            try:
                set_stage(b, stage, sbody)
            except ValueError as e:
                con.rollback()
                return err(str(e))
            if known and stage not in known:
                warnings.append(f"stage {stage} is not in the pipeline document")
        out = build_dict(build_row(vid, n))
        out["warnings"] = warnings
        return jsonify(out)

    @app.delete("/api/variants/<vid>/builds/<int:n>")
    def delete_build(vid, n):
        b = build_row(vid, n)
        if not b:
            return err("not found", 404)
        for a in db().execute("SELECT id FROM assets WHERE build_id=?", (b["id"],)).fetchall():
            delete_owner_files("asset", a["id"])
        drop_build_files(b["id"])
        db().execute("DELETE FROM builds WHERE id=?", (b["id"],))
        refresh_variant_status(vid)
        return jsonify(ok=True)

    def stage_for(vid, n, stage, create=True):
        b = build_row(vid, n)
        if not b:
            return None, None
        so = db().execute("SELECT * FROM stage_outputs WHERE build_id=? AND stage=?", (b["id"], stage)).fetchone()
        if not so and create:
            if not STAGE_RE.match(stage):
                return b, None
            sid = set_stage(b, stage, {"status": "pending"})
            so = db().execute("SELECT * FROM stage_outputs WHERE id=?", (sid,)).fetchone()
        return b, so

    @app.route("/api/variants/<vid>/builds/<int:n>/stages/<stage>", methods=["PUT", "PATCH"])
    def put_stage(vid, n, stage):
        b = build_row(vid, n)
        if not b:
            return err("build not found", 404)
        try:
            sid = set_stage(b, stage, request.get_json(silent=True) or {})
        except ValueError as e:
            return err(str(e))
        return jsonify(stage_dict(db().execute("SELECT * FROM stage_outputs WHERE id=?", (sid,)).fetchone()))

    @app.delete("/api/variants/<vid>/builds/<int:n>/stages/<stage>")
    def delete_stage(vid, n, stage):
        b, so = stage_for(vid, n, stage, create=False)
        if not so:
            return err("not found", 404)
        delete_owner_files("stage", str(so["id"]))
        db().execute("DELETE FROM stage_outputs WHERE id=?", (so["id"],))
        return jsonify(ok=True)

    @app.put("/api/variants/<vid>/builds/<int:n>/stages/<stage>/files/<kind>/<path:name>")
    def stage_put(vid, n, stage, kind, name):
        b, so = stage_for(vid, n, stage)
        if not b:
            return err("build not found", 404)
        if not so:
            return err("bad stage id", 400)
        return put_to("stage", str(so["id"]), kind, name)

    @app.post("/api/variants/<vid>/builds/<int:n>/stages/<stage>/files")
    def stage_post(vid, n, stage):
        b, so = stage_for(vid, n, stage)
        if not b:
            return err("build not found", 404)
        if not so:
            return err("bad stage id", 400)
        return upload_to("stage", str(so["id"]))

    def slug_part(s):
        return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")[:30]

    def refresh_variant_status(vid):
        con = db()
        if con.execute("SELECT 1 FROM assets WHERE variant_id=?", (vid,)).fetchone():
            new = "released"
        elif con.execute("SELECT 1 FROM builds WHERE variant_id=?", (vid,)).fetchone():
            new = "in build"
        else:
            new = "picked"
        cur = con.execute("SELECT status FROM variants WHERE id=?", (vid,)).fetchone()
        if cur and cur["status"] != "rejected" and (cur["status"] in ("released", "in build") or new != "picked"):
            con.execute("UPDATE variants SET status=?, updated_at=? WHERE id=?", (new, now(), vid))

    @app.post("/api/variants/<vid>/builds/<int:n>/release")
    def release_build(vid, n):
        """Release a build as an asset for a game: {game, name, notes}. Asset id = <variant>-b<n>[-<game>]."""
        b = build_row(vid, n)
        if not b:
            return err("build not found", 404)
        body = request.get_json(silent=True) or {}
        game = str(body.get("game") or "").strip()
        con = db()
        old = con.execute("SELECT id FROM assets WHERE build_id=? AND game=?", (b["id"], game)).fetchone()
        if old:
            return jsonify(id=old["id"], created=False)
        aid = f"{vid}-b{n}" + (f"-{slug_part(game)}" if game else "")
        if id_taken(aid):
            return err("asset id already taken", 409, id=aid)
        con.execute("INSERT INTO assets(id,variant_id,build_id,game,name,notes,meta,created_at) VALUES(?,?,?,?,?,?,?,?)",
                    (aid, vid, b["id"], game, body.get("name") or f"{vid} build {n}" + (f" ({game})" if game else ""), body.get("notes"),
                     json.dumps(body.get("meta") or {}), now()))
        con.execute("UPDATE variants SET status='released', updated_at=? WHERE id=?", (now(), vid))
        resp = jsonify(id=aid, created=True)
        resp.status_code = 201
        return resp

    # ------------------------------------------------------------------- assets
    def full_asset(aid):
        con = db()
        a = con.execute("SELECT * FROM assets WHERE id=?", (aid,)).fetchone()
        if not a:
            return None
        d = {k: a[k] for k in a.keys()}
        d["meta"] = jl(d.get("meta"), {})
        b = con.execute("SELECT * FROM builds WHERE id=?", (a["build_id"],)).fetchone()
        d["build"] = {"n": b["n"], "status": b["status"], "pipeline_version": b["pipeline_version"], "config": jl(b["config"], {})}
        v = con.execute(VARIANT_SQL + " WHERE v.id=?", (a["variant_id"],)).fetchone()
        d["variant"] = {k: v[k] for k in ("id", "entity", "entity_name", "category", "label", "description", "status")}
        files = []
        for s in con.execute("SELECT id, stage FROM stage_outputs WHERE build_id=?", (b["id"],)):
            for f in con.execute("SELECT * FROM files WHERE owner_type='stage' AND owner_id=? ORDER BY sort, kind, name", (str(s["id"]),)):
                if f["kind"] in RELEASE_KINDS:
                    fr = file_row(f)
                    fr["stage"] = s["stage"]
                    files.append(fr)
        files += [file_row(f) for f in con.execute("SELECT * FROM files WHERE owner_type='asset' AND owner_id=? ORDER BY sort, kind, name", (aid,))]
        d["files"] = files
        d["type"] = "asset"
        return d

    @app.get("/api/assets")
    def list_assets():
        """Released assets (sprite sets). ?game= ?entity= ?variant="""
        con = db()
        where, args = [], []
        for key, col in (("game", "a.game"), ("entity", "v.entity"), ("variant", "a.variant_id")):
            if request.args.get(key):
                where.append(f"{col}=?")
                args.append(request.args[key])
        items = []
        B = bulk()
        for r in con.execute(f"""SELECT a.*, b.n build_n, v.entity, e.name entity_name FROM assets a JOIN builds b ON b.id=a.build_id
                                 JOIN variants v ON v.id=a.variant_id LEFT JOIN entities e ON e.code=v.entity
                                 {'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY a.id""", args):
            d = {k: r[k] for k in ("id", "variant_id", "game", "name", "entity", "entity_name", "created_at")}
            d["build"] = r["build_n"]
            c = B["concept"].get(r["variant_id"])
            d["concept_thumb"] = f"/thumb/{c}" if c else None
            items.append(d)
        return jsonify(total=len(items), items=items)

    @app.post("/api/assets")
    def create_asset_alias():
        """1.x name for creating a design: now creates a variant (releasing is POST /api/variants/<id>/builds/<n>/release)."""
        return create_variant()

    @app.get("/api/assets/<aid>")
    def get_asset(aid):
        d = full_asset(aid)
        if d is None:
            d = full_variant(aid)   # 1.x ids (TNK-M2) are variant ids now
        return jsonify(d) if d else err("not found", 404)

    @app.route("/api/assets/<aid>", methods=["PUT", "PATCH"])
    def update_asset(aid):
        if db().execute("SELECT 1 FROM assets WHERE id=?", (aid,)).fetchone():
            body = request.get_json(silent=True)
            if not isinstance(body, dict):
                return err("JSON object body required")
            sets, vals = [], []
            for f in ("name", "game", "notes"):
                if f in body:
                    sets.append(f"{f}=?"); vals.append(body[f])
            if "meta" in body and isinstance(body["meta"], dict):
                sets.append("meta=?"); vals.append(json.dumps(body["meta"]))
            if sets:
                db().execute(f"UPDATE assets SET {', '.join(sets)} WHERE id=?", vals + [aid])
            return jsonify(full_asset(aid))
        return update_variant(aid)

    @app.delete("/api/assets/<aid>")
    def delete_asset(aid):
        con = db()
        a = con.execute("SELECT * FROM assets WHERE id=?", (aid,)).fetchone()
        if not a:
            return delete_variant(aid)   # 1.x: DELETE /api/assets/<id> deleted the design
        delete_owner_files("asset", aid)
        con.execute("DELETE FROM assets WHERE id=?", (aid,))
        refresh_variant_status(a["variant_id"])
        return jsonify(ok=True, unreleased=True)

    @app.put("/api/assets/<aid>/files/<kind>/<path:name>")
    def asset_put(aid, kind, name):
        if db().execute("SELECT 1 FROM assets WHERE id=?", (aid,)).fetchone():
            return put_to("asset", aid, kind, name)
        return variant_put(aid, kind, name)

    @app.post("/api/assets/<aid>/files")
    def asset_post(aid):
        if db().execute("SELECT 1 FROM assets WHERE id=?", (aid,)).fetchone():
            return upload_to("asset", aid)
        return variant_upload(aid)

    @app.post("/api/assets/<aid>/rating")
    def asset_rating(aid):
        return set_rating(aid)

    @app.post("/api/assets/<aid>/feedback")
    def asset_feedback(aid):
        return add_feedback(aid)

    @app.get("/api/stage-outputs")
    def list_stage_outputs():
        """?stage=<id>&status=<s>&variant=<id>: every output of a stage with its variant and build (what the Pipeline tab links to)."""
        con = db()
        where, args = [], []
        for key, col in (("stage", "so.stage"), ("status", "so.status"), ("variant", "b.variant_id")):
            if request.args.get(key):
                where.append(f"{col}=?")
                args.append(request.args[key])
        B = bulk()
        items = []
        for r in con.execute(f"""SELECT so.*, b.n build_n, b.variant_id, v.entity, e.name entity_name FROM stage_outputs so JOIN builds b ON b.id=so.build_id
                                 JOIN variants v ON v.id=b.variant_id LEFT JOIN entities e ON e.code=v.entity
                                 {'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY b.variant_id, b.n""", args):
            d = {k: r[k] for k in ("id", "stage", "status", "summary", "note", "variant_id", "entity", "entity_name")}
            d["build"] = r["build_n"]
            d["gate"] = jl(r["gate"], {})
            t = con.execute("SELECT id FROM files WHERE owner_type='stage' AND owner_id=? AND mime LIKE 'image/%' ORDER BY sort, id LIMIT 1", (str(r["id"]),)).fetchone()
            d["thumb"] = f"/thumb/{t['id']}" if t else None
            items.append(d)
        return jsonify(total=len(items), items=items, counts=stage_counts())

    # ------------------------------------------------------------- file serving
    @app.get("/files/<t>/<oid>/<kind>/<path:name>")
    def serve_file(t, oid, kind, name):
        if t not in URL_OWNER:
            abort(404)
        base = os.path.join(data_dir, FILE_DIR, URL_OWNER[t], oid, kind)
        return send_from_directory(base, name, conditional=True, max_age=3600)

    def board_dir(slug):
        return os.path.join(data_dir, "collections", slug)

    @app.get("/files/_b/<slug>/<path:path>")
    @app.get("/files/_c/<slug>/<path:path>")
    def serve_board_file(slug, path):
        return send_from_directory(board_dir(slug), path, conditional=True, max_age=300)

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
        return thumb_response(file_path(data_dir, r["owner_type"], r["owner_id"], r["kind"], r["name"]), f"f{fid}_{int(r['created_at'])}", request.args.get("w", 320))

    @app.get("/thumb/c/<int:pid>")
    def cthumb(pid):
        r = db().execute("SELECT * FROM board_pictures WHERE id=?", (pid,)).fetchone()
        if not r:
            abort(404)
        return thumb_response(os.path.join(board_dir(r["slug"]), r["path"]), f"c{pid}_{int(r['created_at'])}", request.args.get("w", 320))

    # ------------------------------------------------------------------- boards
    def board_row(r):
        d = {k: r[k] for k in r.keys()}
        d["meta"] = jl(d.get("meta"), {})
        if d.get("site_index"):
            d["site_url"] = f"/files/_b/{d['slug']}/{d['site_index']}"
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
        base = re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-")[:60] or "board"
        slug, n = base, 2
        while db().execute("SELECT 1 FROM boards WHERE slug=?", (slug,)).fetchone():
            slug, n = f"{base}-{n}", n + 1
        return slug

    def add_variants(slug, ids):
        con = db()
        pos = con.execute("SELECT COALESCE(MAX(position),-1)+1 FROM board_variants WHERE slug=?", (slug,)).fetchone()[0]
        missing = []
        for i in ids:
            if not need_variant(i):
                missing.append(i)
                continue
            con.execute("INSERT OR IGNORE INTO board_variants(slug,variant_id,position) VALUES(?,?,?)", (slug, i, pos))
            pos += 1
        return missing

    def apply_board(slug, body):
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
        con.execute(f"UPDATE boards SET {', '.join(sets)} WHERE slug=?", vals + [slug])
        ids = body.get("variants", body.get("assets"))
        if ids is not None:  # replace membership
            con.execute("DELETE FROM board_variants WHERE slug=?", (slug,))
            add_variants(slug, ids)
        return None

    @app.post("/api/boards")
    @app.post("/api/collections")
    def create_board():
        """Create a board without choosing a slug: {title, description, generator, game, source, date, variants}; the slug is made from the title."""
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not str(body.get("title") or "").strip():
            return err("title required")
        slug = slugify(body["title"])
        body = {**body, "title": str(body["title"]).strip()}
        body.setdefault("date", now())
        con = db()
        con.execute("INSERT INTO boards(slug,created_at,updated_at) VALUES(?,?,?)", (slug, now(), now()))
        bad = apply_board(slug, body)
        if bad:
            con.rollback()
            return bad
        out = get_board(slug).get_json()
        out["slug"] = slug
        r = jsonify(out)
        r.status_code = 201
        return r

    @app.get("/api/boards")
    @app.get("/api/collections")
    def list_boards():
        con = db()
        B = bulk()
        out = []
        for r in con.execute("SELECT * FROM boards ORDER BY COALESCE(date,0) DESC, title"):
            d = board_row(r)
            ids = [x["variant_id"] for x in con.execute("SELECT variant_id FROM board_variants WHERE slug=? ORDER BY position", (r["slug"],))]
            d["variant_count"] = d["asset_count"] = len(ids)
            d["picture_count"] = con.execute("SELECT COUNT(*) FROM board_pictures WHERE slug=? AND kind!='download'", (r["slug"],)).fetchone()[0]
            first = con.execute("SELECT id FROM board_pictures WHERE slug=? AND kind='picture' ORDER BY position,id LIMIT 1", (r["slug"],)).fetchone()
            cov = f"/thumb/c/{first['id']}" if first else None
            if not cov:
                for i in ids:
                    if i in B["concept"]:
                        cov = f"/thumb/{B['concept'][i]}"
                        break
            d["cover"] = cov
            out.append(d)
        return jsonify(items=out)

    @app.get("/api/boards/<slug>")
    @app.get("/api/collections/<slug>")
    def get_board(slug):
        con = db()
        r = con.execute("SELECT * FROM boards WHERE slug=?", (slug,)).fetchone()
        if not r:
            return err("not found", 404)
        d = board_row(r)
        B = bulk()
        ids = [x["variant_id"] for x in con.execute("SELECT variant_id FROM board_variants WHERE slug=? ORDER BY position, variant_id", (slug,))]
        rows = {x["id"]: x for x in con.execute(VARIANT_SQL + " WHERE v.id IN (%s)" % ",".join("?" * len(ids)), ids)} if ids else {}
        d["variants"] = d["assets"] = [variant_item(rows[i], B) for i in ids if i in rows]
        pics = []
        for p in con.execute("SELECT * FROM board_pictures WHERE slug=? ORDER BY position, id", (slug,)):
            pd = {k: p[k] for k in p.keys()}
            pd["url"] = f"/files/_b/{slug}/{p['path']}"
            pd["thumb"] = f"/thumb/c/{p['id']}" if (p["mime"] or "").startswith("image/") else None
            pd["assets"] = pd["variants"] = [x["variant_id"] for x in con.execute("SELECT variant_id FROM picture_variants WHERE picture_id=?", (p["id"],))]
            pics.append(pd)
        d["pictures"] = pics
        return jsonify(d)

    @app.route("/api/boards/<slug>", methods=["PUT", "PATCH"])
    @app.route("/api/collections/<slug>", methods=["PUT", "PATCH"])
    def put_board(slug):
        if not ID_RE.match(slug):
            return err("slug must match " + ID_RE.pattern)
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return err("JSON object body required")
        con = db()
        if not con.execute("SELECT 1 FROM boards WHERE slug=?", (slug,)).fetchone():
            con.execute("INSERT INTO boards(slug,created_at,updated_at,date) VALUES(?,?,?,?)", (slug, now(), now(), now()))
        bad = apply_board(slug, body)
        if bad:
            con.rollback()
            return bad
        return get_board(slug)

    @app.post("/api/boards/<slug>/variants")
    @app.post("/api/boards/<slug>/assets")
    @app.post("/api/collections/<slug>/assets")
    def board_add(slug):
        if not db().execute("SELECT 1 FROM boards WHERE slug=?", (slug,)).fetchone():
            return err("board not found", 404)
        ids = (request.get_json(silent=True) or {}).get("ids") or []
        return jsonify(ok=True, missing=add_variants(slug, ids))

    @app.delete("/api/boards/<slug>/variants/<vid>")
    @app.delete("/api/boards/<slug>/assets/<vid>")
    @app.delete("/api/collections/<slug>/assets/<vid>")
    def board_remove(slug, vid):
        db().execute("DELETE FROM board_variants WHERE slug=? AND variant_id=?", (slug, vid))
        return jsonify(ok=True)

    @app.delete("/api/boards/<slug>")
    @app.delete("/api/collections/<slug>")
    def delete_board(slug):
        db().execute("DELETE FROM boards WHERE slug=?", (slug,))
        shutil.rmtree(board_dir(slug), ignore_errors=True)
        return jsonify(ok=True)

    @app.put("/api/boards/<slug>/files/<path:path>")
    @app.put("/api/collections/<slug>/files/<path:path>")
    def board_put_file(slug, path):
        """Upload a board file. ?picture=1 registers it as a picture (caption=, variants=A,B,C, position=)
        ?kind=download registers a non-picture download. Without these it is just a file of the board's static site (demo pages)."""
        if not db().execute("SELECT 1 FROM boards WHERE slug=?", (slug,)).fetchone():
            return err("board not found", 404)
        rel = safe_rel(path)
        if not rel:
            return err("bad path")
        dest = os.path.join(board_dir(slug), rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        data = request.get_data()
        if not data:
            return err("empty body")
        with open(dest, "wb") as fh:
            fh.write(data)
        mime = request.mimetype if request.mimetype != "application/octet-stream" else (mimetypes.guess_type(rel)[0] or "application/octet-stream")
        out = {"path": rel, "url": f"/files/_b/{slug}/{rel}", "size": len(data)}
        kind = request.args.get("kind") or ("picture" if request.args.get("picture") == "1" else None)
        if kind:
            w, h = probe(dest, mime)
            con = db()
            old = con.execute("SELECT id FROM board_pictures WHERE slug=? AND path=?", (slug, rel)).fetchone()
            pos = int(request.args.get("position", 0) or 0)
            if old:
                con.execute("UPDATE board_pictures SET caption=?,kind=?,mime=?,size=?,width=?,height=?,position=?,created_at=? WHERE id=?",
                            (request.args.get("caption"), kind, mime, len(data), w, h, pos, now(), old["id"]))
                pid = old["id"]
            else:
                pid = con.execute("INSERT INTO board_pictures(slug,path,caption,kind,mime,size,width,height,position,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                                  (slug, rel, request.args.get("caption"), kind, mime, len(data), w, h, pos, now())).lastrowid
            con.execute("DELETE FROM picture_variants WHERE picture_id=?", (pid,))
            for a in [x for x in (request.args.get("variants") or request.args.get("assets") or "").split(",") if x]:
                if need_variant(a):
                    con.execute("INSERT OR IGNORE INTO picture_variants(picture_id,variant_id) VALUES(?,?)", (pid, a))
            out["picture_id"] = pid
        return jsonify(out), 201

    @app.delete("/api/pictures/<int:pid>")
    def del_picture(pid):
        con = db()
        r = con.execute("SELECT * FROM board_pictures WHERE id=?", (pid,)).fetchone()
        if r:
            con.execute("DELETE FROM board_pictures WHERE id=?", (pid,))
            try:
                os.remove(os.path.join(board_dir(r["slug"]), r["path"]))
            except OSError:
                pass
        return jsonify(ok=True)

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
        except (FileNotFoundError, ValueError):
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
        out = {"universes": [universe_dict(r) for r in con.execute("SELECT * FROM universes ORDER BY slug")],
               "entities": [entity_dict(r) for r in con.execute("SELECT * FROM entities ORDER BY code")], "variants": [], "assets": [], "boards": [],
               "pipeline": read_pipeline()}
        for r in con.execute("SELECT id FROM variants ORDER BY id"):
            out["variants"].append(full_variant(r["id"]))
        for r in con.execute("SELECT id FROM assets ORDER BY id"):
            out["assets"].append(full_asset(r["id"]))
        for r in con.execute("SELECT slug FROM boards ORDER BY slug"):
            out["boards"].append(get_board(r["slug"]).get_json())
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
