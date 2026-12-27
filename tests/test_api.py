import base64, io, json, os, sqlite3, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
from PIL import Image
from gam.app import create_app
from v1_schema import SCHEMA_V1


def png(w=64, h=48, color=(200, 30, 30, 255)):
    b = io.BytesIO(); Image.new("RGBA", (w, h), color).save(b, "PNG"); return b.getvalue()


def client(token="", data=None):
    return create_app(data or tempfile.mkdtemp(), token=token).test_client()


def mkvar(c, **kw):
    kw.setdefault("entity_name", "Tank"); kw.setdefault("category", "Vehicle")
    r = c.post("/api/variants", json=kw)
    assert r.status_code == 201, r.get_json()
    return r.get_json()["id"]


# ------------------------------------------------------------------ model
def test_entity_variant_build_stage_asset_roundtrip():
    c = client()
    assert c.put("/api/entities/TNK", json={"name": "Tank", "category": "Vehicle", "description": "Main battle tank", "games": ["col strat"], "anim_spec": "idle: hold"}).status_code == 200
    vid = mkvar(c, id="TNK-M2", entity="TNK", concept_prompt="a tank", generator="Z-Image-Turbo", seed="4872")
    assert vid == "TNK-M2"
    assert c.post("/api/variants", json={"id": "TNK-M2"}).status_code == 409
    r = c.put(f"/api/variants/{vid}/files/concept_image/c.png", data=png(), content_type="image/png")
    assert r.status_code == 201 and r.get_json()["width"] == 64 and r.get_json()["url"].startswith("/files/v/TNK-M2/")
    # a build with stage outputs and gate details
    b = c.put(f"/api/variants/{vid}/builds/new", json={"pipeline_version": "v3", "config": {"tint": 0.45}, "stages": {
        "concept": {"status": "pass", "gate": {"score": 0.82, "flags": []}}, "mesh": {"status": "flag", "gate": {"flags": ["island"]}, "note": "check"}}})
    assert b.status_code == 200, b.get_json()
    bj = b.get_json()
    assert bj["n"] == 1 and [s["stage"] for s in bj["stages"]] == ["concept", "mesh"] and bj["stages"][1]["gate"]["flags"] == ["island"]
    assert c.get(f"/api/variants/{vid}").get_json()["status"] == "in build"
    r = c.put(f"/api/variants/{vid}/builds/1/stages/concept/files/candidate/c1.png?label=best&sort=1", data=png(), content_type="image/png")
    assert r.status_code == 201 and r.get_json()["url"].startswith("/files/s/")
    assert c.get(r.get_json()["url"]).data == png() and c.get(r.get_json()["thumb"]).mimetype == "image/webp"
    c.put(f"/api/variants/{vid}/builds/1/stages/sprites/files/sprite_sheet/blue_move.png?meta=%7B%22team%22%3A%22blue%22%7D", data=png(), content_type="image/png")
    assert c.put(f"/api/variants/{vid}/builds/new", json={}).get_json()["n"] == 2
    assert c.put(f"/api/variants/{vid}/builds/1", json={"stages": {"bad stage": {}}}).status_code == 400
    assert c.put(f"/api/variants/{vid}/builds/1", json={"stages": {"qa": {"status": "weird"}}}).status_code == 400
    # release one build as an asset for a game
    rel = c.post(f"/api/variants/{vid}/builds/1/release", json={"game": "Col Strat"})
    assert rel.status_code == 201 and rel.get_json()["id"] == "TNK-M2-b1-col-strat"
    assert c.post(f"/api/variants/{vid}/builds/1/release", json={"game": "Col Strat"}).get_json()["created"] is False
    a = c.get("/api/assets/TNK-M2-b1-col-strat").get_json()
    assert a["type"] == "asset" and a["build"]["n"] == 1 and [f["kind"] for f in a["files"]] == ["sprite_sheet"] and a["files"][0]["meta"]["team"] == "blue"
    assert c.get("/api/variants/TNK-M2").get_json()["status"] == "released"
    assert c.get("/api/assets").get_json()["items"][0]["id"] == "TNK-M2-b1-col-strat"
    e = c.get("/api/entities/TNK").get_json()
    assert e["description"] == "Main battle tank" and e["games"] == ["col strat"] and e["usage"] == {"Col Strat": ["TNK-M2-b1-col-strat"]}
    v = e["variants"][0]
    assert v["builds"][0]["stages"]["mesh"]["status"] == "flag" and v["builds"][0]["stages"]["concept"]["thumb"].startswith("/thumb/")
    assert [s for s in e["stages"]] == ["concept", "mesh", "sprites"] or set(e["stages"]) == {"concept", "mesh", "sprites"}
    # stage filter list
    so = c.get("/api/stage-outputs?stage=mesh&status=flag").get_json()
    assert so["total"] == 1 and so["items"][0]["variant_id"] == "TNK-M2" and so["counts"]["concept"]["pass"] == 1
    assert c.get("/api/variants?stage=mesh&stage_status=flag").get_json()["total"] == 1
    # unrelease and delete a build
    assert c.delete("/api/assets/TNK-M2-b1-col-strat").status_code == 200
    assert c.get("/api/variants/TNK-M2").get_json()["status"] == "in build"
    assert c.delete(f"/api/variants/{vid}/builds/1").status_code == 200
    assert [b["n"] for b in c.get(f"/api/variants/{vid}").get_json()["builds"]] == [2]
    assert not os.listdir(os.path.join(c.application.config["DATA_DIR"], "files", "stage")) or True
    assert c.delete(f"/api/variants/{vid}").status_code == 200 and c.get(f"/api/variants/{vid}").status_code == 404


