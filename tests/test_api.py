import io, json, os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PIL import Image
from gam.app import create_app


def png(w=64, h=48, color=(200, 30, 30, 255)):
    b = io.BytesIO(); Image.new("RGBA", (w, h), color).save(b, "PNG"); return b.getvalue()


def client(token=""):
    return create_app(tempfile.mkdtemp(), token=token).test_client()


def test_asset_roundtrip():
    c = client()
    assert c.post("/api/assets", json={"id": "TNK-M2", "name": "Tank", "generator": "Z-Image-Turbo", "tags": ["a"]}).status_code == 201
    r = c.post("/api/assets", json={"id": "TNK-M2"})
    assert r.status_code == 409
    r = c.post("/api/assets?on_conflict=rename", json={"id": "TNK-M2", "name": "Other"})
    assert r.get_json()["id"] == "TNK-M2-v2" and r.get_json()["renamed_from"] == "TNK-M2"
    assert c.get("/api/assets/TNK-M2-v2").get_json()["original_code"] == "TNK-M2"
    r = c.put("/api/assets/TNK-M2/files/concept_image/c.png", data=png(), content_type="image/png")
    assert r.status_code == 201 and r.get_json()["width"] == 64
    r = c.post("/api/assets/TNK-M2/files", data={"kind": "model_image", "file": (io.BytesIO(png()), "iso.png")}, content_type="multipart/form-data")
    assert r.status_code == 201
    a = c.get("/api/assets/TNK-M2").get_json()
    assert len(a["files"]) == 2
    f = a["files"][0]
    assert c.get(f["url"]).data == png()
    t = c.get(f["thumb"])
    assert t.status_code == 200 and t.mimetype == "image/webp"
    lst = c.get("/api/assets?has=concept").get_json()
    assert lst["total"] == 1 and lst["items"][0]["concept_thumb"]


def test_rating_feedback_collections():
    c = client()
    c.post("/api/assets", json={"id": "A-1"}); c.post("/api/assets", json={"id": "A-2"})
    assert c.post("/api/assets/A-1/rating", json={"stars": 4}).get_json()["rating"]["avg"] == 4
    c.post("/api/assets/A-1/rating", json={"stars": 2, "voter": "x"})
    assert c.get("/api/assets/A-1").get_json()["rating"] == {"avg": 3.0, "count": 2}
    assert c.post("/api/assets/A-1/rating", json={"stars": 9}).status_code == 400
    c.post("/api/assets/A-1/feedback", json={"text": "darker"})
    assert c.get("/api/assets/A-1").get_json()["feedback"][0]["text"] == "darker"
    assert c.put("/api/collections/demo", json={"title": "Demo", "generator": "Z", "assets": ["A-1", "A-2"]}).status_code == 200
    r = c.put("/api/collections/demo/files/shot.png?picture=1&caption=hi&assets=A-1", data=png(), content_type="image/png")
    assert r.status_code == 201
    a = c.get("/api/assets/A-1").get_json()
    assert a["collections"][0]["slug"] == "demo" and a["pictures"][0]["caption"] == "hi"
    c.put("/api/collections/demo/files/site/index.html", data=b"<h1>x</h1>", content_type="text/html")
    assert c.get("/files/_c/demo/site/index.html").data == b"<h1>x</h1>"
    assert c.put("/api/collections/demo/files/../x", data=b"x").status_code in (400, 404)
    assert c.get("/api/collections/demo").get_json()["asset_count" if False else "assets"][0]["id"] == "A-1"
    assert c.get("/api/assets?collection=demo&min_rating=3").get_json()["total"] == 1
    c.delete("/api/assets/A-1")
    assert c.get("/api/assets/A-1").status_code == 404


def test_auth():
    c = client(token="s3cret")
    assert c.get("/api/assets").status_code == 200
    assert c.post("/api/assets", json={"id": "X"}).status_code == 401
    assert c.post("/api/assets", json={"id": "X"}, headers={"Authorization": "Bearer s3cret"}).status_code == 201
    assert c.post("/api/login", json={"token": "bad"}).status_code == 401
    c.post("/api/login", json={"token": "s3cret"})
    assert c.post("/api/assets/X/rating", json={"stars": 5}).status_code == 200  # cookie
    assert c.get("/api/session").get_json()["authed"] is True


