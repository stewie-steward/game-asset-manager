#!/usr/bin/env python3
"""Upload to a Game Asset Manager server using only its HTTP API (stdlib only).

  gam_client.py --url http://host:8850 [--token T] ping
  gam_client.py --url ... build put manifest.json [--workers 6] [--resume]   one pipeline run of a variant: build + stage outputs + files
  gam_client.py --url ... entity put CODE entity.json                         name, category, description, role, games, anim_spec of an entity
  gam_client.py --url ... universe put SLUG universe.json                     name, description, prompt_addition (variants take "universe": SLUG)
  gam_client.py --url ... import manifest.json [--on-conflict update|skip|rename|error] [--workers 6] [--resume]   variants and boards in bulk
  gam_client.py --url ... pipeline put pipeline.json | pipeline get [out.json]   the diagram and docs of the Pipeline tab (schema: README)

If the server has the basic auth login wall: --user NAME --password PW (or BASIC_USER / BASIC_PASS).
The token can also come from the TOKEN environment variable or a file given with --token-file.

Build manifest (JSON), paths are local files, relative to the manifest's folder (or absolute):
{
  "variant": "TNK-M2",                                   (created when it does not exist: add "entity", "entity_name", "category", "concept_prompt", ... and a concept picture below)
  "build": "new",                                        ("new" = next free number, or 1, 2, ... to update that build in place)
  "pipeline_version": "v3", "status": "done", "summary": "...", "config": {"team_tint": 0.45},
  "concept": {"path": "concept.png"},                    (optional: uploads the variant's concept picture when it has none)
  "stages": {                                            (keys are the stage ids of the Pipeline tab; unknown ids are accepted with a warning)
    "concept": {"status": "pass|flag|fail|pending|skipped", "summary": "...", "note": "...", "gate": {"flags": ["..."], "score": 0.9},
                "files": [{"kind": "candidate", "path": "r0/a.png", "name": "optional upload name", "label": "...", "sort": 0, "meta": {"score": 0.8}}]}
  },
  "release": {"game": "Col Strat"}                       (optional: release the build as an asset for that game)
}
File kinds are free words (a-z, 0-9, _): concept_image, candidate, sheet_view, model_image, model_glb, sprite_sheet (meta team/clip/frame/frames/facings makes the
player work), sprite_atlas, gif, ingame, contact, ...

Import manifest (variants and boards in bulk):
{
  "variants": [{"id": "TNK-M2", "entity": "TNK", "entity_name": "Tank", "category": "Vehicle", "description": "...", "generator": "...", "style": "...",
                "concept_prompt": "...", "seed": "4872", "status": "explore|picked|in build|released|rejected", "tags": [], "meta": {},
                "files": [{"kind": "concept_image", "path": "img/TNK-M2.png", "label": "..."}]}],
  "boards": [{"slug": "run-1", "title": "...", "description": "...", "generator": "...", "game": "...", "date": "2026-12-11T06:30", "variants": ["TNK-M2"],
              "pictures": [{"path": "shots/a.png", "caption": "...", "variants": ["TNK-M2"], "position": 0, "kind": "picture|download"}],
              "site": {"dir": "demo/col", "index": "index.html"}}]
}
("assets" and "collections" are accepted as the old names of "variants" and "boards".)
Id conflicts: --on-conflict error (default, reports 409), update, skip, or rename (server picks <id>-v2 and keeps original_code).
"""
import argparse
import base64
import json
import mimetypes
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor


