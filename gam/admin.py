"""Maintenance commands that must never run by themselves at start-up.

  python -m gam.admin keep-only --board SLUG [--data DIR] [--yes]
      Deletes everything except the variants on the board SLUG (their concept pictures, ratings and feedback stay):
      all other variants, their builds, stage outputs, released assets and files, all other boards and board pictures,
      entities without a variant, thumbnails of what was removed. A backup of the database is written to
      <DATA>/backups first, then the file is VACUUMed. Without --yes it only prints what it would do.
"""
import argparse
import os
import shutil
import sqlite3
import sys

from .schema import FILE_DIR, backup_to, open_database


def keep_only(data_dir, slug, yes=False):
    db_path = os.path.join(data_dir, "gam.sqlite")
    open_database(db_path, data_dir)
    c = sqlite3.connect(db_path, timeout=120, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    if not c.execute("SELECT 1 FROM boards WHERE slug=?", (slug,)).fetchone():
        sys.exit(f"no board {slug}")
    keep = [r[0] for r in c.execute("SELECT variant_id FROM board_variants WHERE slug=?", (slug,))]
    q = ",".join("?" * len(keep))
    n = lambda sql, a=(): c.execute(sql, a).fetchone()[0]
    plan = {
        "variants kept": len(keep), "variants deleted": n(f"SELECT COUNT(*) FROM variants WHERE id NOT IN ({q})", keep),
        "builds deleted": n("SELECT COUNT(*) FROM builds"), "released assets deleted": n("SELECT COUNT(*) FROM assets"),
        "boards deleted": n("SELECT COUNT(*) FROM boards WHERE slug!=?", (slug,)),
        "board pictures deleted": n("SELECT COUNT(*) FROM board_pictures WHERE slug!=?", (slug,)),
        "ratings kept": n(f"SELECT COUNT(*) FROM ratings WHERE variant_id IN ({q})", keep), "ratings deleted": n(f"SELECT COUNT(*) FROM ratings WHERE variant_id NOT IN ({q})", keep),
        "feedback kept": n(f"SELECT COUNT(*) FROM feedback WHERE variant_id IN ({q})", keep), "feedback deleted": n(f"SELECT COUNT(*) FROM feedback WHERE variant_id NOT IN ({q})", keep),
    }
    print(plan)
    if not yes:
        print("dry run: add --yes to delete")
        return plan
    print("backup:", backup_to(db_path, os.path.join(data_dir, "backups"), "pre-purge"))
    c.execute("BEGIN IMMEDIATE")
    try:
        c.execute("DELETE FROM feedback WHERE stage_output_id IS NOT NULL")
        c.execute("DELETE FROM assets")
        c.execute("DELETE FROM builds")     # stage outputs follow (cascade)
        c.execute(f"DELETE FROM variants WHERE id NOT IN ({q})", keep)   # ratings, feedback, board links follow (cascade)
        c.execute("DELETE FROM boards WHERE slug!=?", (slug,))
        c.execute("DELETE FROM entities WHERE code NOT IN (SELECT entity FROM variants)")
        c.execute(f"UPDATE variants SET status='picked' WHERE id IN ({q}) AND status IN ('in build','released','explore')", keep)
        c.execute(f"DELETE FROM files WHERE NOT (owner_type='variant' AND owner_id IN ({q}) AND kind='concept_image')", keep)
        c.execute("COMMIT")
    except Exception:
        c.execute("ROLLBACK")
        raise
    # disk: the file tree and thumbnails follow the database
    live = {(r["owner_id"], r["kind"], r["name"]) for r in c.execute("SELECT owner_id, kind, name FROM files")}
    live_ids = {r["id"] for r in c.execute("SELECT id FROM files")}
    root = os.path.join(data_dir, FILE_DIR)
    removed = 0
    for ot in os.listdir(root) if os.path.isdir(root) else []:
        for oid in os.listdir(os.path.join(root, ot)):
            d = os.path.join(root, ot, oid)
            if ot != "variant" or oid not in keep:
                shutil.rmtree(d, ignore_errors=True)
                removed += 1
                continue
            for kind in os.listdir(d):
                for name in os.listdir(os.path.join(d, kind)):
                    if (oid, kind, name) not in live:
                        os.remove(os.path.join(d, kind, name))
                        removed += 1
    coll = os.path.join(data_dir, "collections")
    for s in os.listdir(coll) if os.path.isdir(coll) else []:
        if s != slug:
            shutil.rmtree(os.path.join(coll, s), ignore_errors=True)
    pic_ids = {r["id"] for r in c.execute("SELECT id FROM board_pictures")}
    td = os.path.join(data_dir, "thumbs")
    for t in os.listdir(td) if os.path.isdir(td) else []:
        key = t.split("_")[0]
        if (key.startswith("f") and key[1:].isdigit() and int(key[1:]) not in live_ids) or (key.startswith("c") and key[1:].isdigit() and int(key[1:]) not in pic_ids):
            os.remove(os.path.join(td, t))
    c.execute("VACUUM")
    c.close()
    print("deleted file trees/files:", removed)
    return plan


def main():
    ap = argparse.ArgumentParser(prog="python -m gam.admin", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("keep-only")
    k.add_argument("--board", required=True)
    k.add_argument("--data", default=os.environ.get("DATA", "data"))
    k.add_argument("--yes", action="store_true")
    a = ap.parse_args()
    keep_only(os.path.abspath(a.data), a.board, a.yes)


if __name__ == "__main__":
    main()