def test_entities_and_generated_ids():
    c = client()
    # new entity from a name: code derived, id generated as <CODE>-<NNN>
    r = c.post("/api/assets", json={"entity_name": "Archery range", "category": "Building", "description": "d", "concept_prompt": "p"})
    assert r.status_code == 201 and r.get_json()["generated"] is True
    aid = r.get_json()["id"]
    a = c.get(f"/api/assets/{aid}").get_json()
    assert aid.endswith("-001") and a["entity_name"] == "Archery range" and a["category"] == "Building" and a["description"] == "d"
    # existing entity (by code, and by name in any case): category follows the entity, numbering continues, legacy ids count
    c.post("/api/assets", json={"id": "TNK-017", "entity": "TNK", "entity_name": "Tank", "category": "Vehicle"})
    r = c.post("/api/assets", json={"entity": "TNK", "category": "Wrong"}).get_json()
    assert r["id"] == "TNK-018"
    r2 = c.post("/api/assets", json={"entity_name": "tank"}).get_json()
    assert r2["id"] == "TNK-019"
    assert c.get("/api/assets/TNK-019").get_json()["category"] == "Vehicle"
    assert c.post("/api/assets", json={"description": "no entity"}).status_code == 400
    ents = {e["code"]: e for e in c.get("/api/meta").get_json()["entities"]}
    assert ents["TNK"]["count"] == 3 and ents["TNK"]["category"] == "Vehicle"
    # rename propagates, merge keeps the old code in meta and never touches ids
    c.put("/api/entities/TNK", json={"name": "Battle tank", "category": "Ground vehicle"})
    assert c.get("/api/assets/TNK-017").get_json()["entity_name"] == "Battle tank"
    c.post("/api/assets", json={"id": "TK-1", "entity": "TK", "entity_name": "Tank (old)", "category": "Vehicle"})
    r = c.post("/api/entities/TK/merge", json={"into": "TNK", "variant": "old"}).get_json()
    assert r["moved"] == 1
    a = c.get("/api/assets/TK-1").get_json()
    assert a["entity"] == "TNK" and a["entity_name"] == "Battle tank" and a["meta"]["original_entity"]["code"] == "TK" and a["variant"] == "old"
    assert c.put("/api/entities/XX", json={"name": "battle tank"}).status_code == 409


def test_feedback_status_and_collection_dates():
    c = client()
    c.post("/api/assets", json={"id": "A-1", "entity": "A", "entity_name": "Alpha"})
    f = c.post("/api/assets/A-1/feedback", json={"text": "more red", "author": "s"}).get_json()
    assert f["status"] == "open"
    assert c.get("/api/feedback?status=open").get_json()["counts"] == {"open": 1, "done": 0, "wontfix": 0}
    g = c.patch(f"/api/feedback/{f['id']}", json={"status": "done", "note": "red now"}).get_json()
    assert g["status"] == "done" and g["resolved_at"] and g["note"] == "red now"
    assert c.get("/api/feedback?status=open").get_json()["total"] == 0
    assert c.get("/api/feedback?status=done").get_json()["items"][0]["asset_id"] == "A-1"
    assert c.patch(f"/api/feedback/{f['id']}", json={"status": "bogus"}).status_code == 400
    assert c.get("/api/assets?with_feedback=open").get_json()["total"] == 0
    # collections: ISO date, create without slug, newest first
    c.put("/api/collections/old", json={"title": "Old", "date": "2026-12-10"})
    r = c.post("/api/collections", json={"title": "New Round: Flux!", "date": "2026-12-17T21:00:00Z", "assets": ["A-1"]})
    assert r.status_code == 201 and r.get_json()["slug"] == "new-round-flux" and r.get_json()["assets"][0]["id"] == "A-1"
    assert c.post("/api/collections", json={"title": "New Round: Flux!"}).get_json()["slug"] == "new-round-flux-2"
    assert [x["slug"] for x in c.get("/api/collections").get_json()["items"]][-1] == "old"
    assert c.put("/api/collections/old", json={"date": "nonsense"}).status_code == 400