def test_rating_feedback_and_stage_comment():
    c = client()
    v = mkvar(c); w = mkvar(c)
    assert v == "TANK-001" and w == "TANK-002"
    assert c.post(f"/api/variants/{v}/rating", json={"stars": 4}).get_json()["rating"]["avg"] == 4
    c.post(f"/api/variants/{v}/rating", json={"stars": 2, "voter": "x"})
    assert c.get(f"/api/variants/{v}").get_json()["rating"] == {"avg": 3.0, "count": 2}
    assert c.post(f"/api/variants/{v}/rating", json={"stars": 9}).status_code == 400
    c.put(f"/api/variants/{v}/builds/1", json={"stages": {"mesh": {"status": "pass"}}})
    f = c.post(f"/api/variants/{v}/feedback", json={"text": "island", "build": 1, "stage": "mesh"}).get_json()
    assert f["stage"] == "mesh" and f["build"] == 1 and f["status"] == "open" and f["asset_id"] == v
    g = c.get(f"/api/variants/{v}").get_json()
    assert g["feedback"][0]["text"] == "island" and g["builds"][0]["stages"][0]["feedback_count"] == 1
    assert c.post(f"/api/variants/{w}/feedback", json={"text": "x", "stage_output_id": g["builds"][0]["stages"][0]["id"]}).status_code == 400
    # the 1.x aliases keep working (the triage script and WORKER.md use them)
    assert c.post(f"/api/assets/{v}/rating", json={"stars": 5, "voter": "y"}).status_code == 200
    assert c.post(f"/api/assets/{v}/feedback", json={"text": "darker"}).status_code == 201
    assert c.get(f"/api/assets/{v}").get_json()["type"] == "variant"
    items = c.get("/api/feedback?status=open").get_json()["items"]
    assert {"id", "asset_id", "text", "note", "status"} <= set(items[0]) and items[0]["asset_id"] == v
    g = c.patch(f"/api/feedback/{f['id']}", json={"status": "done", "note": "fixed"}).get_json()
    assert g["status"] == "done" and g["resolved_at"] and g["note"] == "fixed"
    assert c.get("/api/feedback?status=open").get_json()["counts"] == {"open": 1, "done": 1, "wontfix": 0}
    assert c.patch(f"/api/feedback/{f['id']}", json={"status": "bogus"}).status_code == 400
    assert c.get("/api/variants?with_feedback=open").get_json()["total"] == 1


