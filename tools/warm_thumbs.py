#!/usr/bin/env python3
"""Pre-generate the card thumbnails (otherwise they are made on first view): warm_thumbs.py [--url URL] [--token T]"""
import argparse, json, os, urllib.request
from concurrent.futures import ThreadPoolExecutor

ap = argparse.ArgumentParser()
ap.add_argument("--url", default=os.environ.get("GAM_URL", "http://localhost:8850"))
ap.add_argument("--token", default=os.environ.get("GAM_TOKEN", ""))
ap.add_argument("--width", default="320")
a = ap.parse_args()


def get(path):
    r = urllib.request.Request(a.url.rstrip("/") + path)
    if a.token:
        r.add_header("Authorization", "Bearer " + a.token)
    with urllib.request.urlopen(r, timeout=120) as resp:
        return resp.read()


items = json.loads(get("/api/assets"))["items"]
urls = [t for i in items for t in (i.get("concept_thumb"), i.get("model_thumb")) if t]
cols = json.loads(get("/api/collections"))["items"]
urls += [c["cover"] for c in cols if c.get("cover")]
with ThreadPoolExecutor(3) as ex:
    list(ex.map(lambda u: get(f"{u}?w={a.width}"), urls))
print("warmed", len(urls), "thumbnails")