class Client:
    def __init__(self, url, token="", basic=""):
        self.url = url.rstrip("/")
        self.token = token
        self.basic = basic   # "user:password" for the basic auth login wall (BASIC_USER / BASIC_PASS on the server)

    def req(self, method, path, body=None, ctype=None, retries=3):
        data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
        if isinstance(body, (dict, list)):
            ctype = "application/json"
        for attempt in range(retries):
            r = urllib.request.Request(self.url + path, data=data, method=method)
            if ctype:
                r.add_header("Content-Type", ctype)
            if self.basic:
                r.add_header("Authorization", "Basic " + base64.b64encode(self.basic.encode()).decode())
            elif self.token:
                r.add_header("Authorization", "Bearer " + self.token)
            try:
                with urllib.request.urlopen(r, timeout=300) as resp:
                    t = resp.read()
                    return resp.status, (json.loads(t) if t else {})
            except urllib.error.HTTPError as e:
                t = e.read()
                try:
                    return e.code, json.loads(t)
                except Exception:
                    return e.code, {"error": t.decode("utf8", "replace")}
            except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
                if attempt == retries - 1:
                    raise
        raise RuntimeError("unreachable")

    def put_file(self, path, local, ctype=None):
        with open(local, "rb") as fh:
            data = fh.read()
        ctype = ctype or mimetypes.guess_type(local)[0] or "application/octet-stream"
        return self.req("PUT", path, data, ctype)


def q(s):
    return urllib.parse.quote(str(s), safe="")


def existing_files(c, aid):
    st, r = c.req("GET", "/api/variants/" + q(aid))
    return {(f["kind"], f["name"]) for f in r.get("files", [])} if st == 200 else set()


def do_import(c, manifest_path, on_conflict, workers, resume=False):
    base = os.path.dirname(os.path.abspath(manifest_path))
    m = json.load(open(manifest_path))
    renamed = {}
    ok = bad = 0
    jobs = []
    for a in m.get("variants", m.get("assets", [])):
        fields = {k: v for k, v in a.items() if k != "files"}
        st, r = c.req("POST", "/api/variants?on_conflict=" + on_conflict, fields)
        if st not in (200, 201):
            print(f"asset {a['id']}: HTTP {st} {r.get('error')}", file=sys.stderr)
            bad += 1
            continue
        aid = r["id"]
        if aid != a["id"]:
            renamed[a["id"]] = aid
            print(f"asset {a['id']} exists, stored as {aid}")
        if r.get("skipped"):
            continue
        ok += 1
        have = existing_files(c, aid) if resume else set()
        for f in a.get("files", []):
            nm = f.get("name") or os.path.basename(f["path"])
            if (f["kind"], nm) not in have:
                jobs.append((aid, f))

    def up(job):
        aid, f = job
        local = f["path"] if os.path.isabs(f["path"]) else os.path.join(base, f["path"])
        name = f.get("name") or os.path.basename(local)
        qs = {"sort": f.get("sort", 0)}
        if f.get("label"):
            qs["label"] = f["label"]
        if f.get("meta"):
            qs["meta"] = json.dumps(f["meta"])
        st, r = c.put_file(f"/api/variants/{q(aid)}/files/{q(f['kind'])}/{q(name)}?" + urllib.parse.urlencode(qs), local)
        if st != 201:
            print(f"file {aid}/{f['kind']}/{name}: HTTP {st} {r.get('error')}", file=sys.stderr)
        return st == 201

    with ThreadPoolExecutor(workers) as ex:
        res = list(ex.map(up, jobs))
    print(f"assets ok={ok} bad={bad}; files uploaded {sum(res)}/{len(res)}")

    for col in m.get("boards", m.get("collections", [])):
        slug = col["slug"]
        body = {k: v for k, v in col.items() if k not in ("pictures", "site", "assets", "variants")}
        if col.get("site"):
            body["site_index"] = "site/" + col["site"].get("index", "index.html")
        st, r = c.req("PUT", "/api/boards/" + q(slug), body)
        if st != 200:
            print(f"collection {slug}: HTTP {st} {r.get('error')}", file=sys.stderr)
            continue
        ids = [renamed.get(i, i) for i in col.get("variants", col.get("assets", []))]
        if ids:
            c.req("POST", f"/api/boards/{q(slug)}/variants", {"ids": ids})
        cjobs = []
        for i, p in enumerate(col.get("pictures", [])):
            local = p["path"] if os.path.isabs(p["path"]) else os.path.join(base, p["path"])
            qs = {"kind": p.get("kind", "picture"), "caption": p.get("caption", ""), "position": p.get("position", i),
                  "variants": ",".join(renamed.get(x, x) for x in p.get("variants", p.get("assets", [])))}
            cjobs.append((f"/api/boards/{q(slug)}/files/{q(p.get('name') or os.path.basename(local))}?" + urllib.parse.urlencode(qs), local))
        site = col.get("site")
        if site:
            root = site["dir"] if os.path.isabs(site["dir"]) else os.path.join(base, site["dir"])
            for dp, _, fns in os.walk(root):
                for fn in fns:
                    local = os.path.join(dp, fn)
                    rel = os.path.relpath(local, root).replace(os.sep, "/")
                    cjobs.append((f"/api/boards/{q(slug)}/files/site/" + "/".join(q(x) for x in rel.split("/")), local))
        with ThreadPoolExecutor(workers) as ex:
            res = list(ex.map(lambda j: c.put_file(*j)[0] == 201, cjobs))
        print(f"board {slug}: {len(ids)} variants, {sum(res)}/{len(res)} files")