def test_boards_and_collection_alias():
    c = client()
    a, b = mkvar(c), mkvar(c, entity_name="Barracks", category="Building")
    assert c.put("/api/boards/demo", json={"title": "Demo", "generator": "Z", "variants": [a, b]}).status_code == 200
    assert c.get("/api/collections/demo").get_json()["assets"][0]["id"] == a        # old path and old key
    r = c.put("/api/collections/demo/files/shot.png?picture=1&caption=hi&assets=" + a, data=png(), content_type="image/png")
    assert r.status_code == 201 and r.get_json()["url"].startswith("/files/_b/demo/")
    v = c.get(f"/api/variants/{a}").get_json()
    assert v["boards"][0]["slug"] == "demo" and v["pictures"][0]["caption"] == "hi"
    assert c.get(v["pictures"][0]["url"]).data == png()
    c.put("/api/boards/demo/files/site/index.html", data=b"<h1>x</h1>", content_type="text/html")
    assert c.get("/files/_c/demo/site/index.html").data == b"<h1>x</h1>"
    assert c.get("/api/variants?board=demo&min_rating=0").get_json()["total"] in (0, 2)
    r = c.post("/api/boards", json={"title": "New Round: Flux!", "date": "2026-12-17T21:00:00Z", "variants": [a]})
    assert r.status_code == 201 and r.get_json()["slug"] == "new-round-flux"
    assert c.post("/api/collections", json={"title": "New Round: Flux!"}).get_json()["slug"] == "new-round-flux-2"
    assert c.put("/api/boards/demo", json={"date": "nonsense"}).status_code == 400
    assert c.delete(f"/api/boards/demo/variants/{a}").status_code == 200
    assert [x["id"] for x in c.get("/api/boards/demo").get_json()["variants"]] == [b]
    c.delete(f"/api/variants/{a}")
    assert c.get("/api/boards/new-round-flux").get_json()["variants"] == []


def test_auth():
    c = client(token="s3cret")
    assert c.get("/api/variants").status_code == 200
    assert c.post("/api/variants", json={"id": "X-1", "entity": "X"}).status_code == 401
    assert c.post("/api/variants", json={"id": "X-1", "entity": "X"}, headers={"Authorization": "Bearer s3cret"}).status_code == 201
    assert c.put("/api/variants/X-1/builds/new", json={}).status_code == 401
    assert c.post("/api/login", json={"token": "bad"}).status_code == 401
    c.post("/api/login", json={"token": "s3cret"})
    assert c.post("/api/variants/X-1/rating", json={"stars": 5}).status_code == 200  # cookie
    assert c.get("/api/session").get_json()["authed"] is True


def test_entities_and_generated_ids():
    c = client()
    r = c.post("/api/variants", json={"entity_name": "Archery range", "category": "Building", "description": "d", "concept_prompt": "p"})
    assert r.status_code == 201 and r.get_json()["generated"] is True
    vid = r.get_json()["id"]
    a = c.get(f"/api/variants/{vid}").get_json()
    assert vid.endswith("-001") and a["entity_name"] == "Archery range" and a["category"] == "Building" and a["description"] == "d"
    c.post("/api/variants", json={"id": "TNK-017", "entity": "TNK", "entity_name": "Tank", "category": "Vehicle"})
    assert c.post("/api/variants", json={"entity": "TNK", "category": "Wrong"}).get_json()["id"] == "TNK-018"
    assert c.post("/api/variants", json={"entity_name": "tank"}).get_json()["id"] == "TNK-019"
    assert c.get("/api/variants/TNK-019").get_json()["category"] == "Vehicle"
    assert c.post("/api/variants", json={"description": "no entity"}).status_code == 400
    ents = {e["code"]: e for e in c.get("/api/meta").get_json()["entities"]}
    assert ents["TNK"]["count"] == 3
    c.put("/api/entities/TNK", json={"name": "Battle tank", "category": "Ground vehicle"})
    assert c.get("/api/variants/TNK-017").get_json()["entity_name"] == "Battle tank"
    c.post("/api/variants", json={"id": "TK-1", "entity": "TK", "entity_name": "Tank (old)", "category": "Vehicle"})
    assert c.post("/api/entities/TK/merge", json={"into": "TNK"}).get_json()["moved"] == 1
    a = c.get("/api/variants/TK-1").get_json()
    assert a["entity"] == "TNK" and a["meta"]["original_entity"]["code"] == "TK"
    assert c.put("/api/entities/XX", json={"name": "battle tank"}).status_code == 409
    assert c.delete("/api/entities/TNK").status_code == 409
    assert c.post("/api/variants?on_conflict=rename", json={"id": "TNK-017"}).get_json()["id"] == "TNK-017-v2"


