#!/usr/bin/env python3
"""Upload assets and collections to a Game Asset Manager server using only its HTTP API (stdlib only).

  gam_client.py --url http://host:8850 [--token T] import manifest.json [--on-conflict update|skip|rename|error] [--workers 6] [--resume]
  gam_client.py --url ... ping
  gam_client.py --url ... pipeline put pipeline.json      (set the pipeline shown in the Pipeline tab, schema: see README)
  gam_client.py --url ... pipeline get [out.json]         (read it back; prints to stdout without a file name)

If the server has the basic auth login wall: --user NAME --password PW (or BASIC_USER / BASIC_PASS).
The token can also come from the TOKEN environment variable or a file given with --token-file.

Manifest (JSON). Paths are local files, relative to the manifest's folder:
{
  "assets": [{
     "id": "TNK-M2", "name": "Tank", "description": "...", "entity": "TNK", "entity_name": "Tank", "category": "Vehicle",   (name and category come from the entity: first import of a code wins)
     "generator": "Z-Image-Turbo", "style": "...", "concept_prompt": "...", "model_prompt": "...", "model_method": "...",
     "tags": [], "games": [], "meta": {}, "source": "...",
     "files": [{"kind": "concept_image", "path": "img/TNK-M2.png", "name": "optional upload name", "label": "...", "sort": 0,
                "meta": {"team": "blue", "clip": "move", "frame": 128, "frames": 8, "facings": 8}}]
  }],
  "collections": [{
     "slug": "run-1", "title": "...", "description": "...", "generator": "...", "game": "...", "source": "...",
     "date": "2026-12-11T06:30",   (ISO or unix seconds; lists show newest first)
     "assets": ["TNK-M2"],
     "pictures": [{"path": "shots/a.png", "caption": "...", "assets": ["TNK-M2"], "position": 0, "kind": "picture|download"}],
     "site": {"dir": "demo/col", "index": "index.html"}
  }]
}
File kinds: concept_image, model_image, model_glb, sprite_sheet, sprite_atlas, gif, other.
Id conflicts: --on-conflict error (default, reports 409), update, skip, or rename (server picks <id>-v2 and keeps
original_code). When an asset was renamed, its files and collection entries use the new id automatically.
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
    st, r = c.req("GET", "/api/assets/" + q(aid))
    return {(f["kind"], f["name"]) for f in r.get("files", [])} if st == 200 else set()


def do_import(c, manifest_path, on_conflict, workers, resume=False):
    base = os.path.dirname(os.path.abspath(manifest_path))
    m = json.load(open(manifest_path))
    renamed = {}
    ok = bad = 0
    jobs = []
    for a in m.get("assets", []):
        fields = {k: v for k, v in a.items() if k != "files"}
        st, r = c.req("POST", "/api/assets?on_conflict=" + on_conflict, fields)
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
        st, r = c.put_file(f"/api/assets/{q(aid)}/files/{q(f['kind'])}/{q(name)}?" + urllib.parse.urlencode(qs), local)
        if st != 201:
            print(f"file {aid}/{f['kind']}/{name}: HTTP {st} {r.get('error')}", file=sys.stderr)
        return st == 201

    with ThreadPoolExecutor(workers) as ex:
        res = list(ex.map(up, jobs))
    print(f"assets ok={ok} bad={bad}; files uploaded {sum(res)}/{len(res)}")

    for col in m.get("collections", []):
        slug = col["slug"]
        body = {k: v for k, v in col.items() if k not in ("pictures", "site", "assets")}
        if col.get("site"):
            body["site_index"] = "site/" + col["site"].get("index", "index.html")
        st, r = c.req("PUT", "/api/collections/" + q(slug), body)
        if st != 200:
            print(f"collection {slug}: HTTP {st} {r.get('error')}", file=sys.stderr)
            continue
        ids = [renamed.get(i, i) for i in col.get("assets", [])]
        if ids:
            c.req("POST", f"/api/collections/{q(slug)}/assets", {"ids": ids})
        cjobs = []
        for i, p in enumerate(col.get("pictures", [])):
            local = p["path"] if os.path.isabs(p["path"]) else os.path.join(base, p["path"])
            qs = {"kind": p.get("kind", "picture"), "caption": p.get("caption", ""), "position": p.get("position", i),
                  "assets": ",".join(renamed.get(x, x) for x in p.get("assets", []))}
            cjobs.append((f"/api/collections/{q(slug)}/files/{q(p.get('name') or os.path.basename(local))}?" + urllib.parse.urlencode(qs), local))
        site = col.get("site")
        if site:
            root = site["dir"] if os.path.isabs(site["dir"]) else os.path.join(base, site["dir"])
            for dp, _, fns in os.walk(root):
                for fn in fns:
                    local = os.path.join(dp, fn)
                    rel = os.path.relpath(local, root).replace(os.sep, "/")
                    cjobs.append((f"/api/collections/{q(slug)}/files/site/" + "/".join(q(x) for x in rel.split("/")), local))
        with ThreadPoolExecutor(workers) as ex:
            res = list(ex.map(lambda j: c.put_file(*j)[0] == 201, cjobs))
        print(f"collection {slug}: {len(ids)} assets, {sum(res)}/{len(res)} files")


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