def do_build_put(c, manifest_path, workers, resume=False):
    base = os.path.dirname(os.path.abspath(manifest_path))
    m = json.load(open(manifest_path))
    vid = m["variant"]
    loc = lambda p: p if os.path.isabs(p) else os.path.join(base, p)
    st, v = c.req("GET", "/api/variants/" + q(vid))
    if st == 404:
        fields = {k: val for k, val in m.items() if k in ("entity", "entity_name", "category", "name", "description", "generator", "style", "seed", "concept_prompt", "negative_prompt", "tags", "meta", "source", "status", "label", "parent")}
        fields["id"] = vid
        st, r = c.req("POST", "/api/variants", fields)
        if st != 201:
            sys.exit(f"cannot create variant {vid}: HTTP {st} {r.get('error')}")
        print(f"created variant {vid}")
        v = {"files": []}
    elif st != 200:
        sys.exit(f"variant {vid}: HTTP {st} {v.get('error')}")
    if m.get("concept") and not any(f["kind"] == "concept_image" for f in v.get("files", [])):
        p = loc(m["concept"]["path"])
        st, r = c.put_file(f"/api/variants/{q(vid)}/files/concept_image/{q(m['concept'].get('name') or os.path.basename(p))}", p)
        print("concept picture:", st)
    body = {k: m[k] for k in ("status", "pipeline_version", "config", "summary") if k in m}
    body["stages"] = {sid: {k: val for k, val in s.items() if k != "files"} for sid, s in m.get("stages", {}).items()}
    st, r = c.req("PUT", f"/api/variants/{q(vid)}/builds/{q(m.get('build', 'new'))}", body)
    if st != 200:
        sys.exit(f"build: HTTP {st} {r.get('error')}")
    n = r["n"]
    for w in r.get("warnings", []):
        print("warning:", w)
    have = {}
    if resume:
        for s in r.get("stages", []):
            have[s["stage"]] = {(f["kind"], f["name"]) for f in s["files"]}
    jobs = []
    for sid, s in m.get("stages", {}).items():
        for f in s.get("files", []):
            p = loc(f["path"])
            name = f.get("name") or os.path.basename(p)
            if not os.path.exists(p):
                print(f"missing file {p}", file=sys.stderr)
                continue
            if (f["kind"], name) in have.get(sid, set()):
                continue
            jobs.append((sid, f, p, name))

    def up(job):
        sid, f, p, name = job
        qs = {"sort": f.get("sort", 0)}
        if f.get("label"):
            qs["label"] = f["label"]
        if f.get("meta"):
            qs["meta"] = json.dumps(f["meta"])
        st, r2 = c.put_file(f"/api/variants/{q(vid)}/builds/{n}/stages/{q(sid)}/files/{q(f['kind'])}/{q(name)}?" + urllib.parse.urlencode(qs), p)
        if st != 201:
            print(f"file {sid}/{f['kind']}/{name}: HTTP {st} {r2.get('error')}", file=sys.stderr)
        return st == 201

    with ThreadPoolExecutor(workers) as ex:
        res = list(ex.map(up, jobs))
    print(f"{vid} build b{n}: {len(m.get('stages', {}))} stages, files uploaded {sum(res)}/{len(res)}")
    if m.get("release") is not None:
        st, r3 = c.req("POST", f"/api/variants/{q(vid)}/builds/{n}/release", m["release"] or {})
        print("release:", st, r3.get("id") or r3.get("error"))
    return 0 if all(res) else 1