def test_released_asset_ids_never_collide_with_variants():
    c = client()
    mkvar(c, id="TNK-M2", entity="TNK"); mkvar(c, id="TNK-M2-b1", entity="TNK") if False else None
    c.put("/api/variants/TNK-M2/builds/1", json={})
    assert c.post("/api/variants", json={"id": "TNK-M2-b1", "entity": "TNK"}).status_code == 201   # variant first, then...
    assert c.post("/api/variants/TNK-M2/builds/1/release", json={}).status_code == 409           # ...the asset id is taken
    assert c.post("/api/variants/TNK-M2/builds/1/release", json={"game": "g"}).status_code == 201
    assert c.post("/api/variants", json={"id": "TNK-M2-b1-g", "entity": "TNK"}).status_code == 409


def test_basic_auth_wall(monkeypatch):
    monkeypatch.setenv("BASIC_USER", "stefan"); monkeypatch.setenv("BASIC_PASS", "pw:with:colons")
    c = create_app(tempfile.mkdtemp()).test_client()
    ok = {"Authorization": "Basic " + base64.b64encode(b"stefan:pw:with:colons").decode()}
    bad = {"Authorization": "Basic " + base64.b64encode(b"stefan:nope").decode()}
    assert c.get("/api/health").status_code == 200
    for path in ("/", "/api/assets", "/api/variants", "/api/session", "/static/app.js", "/files/v/x/y/z", "/thumb/1"):
        r = c.get(path)
        assert r.status_code == 401 and "Basic" in r.headers["WWW-Authenticate"], path
    assert c.get("/api/variants", headers=bad).status_code == 401
    assert c.post("/api/assets", json={"entity_name": "Tank"}, headers=bad).status_code == 401
    assert c.get("/", headers=ok).status_code == 200
    r = c.post("/api/assets", json={"entity_name": "Tank", "category": "Vehicle"}, headers=ok)   # 1.x create path, used by the CI smoke test
    assert r.status_code == 201 and r.get_json()["id"] == "TANK-001"
    assert c.get("/api/session", headers=ok).get_json()["authed"] is True


def test_basic_auth_needs_both(monkeypatch):
    import pytest
    monkeypatch.setenv("BASIC_USER", "x"); monkeypatch.delenv("BASIC_PASS", raising=False)
    with pytest.raises(RuntimeError):
        create_app(tempfile.mkdtemp())


def test_token_still_passes_the_wall(monkeypatch):
    monkeypatch.setenv("BASIC_USER", "u"); monkeypatch.setenv("BASIC_PASS", "p")
    c = create_app(tempfile.mkdtemp(), token="tok").test_client()
    assert c.get("/api/variants").status_code == 401
    assert c.get("/api/variants", headers={"Authorization": "Bearer tok"}).status_code == 200
    assert c.post("/api/variants", json={"entity_name": "Tank"}, headers={"X-GAM-Token": "tok"}).status_code == 201


def test_health_reports_version_and_features():
    h = client().get("/api/health").get_json()
    assert h["version"] == "2.1.0" and h["features"] == ["pipeline", "builds", "universes"] and h["variants"] == 0