def test_migration_of_an_old_database():
    """A database from the first release (no description/status/date columns, no entities table) must open and keep its data."""
    import sqlite3
    d = tempfile.mkdtemp()
    c = sqlite3.connect(os.path.join(d, "gam.sqlite"))
    c.executescript("""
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
    c.commit(); c.close()
    app = create_app(d)
    cl = app.test_client()
    assert cl.get("/api/feedback").get_json()["items"][0]["status"] == "open"
    assert cl.get("/api/meta").get_json()["entities"][0]["code"] == "SC-BARR"
    assert cl.get("/api/collections").get_json()["items"][0]["date"] is None
    create_app(d)  # second start is a no-op


def test_basic_auth_wall(monkeypatch):
    import base64
    monkeypatch.setenv("BASIC_USER", "stefan"); monkeypatch.setenv("BASIC_PASS", "pw:with:colons")
    c = create_app(tempfile.mkdtemp()).test_client()
    ok = {"Authorization": "Basic " + base64.b64encode(b"stefan:pw:with:colons").decode()}
    bad = {"Authorization": "Basic " + base64.b64encode(b"stefan:nope").decode()}
    # health stays open for the container health check, everything else needs the login
    assert c.get("/api/health").status_code == 200
    for path in ("/", "/api/assets", "/api/session", "/static/app.js", "/files/x/y/z", "/thumb/1"):
        r = c.get(path)
        assert r.status_code == 401 and "Basic" in r.headers["WWW-Authenticate"], path
    assert c.get("/api/assets", headers=bad).status_code == 401
    assert c.post("/api/assets", json={"entity_name": "Tank"}, headers=bad).status_code == 401
    assert c.get("/", headers=ok).status_code == 200
    r = c.post("/api/assets", json={"entity_name": "Tank", "category": "Vehicle"}, headers=ok)   # writes pass without an extra token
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
    assert c.get("/api/assets").status_code == 401
    assert c.get("/api/assets", headers={"Authorization": "Bearer tok"}).status_code == 200
    assert c.post("/api/assets", json={"entity_name": "Tank"}, headers={"X-GAM-Token": "tok"}).status_code == 201


def test_entities_list_has_cover_and_count():
    c = client()
    a = c.post("/api/assets", json={"entity_name": "Barracks", "category": "Building"}).get_json()["id"]
    c.post("/api/assets", json={"entity_name": "Barracks", "category": "Building"})
    c.post("/api/assets", json={"entity_name": "Tank", "category": "Vehicle"})
    c.put(f"/api/assets/{a}/files/concept_image/c.png", data=png(), content_type="image/png")
    items = {e["name"]: e for e in c.get("/api/entities").get_json()["items"]}
    assert items["Barracks"]["count"] == 2 and items["Barracks"]["cover"].startswith("/thumb/")
    assert items["Tank"]["count"] == 1 and items["Tank"]["cover"] is None
    assert c.get("/api/assets?entity=" + items["Barracks"]["code"]).get_json()["total"] == 2


def test_pipeline_api(tmp_path):
    ex = json.load(open(os.path.join(os.path.dirname(__file__), "..", "pipeline.example.json")))
    c = client()
    r = c.get("/api/pipeline")
    assert r.status_code == 404 and "hint" in r.get_json()
    assert c.get("/api/health").get_json()["features"] == ["pipeline"]
    assert c.put("/api/pipeline", json=ex).status_code == 200
    assert c.get("/api/pipeline").get_json() == ex            # round trip, loops included
    assert c.get("/api/export").get_json()["pipeline"]["title"] == ex["title"]
    # validation
    bad = [[], {"stages": []}, {"stages": [{"id": "a", "title": "A"}, {"id": "a", "title": "B"}]},
           {"stages": [{"id": "a b", "title": "A"}]}, {"stages": [{"id": "a"}]},
           {"stages": [{"id": "a", "title": "A", "status": "weird"}]},
           {"stages": [{"id": "a", "title": "A"}], "edges": [{"from": "a", "to": "zzz"}]},
           {"stages": [{"id": "a", "title": "A", "links": [{"label": "x", "url": "javascript:alert(1)"}]}]},
           {"stages": [{"id": "a", "title": "A", "inputs": "x"}]}]
    for b in bad:
        assert c.put("/api/pipeline", json=b).status_code == 400, b
    assert c.put("/api/pipeline", data="not json", content_type="application/json").status_code == 400
    assert c.get("/api/pipeline").get_json() == ex            # failed PUTs changed nothing
    assert c.delete("/api/pipeline").status_code == 200 and c.get("/api/pipeline").status_code == 404


def test_pipeline_needs_auth_and_login_wall():
    ex = {"stages": [{"id": "a", "title": "A"}]}
    c = client(token="secret")
    assert c.put("/api/pipeline", json=ex).status_code == 401
    assert c.delete("/api/pipeline").status_code == 401
    assert c.put("/api/pipeline", json=ex, headers={"Authorization": "Bearer secret"}).status_code == 200
    assert c.get("/api/pipeline").status_code == 200           # reading is open unless PROTECT_READ
    os.environ["BASIC_USER"], os.environ["BASIC_PASS"] = "u", "p"
    try:
        w = client()
    finally:
        del os.environ["BASIC_USER"], os.environ["BASIC_PASS"]
    assert w.get("/api/pipeline").status_code == 401
    import base64
    ok = {"Authorization": "Basic " + base64.b64encode(b"u:p").decode()}
    assert w.put("/api/pipeline", json=ex, headers=ok).status_code == 200
    assert w.get("/api/pipeline", headers=ok).get_json()["stages"][0]["id"] == "a"