def do_entity_put(c, code, path):
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    st, r = c.req("PUT", "/api/entities/" + q(code), doc)
    print(st, r.get("error") or r.get("name"))
    return 0 if st == 200 else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=os.environ.get("URL", "http://localhost:8850"))
    ap.add_argument("--token", default=os.environ.get("TOKEN", ""))
    ap.add_argument("--token-file")
    ap.add_argument("--user", default=os.environ.get("BASIC_USER", ""))
    ap.add_argument("--password", default=os.environ.get("BASIC_PASS", ""))
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ping")
    pl = sub.add_parser("pipeline")
    pl.add_argument("action", choices=["put", "get"])
    pl.add_argument("file", nargs="?")
    bp = sub.add_parser("build")
    bp.add_argument("action", choices=["put"])
    bp.add_argument("manifest")
    bp.add_argument("--workers", type=int, default=6)
    bp.add_argument("--resume", action="store_true", help="skip files that are already on the server (same stage, kind and name)")
    ep = sub.add_parser("entity")
    ep.add_argument("action", choices=["put"])
    ep.add_argument("code")
    ep.add_argument("file")
    up = sub.add_parser("universe")
    up.add_argument("action", choices=["put"])
    up.add_argument("slug")
    up.add_argument("file")
    im = sub.add_parser("import")
    im.add_argument("manifest")
    im.add_argument("--on-conflict", default="error", choices=["error", "update", "skip", "rename"])
    im.add_argument("--workers", type=int, default=6)
    im.add_argument("--resume", action="store_true", help="skip files that are already on the server (same kind and name)")
    a = ap.parse_args()
    token = a.token
    if a.token_file:
        token = open(os.path.expanduser(a.token_file)).read().strip()
    c = Client(a.url, token, f"{a.user}:{a.password}" if a.user else "")
    if a.cmd == "ping":
        print(c.req("GET", "/api/health"))
        print(c.req("GET", "/api/session"))   # behind the login wall this proves the credentials work
    elif a.cmd == "build":
        sys.exit(do_build_put(c, a.manifest, a.workers, a.resume))
    elif a.cmd == "entity":
        sys.exit(do_entity_put(c, a.code, a.file))
    elif a.cmd == "universe":
        with open(a.file, encoding="utf-8") as fh:
            st, r = c.req("PUT", "/api/universes/" + urllib.parse.quote(a.slug, safe=""), json.load(fh))
        print(st, r)
        sys.exit(0 if st == 200 else 1)
    elif a.cmd == "pipeline":
        if a.action == "put":
            if not a.file:
                sys.exit("pipeline put needs a JSON file")
            with open(a.file, encoding="utf-8") as fh:
                doc = json.load(fh)
            st, r = c.req("PUT", "/api/pipeline", doc)
            print(st, r)
            sys.exit(0 if st == 200 else 1)
        st, r = c.req("GET", "/api/pipeline")
        if st != 200:
            sys.exit(f"{st} {r}")
        text = json.dumps(r, ensure_ascii=False, indent=2)
        if a.file:
            with open(a.file, "w", encoding="utf-8") as fh:
                fh.write(text + "\n")
        else:
            print(text)
    else:
        do_import(c, a.manifest, a.on_conflict, a.workers, a.resume)


if __name__ == "__main__":
    main()