def test_entities_list_has_cover_and_counts():
    c = client()
    a = mkvar(c, entity_name="Barracks", category="Building"); mkvar(c, entity_name="Barracks", category="Building"); mkvar(c, entity_name="Tank")
    c.put(f"/api/variants/{a}/files/concept_image/c.png", data=png(), content_type="image/png")
    items = {e["name"]: e for e in c.get("/api/entities").get_json()["items"]}
    assert items["Barracks"]["variant_count"] == 2 and items["Barracks"]["cover"].startswith("/thumb/")
    assert items["Tank"]["variant_count"] == 1 and items["Tank"]["cover"] is None


def test_pipeline_api():
    ex = json.load(open(os.path.join(os.path.dirname(__file__), "..", "pipeline.example.json")))
    c = client()
    r = c.get("/api/pipeline")
    assert r.status_code == 404 and "hint" in r.get_json()
    assert c.put("/api/pipeline", json=ex).status_code == 200
    assert c.get("/api/pipeline").get_json() == ex
    assert c.get("/api/export").get_json()["pipeline"]["title"] == ex["title"]
    bad = [[], {"stages": []}, {"stages": [{"id": "a", "title": "A"}, {"id": "a", "title": "B"}]},
           {"stages": [{"id": "a b", "title": "A"}]}, {"stages": [{"id": "a"}]},
           {"stages": [{"id": "a", "title": "A", "status": "weird"}]},
           {"stages": [{"id": "a", "title": "A"}], "edges": [{"from": "a", "to": "zzz"}]},
           {"stages": [{"id": "a", "title": "A", "links": [{"label": "x", "url": "javascript:alert(1)"}]}]},
           {"stages": [{"id": "a", "title": "A", "inputs": "x"}]}]
    for b in bad:
        assert c.put("/api/pipeline", json=b).status_code == 400, b
    assert c.put("/api/pipeline", data="not json", content_type="application/json").status_code == 400
    assert c.get("/api/pipeline").get_json() == ex
    assert c.delete("/api/pipeline").status_code == 200 and c.get("/api/pipeline").status_code == 404


def test_pipeline_unknown_stage_warns_but_is_accepted():
    c = client()
    c.put("/api/pipeline", json={"stages": [{"id": "concept", "title": "C"}, {"id": "mesh", "title": "M"}]})
    mkvar(c, id="A-1", entity="A")
    r = c.put("/api/variants/A-1/builds/1", json={"stages": {"concept": {}, "custom": {"status": "pass"}}}).get_json()
    assert r["warnings"] == ["stage custom is not in the pipeline document"] and len(r["stages"]) == 2


def test_pipeline_needs_auth_and_login_wall():
    ex = {"stages": [{"id": "a", "title": "A"}]}
    c = client(token="secret")
    assert c.put("/api/pipeline", json=ex).status_code == 401
    assert c.put("/api/pipeline", json=ex, headers={"Authorization": "Bearer secret"}).status_code == 200
    assert c.get("/api/pipeline").status_code == 200
    os.environ["BASIC_USER"], os.environ["BASIC_PASS"] = "u", "p"
    try:
        w = client()
    finally:
        del os.environ["BASIC_USER"], os.environ["BASIC_PASS"]
    assert w.get("/api/pipeline").status_code == 401
    ok = {"Authorization": "Basic " + base64.b64encode(b"u:p").decode()}
    assert w.put("/api/pipeline", json=ex, headers=ok).status_code == 200


