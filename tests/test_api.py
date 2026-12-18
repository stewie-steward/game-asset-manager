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