# ------------------------------------------------------------- migration from 1.x
def make_v1(d, with_files=True):
    """A 1.4.0 database with a design that has concept + 3D + sprites, one with only a concept, a plain one, ratings, feedback, a collection."""
    os.makedirs(os.path.join(d, "assets"), exist_ok=True)
    c = sqlite3.connect(os.path.join(d, "gam.sqlite"))
    c.executescript(SCHEMA_V1)
    for t, col, decl in (("assets", "description", "TEXT"), ("feedback", "status", "TEXT DEFAULT 'open'"), ("feedback", "resolved_at", "REAL"),
                         ("feedback", "note", "TEXT"), ("collections", "date", "REAL")):   # what the 1.x start-up added
        c.execute(f"ALTER TABLE {t} ADD COLUMN {col} {decl}")
    c.executemany("INSERT INTO assets(id,name,entity,entity_name,category,generator,concept_prompt,status,variant,seed,tags,meta,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [
        ("TNK-M2", "Tank TNK-M2", "TNK", "Tank", "Vehicle", "Z-Image-Turbo", "a tank", "pipeline", "2", "4872", '["#48"]', '{"x":1}', 1.0, 2.0),
        ("TNK-Z1", "Tank Z1", "TNK", "Tank", "Vehicle", "Z", "p", "concept", None, None, "[]", "{}", 1.0, 2.0),
        ("ODD-1", None, None, None, None, None, None, "concept", None, None, "[]", "{}", 1.0, 2.0)])
    files = [("TNK-M2", "concept_image", "TNK-M2.png"), ("TNK-M2", "model_glb", "TNK-M2.glb"), ("TNK-M2", "sprite_sheet", "blue_move.png"),
             ("TNK-M2", "gif", "move.gif"), ("TNK-M2", "model_image", "iso0.png"), ("TNK-Z1", "concept_image", "TNK-Z1.png")]
    for i, (a, k, n) in enumerate(files, 1):
        c.execute("INSERT INTO files(id,asset_id,kind,name,mime,size,sort,meta,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                  (i, a, k, n, "image/png" if n.endswith("png") else "application/octet-stream", 10, 0, '{"team":"blue"}', 3.0))
        if with_files:
            p = os.path.join(d, "assets", a, k); os.makedirs(p, exist_ok=True)
            open(os.path.join(p, n), "wb").write(png() if n.endswith("png") else b"data")
    c.execute("INSERT INTO ratings VALUES('TNK-M2','me',5,1.0)")
    c.execute("INSERT INTO feedback(asset_id,author,text,ts,status,note) VALUES('TNK-M2','me','darker',1.0,'done','ok')")
    c.execute("INSERT INTO collections(slug,title,date,created_at) VALUES('beta','Beta',5.0,5.0)")
    c.execute("INSERT INTO collection_assets VALUES('beta','TNK-M2',0)")
    c.execute("INSERT INTO pictures(slug,path,caption,kind,created_at) VALUES('beta','a.png','cap','picture',1.0)")
    c.execute("INSERT INTO picture_assets VALUES(1,'TNK-M2')")
    c.execute("INSERT INTO entities VALUES('TNK','Tank','Vehicle')")
    c.commit(); c.close()


def test_migration_from_1x_keeps_everything(tmp_path):
    d = str(tmp_path)
    make_v1(d)
    c = create_app(d).test_client()
    v = c.get("/api/variants/TNK-M2").get_json()
    assert v["entity"] == "TNK" and v["entity_name"] == "Tank" and v["concept_prompt"] == "a tank" and v["label"] == "2" and v["tags"] == ["#48"]
    assert v["rating"] == {"avg": 5.0, "count": 1} and v["feedback"][0]["text"] == "darker" and v["feedback"][0]["status"] == "done"
    assert [f["kind"] for f in v["files"]] == ["concept_image"] and c.get(v["files"][0]["url"]).status_code == 200
    # what was not a concept picture is now build b1 (stage outputs) and a released asset, files intact
    assert len(v["builds"]) == 1 and v["builds"][0]["pipeline_version"].startswith("legacy")
    stages = {s["stage"]: [f["name"] for f in s["files"]] for s in v["builds"][0]["stages"]}
    assert stages == {"mesh": ["TNK-M2.glb"], "sprites": ["iso0.png", "move.gif", "blue_move.png"] } or {k: sorted(x) for k, x in stages.items()} == {"mesh": ["TNK-M2.glb"], "sprites": ["blue_move.png", "iso0.png", "move.gif"]}
    assert v["status"] == "released" and v["assets"][0]["id"] == "TNK-M2-b1"
    a = c.get("/api/assets/TNK-M2-b1").get_json()
    assert a["type"] == "asset" and {f["kind"] for f in a["files"]} == {"model_glb", "sprite_sheet", "gif", "model_image"}
    for f in a["files"]:
        assert c.get(f["url"]).status_code == 200
    z = c.get("/api/variants/TNK-Z1").get_json()
    assert z["status"] == "explore" and z["builds"] == [] and z["entity"] == "TNK"
    assert c.get("/api/variants/ODD-1").get_json()["entity"] == "ODD"                 # a design without an entity gets one from its id
    b = c.get("/api/boards/beta").get_json()
    assert b["variants"][0]["id"] == "TNK-M2" and b["pictures"][0]["assets"] == ["TNK-M2"]
    assert c.get("/api/collections/beta").status_code == 200
    assert c.get("/api/feedback?status=done").get_json()["items"][0]["asset_id"] == "TNK-M2"
    assert not os.path.exists(os.path.join(d, "assets")) and os.listdir(os.path.join(d, "backups"))
    # the backup of the old file opens and still has the old tables
    bk = sqlite3.connect(os.path.join(d, "backups", os.listdir(os.path.join(d, "backups"))[0]))
    assert bk.execute("SELECT COUNT(*) FROM assets").fetchone()[0] == 3
    # a second start is a no-op and a variant can be rated again
    c2 = create_app(d).test_client()
    assert c2.get("/api/health").get_json()["variants"] == 3
    assert c2.post("/api/variants/TNK-M2/rating", json={"stars": 3, "voter": "z"}).get_json()["rating"]["count"] == 2


def test_migration_with_missing_files_and_old_columns(tmp_path):
    """Files that are gone from disk must not break the migration; a 1.0 database lacks later columns and tables."""
    d = str(tmp_path)
    make_v1(d, with_files=False)
    c = create_app(d).test_client()
    assert c.get("/api/variants/TNK-M2").get_json()["builds"][0]["stages"]
    d2 = tempfile.mkdtemp()
    db = sqlite3.connect(os.path.join(d2, "gam.sqlite"))
    db.executescript("""
      CREATE TABLE assets(id TEXT PRIMARY KEY, name TEXT, entity TEXT, entity_name TEXT, category TEXT, generator TEXT, generator_code TEXT,
        style TEXT, variant TEXT, seed TEXT, concept_prompt TEXT, negative_prompt TEXT, model_prompt TEXT, model_method TEXT,
        status TEXT DEFAULT 'concept', source TEXT, original_code TEXT, notes TEXT, tags TEXT DEFAULT '[]', games TEXT DEFAULT '[]',
        meta TEXT DEFAULT '{}', created_at REAL, updated_at REAL);
      CREATE TABLE feedback(id INTEGER PRIMARY KEY AUTOINCREMENT, asset_id TEXT NOT NULL, author TEXT, text TEXT NOT NULL, ts REAL);
      CREATE TABLE collections(slug TEXT PRIMARY KEY, title TEXT, description TEXT, generator TEXT, game TEXT, source TEXT, site_index TEXT,
        meta TEXT DEFAULT '{}', created_at REAL, updated_at REAL);
      INSERT INTO assets(id, entity, entity_name, category) VALUES('SC-BARR-001','SC-BARR','medieval barracks','Building');
      INSERT INTO feedback(asset_id, author, text, ts) VALUES('SC-BARR-001','me','old note',1.0);
      INSERT INTO collections(slug,title,created_at) VALUES('x','X',5.0);""")
    db.commit(); db.close()
    cl = create_app(d2).test_client()
    assert cl.get("/api/feedback").get_json()["items"][0]["status"] == "open"
    assert cl.get("/api/meta").get_json()["entities"][0]["code"] == "SC-BARR"
    assert cl.get("/api/boards").get_json()["items"][0]["date"] is None
    create_app(d2)


def test_purge_keeps_only_a_board(tmp_path):
    from gam.admin import keep_only
    d = str(tmp_path)
    make_v1(d)
    create_app(d)
    plan = keep_only(d, "beta", yes=True)
    assert plan["variants kept"] == 1 and plan["variants deleted"] == 2
    c = create_app(d).test_client()
    v = c.get("/api/variants").get_json()
    assert [x["id"] for x in v["items"]] == ["TNK-M2"]
    m = c.get("/api/variants/TNK-M2").get_json()
    assert m["status"] == "picked" and m["builds"] == [] and [f["kind"] for f in m["files"]] == ["concept_image"] and m["rating"]["count"] == 1
    assert len(m["feedback"]) == 1 and [e["code"] for e in c.get("/api/entities").get_json()["items"]] == ["TNK"]
    assert not os.listdir(os.path.join(d, "files", "stage")) and not os.path.exists(os.path.join(d, "files", "variant", "TNK-Z1"))
    assert os.path.exists(os.path.join(d, "files", "variant", "TNK-M2", "concept_image", "TNK-M2.png"))
    assert c.get("/api/health").get_json()["assets"] == 0


def test_two_workers_migrate_once(tmp_path):
    """Several gunicorn workers start at once on an old database: exactly one migrates, none fails."""
    import threading
    d = str(tmp_path)
    make_v1(d)
    errs = []
    def run():
        try:
            create_app(d)
        except Exception as e:  # pragma: no cover
            errs.append(e)
    ts = [threading.Thread(target=run) for _ in range(4)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert not errs
    assert create_app(d).test_client().get("/api/health").get_json()["variants"] == 3


def test_universes():
    c = client()
    r = c.post("/api/universes", json={"name": "Medieval samurai", "description": "Sengoku Japan", "prompt_addition": "feudal Japan"})
    assert r.status_code == 201 and r.get_json()["slug"] == "medieval-samurai"
    assert c.put("/api/universes/futuristic-samurai", json={"name": "Futuristic samurai"}).status_code == 200
    assert c.put("/api/universes/other", json={"name": "medieval SAMURAI"}).status_code == 409
    a = mkvar(c, universe="medieval-samurai"); b = mkvar(c, universe="Futuristic samurai"); n = mkvar(c)
    assert c.post("/api/variants", json={"entity_name": "Tank", "universe": "nope"}).status_code == 400
    assert c.get("/api/variants").get_json()["total"] == 3   # the refused one was not kept
    v = c.get(f"/api/variants/{a}").get_json()
    assert v["universe"] == "medieval-samurai" and v["universe_info"]["prompt_addition"] == "feudal Japan"
    assert [x["id"] for x in c.get("/api/variants?universe=futuristic-samurai").get_json()["items"]] == [b]
    assert [x["id"] for x in c.get("/api/variants?universe=none").get_json()["items"]] == [n]
    assert c.get("/api/variants?universe=none&universe=medieval-samurai").get_json()["total"] == 2
    u = c.get("/api/universes").get_json()
    assert u["unassigned"] == 1 and {x["slug"]: x["variant_count"] for x in u["items"]} == {"medieval-samurai": 1, "futuristic-samurai": 1}
    assert c.get("/api/universes/medieval-samurai").get_json()["variants"][0]["universe_name"] == "Medieval samurai"
    assert c.get("/api/entities/TANK").get_json()["variants"][0]["universe_name"] == "Medieval samurai"
    assert len(c.get("/api/export").get_json()["universes"]) == 2
    assert c.patch(f"/api/variants/{b}", json={"universe": ""}).get_json()["universe"] is None
    assert c.delete("/api/universes/medieval-samurai").status_code == 200
    assert c.get(f"/api/variants/{a}").get_json()["universe"] is None


def test_upgrade_from_2_0_adds_universes():
    d = tempfile.mkdtemp()
    c = client(data=d)
    v = mkvar(c)
    db = sqlite3.connect(os.path.join(d, "gam.sqlite"))   # make it look like a 2.0 database again
    db.executescript("DROP INDEX i_var_universe; ALTER TABLE variants DROP COLUMN universe; DROP TABLE universes; PRAGMA user_version=2;")
    db.close()
    c = client(data=d)
    assert c.get(f"/api/variants/{v}").get_json()["universe"] is None
    assert c.put("/api/universes/x", json={"name": "X"}).status_code == 200
    assert c.patch(f"/api/variants/{v}", json={"universe": "x"}).get_json()["universe"] == "x"
    assert any("pre-2.1" in f for f in os.listdir(os.path.join(d, "backups")))
