"""Database schema of Game Asset Manager 2.x and the one-time migration from a 1.x database.

Model (see README "Data model"):
  entity   one game object (Tank)
  universe the style world a variant belongs to (Medieval samurai, Futuristic samurai); shared by variants of many entities
  variant  one design direction of an entity, shown by its concept picture (id like TNK-M2); ratings and feedback belong to it
  build    one pipeline run of a variant (b1, b2, ...)
  stage output  what one pipeline stage produced in a build: pictures/files, a status and gate details
  asset    the RELEASED sprite set of one build for one game
  board    a curated set of variants for review (what 1.x called a collection)
"""
import json
import os
import shutil
import sqlite3
import time

SCHEMA_VERSION = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS entities(
  code TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT, description TEXT, role TEXT, games TEXT DEFAULT '[]',
  anim_spec TEXT, meta TEXT DEFAULT '{}', created_at REAL);
CREATE TABLE IF NOT EXISTS universes(
  slug TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT, prompt_addition TEXT, created_at REAL, updated_at REAL);
CREATE TABLE IF NOT EXISTS variants(
  id TEXT PRIMARY KEY, name TEXT, entity TEXT REFERENCES entities(code) ON UPDATE CASCADE, label TEXT,
  description TEXT, generator TEXT, generator_code TEXT, style TEXT, seed TEXT, concept_prompt TEXT, negative_prompt TEXT,
  model_prompt TEXT, model_method TEXT, status TEXT DEFAULT 'explore', parent TEXT, source TEXT, original_code TEXT, notes TEXT,
  tags TEXT DEFAULT '[]', games TEXT DEFAULT '[]', meta TEXT DEFAULT '{}', created_at REAL, updated_at REAL,
  universe TEXT REFERENCES universes(slug) ON DELETE SET NULL ON UPDATE CASCADE);
CREATE TABLE IF NOT EXISTS files(
  id INTEGER PRIMARY KEY AUTOINCREMENT, owner_type TEXT NOT NULL, owner_id TEXT NOT NULL,
  kind TEXT NOT NULL, name TEXT NOT NULL, label TEXT, mime TEXT, size INTEGER, width INTEGER, height INTEGER,
  sort INTEGER DEFAULT 0, meta TEXT DEFAULT '{}', created_at REAL, UNIQUE(owner_type, owner_id, kind, name));
CREATE TABLE IF NOT EXISTS builds(
  id INTEGER PRIMARY KEY AUTOINCREMENT, variant_id TEXT NOT NULL REFERENCES variants(id) ON DELETE CASCADE ON UPDATE CASCADE,
  n INTEGER NOT NULL, status TEXT DEFAULT 'done', pipeline_version TEXT, config TEXT DEFAULT '{}', summary TEXT,
  created_at REAL, updated_at REAL, UNIQUE(variant_id, n));
CREATE TABLE IF NOT EXISTS stage_outputs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, build_id INTEGER NOT NULL REFERENCES builds(id) ON DELETE CASCADE,
  stage TEXT NOT NULL, status TEXT DEFAULT 'pending', gate TEXT DEFAULT '{}', note TEXT, summary TEXT, sort INTEGER DEFAULT 0,
  created_at REAL, updated_at REAL, UNIQUE(build_id, stage));
CREATE TABLE IF NOT EXISTS assets(
  id TEXT PRIMARY KEY, variant_id TEXT NOT NULL REFERENCES variants(id) ON DELETE CASCADE ON UPDATE CASCADE,
  build_id INTEGER NOT NULL REFERENCES builds(id) ON DELETE CASCADE, game TEXT DEFAULT '', name TEXT, notes TEXT,
  meta TEXT DEFAULT '{}', created_at REAL, UNIQUE(build_id, game));
CREATE TABLE IF NOT EXISTS ratings(
  variant_id TEXT NOT NULL REFERENCES variants(id) ON DELETE CASCADE ON UPDATE CASCADE, voter TEXT NOT NULL, stars INTEGER NOT NULL, ts REAL,
  PRIMARY KEY(variant_id, voter));
CREATE TABLE IF NOT EXISTS feedback(
  id INTEGER PRIMARY KEY AUTOINCREMENT, variant_id TEXT NOT NULL REFERENCES variants(id) ON DELETE CASCADE ON UPDATE CASCADE,
  author TEXT, text TEXT NOT NULL, ts REAL, status TEXT DEFAULT 'open', resolved_at REAL, note TEXT,
  stage_output_id INTEGER REFERENCES stage_outputs(id) ON DELETE SET NULL);
CREATE TABLE IF NOT EXISTS boards(
  slug TEXT PRIMARY KEY, title TEXT, description TEXT, generator TEXT, game TEXT, source TEXT, site_index TEXT,
  meta TEXT DEFAULT '{}', created_at REAL, updated_at REAL, date REAL);
CREATE TABLE IF NOT EXISTS board_variants(
  slug TEXT NOT NULL REFERENCES boards(slug) ON DELETE CASCADE, variant_id TEXT NOT NULL REFERENCES variants(id) ON DELETE CASCADE ON UPDATE CASCADE,
  position INTEGER DEFAULT 0, PRIMARY KEY(slug, variant_id));
CREATE TABLE IF NOT EXISTS board_pictures(
  id INTEGER PRIMARY KEY AUTOINCREMENT, slug TEXT NOT NULL REFERENCES boards(slug) ON DELETE CASCADE,
  path TEXT NOT NULL, caption TEXT, kind TEXT DEFAULT 'picture', mime TEXT, size INTEGER, width INTEGER, height INTEGER,
  position INTEGER DEFAULT 0, created_at REAL, UNIQUE(slug, path));
CREATE TABLE IF NOT EXISTS picture_variants(
  picture_id INTEGER NOT NULL REFERENCES board_pictures(id) ON DELETE CASCADE, variant_id TEXT NOT NULL REFERENCES variants(id) ON DELETE CASCADE ON UPDATE CASCADE,
  PRIMARY KEY(picture_id, variant_id));
CREATE INDEX IF NOT EXISTS i_files_owner ON files(owner_type, owner_id);
CREATE INDEX IF NOT EXISTS i_fb_variant ON feedback(variant_id);
CREATE INDEX IF NOT EXISTS i_fb_status ON feedback(status);
CREATE INDEX IF NOT EXISTS i_var_entity ON variants(entity);
CREATE INDEX IF NOT EXISTS i_builds_variant ON builds(variant_id);
CREATE INDEX IF NOT EXISTS i_so_build ON stage_outputs(build_id);
"""

FILE_DIR = "files"   # data/files/<owner_type>/<owner_id>/<kind>/<name>


def _cols(c, table):
    return [r[1] for r in c.execute(f"PRAGMA table_info({table})")]


def _tables(c):
    return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def file_path(data_dir, owner_type, owner_id, kind, name):
    return os.path.join(data_dir, FILE_DIR, owner_type, owner_id, kind, name)


def _link(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst):
        return
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


STAGE_OF_KIND = {"model_glb": "mesh", "model_image": "sprites", "sprite_sheet": "sprites", "sprite_atlas": "sprites", "gif": "sprites"}


def backup_to(db_path, dest_dir, tag):
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, f"gam-{tag}-{int(time.time())}.sqlite")
    src = sqlite3.connect(db_path, timeout=60)
    dst = sqlite3.connect(dest)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return dest


def open_database(db_path, data_dir):
    """Create or migrate the database. Safe to call from several gunicorn workers at once and on every start.
    A 1.x database is converted in ONE transaction and nothing is deleted: every old asset becomes a variant, its concept
    pictures stay, everything else it had (3D model, sprites, GIFs) moves into a "legacy" build b1 and a released asset.
    A backup of the old file is written to <data>/backups first."""
    c = sqlite3.connect(db_path, timeout=120, isolation_level=None)
    after = None
    try:
        for attempt in range(120):   # switching the journal mode needs a moment without other writers (another worker may be migrating)
            try:
                c.execute("PRAGMA journal_mode=WAL")
                break
            except sqlite3.OperationalError:
                if attempt == 119:
                    raise
                time.sleep(0.5)
        if c.execute("PRAGMA user_version").fetchone()[0] >= SCHEMA_VERSION:
            return
        c.execute("BEGIN IMMEDIATE")
        if c.execute("PRAGMA user_version").fetchone()[0] >= SCHEMA_VERSION:   # another worker was first
            c.execute("COMMIT")
            return
        tabs = _tables(c)
        old = "assets" in tabs and "concept_prompt" in _cols(c, "assets")
        version = c.execute("PRAGMA user_version").fetchone()[0]
        try:
            if version == 2:   # 2.0 -> 2.1 only adds things, but keep a copy anyway
                backup_to(db_path, os.path.join(data_dir, "backups"), "pre-2.1")
            elif old:
                backup_to(db_path, os.path.join(data_dir, "backups"), "pre-2.0")
                after = _migrate_v1(c, data_dir)
            else:
                for stmt in [s for s in SCHEMA.split(";\n") if s.strip()]:
                    c.execute(stmt)
            _add_universes(c)
            c.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise
    finally:
        c.close()
    if after:
        after()   # remove the old file tree only after the new database state is committed


def _add_universes(c):
    """Schema 3 (2.1): the universes table and variants.universe. Does nothing where they exist already."""
    for stmt in [s for s in SCHEMA.split(";\n") if "IF NOT EXISTS universes(" in s]:
        c.execute(stmt)
    if "universe" not in _cols(c, "variants"):
        c.execute("ALTER TABLE variants ADD COLUMN universe TEXT REFERENCES universes(slug) ON DELETE SET NULL ON UPDATE CASCADE")
    c.execute("CREATE INDEX IF NOT EXISTS i_var_universe ON variants(universe)")


def _migrate_v1(c, data_dir):
    now = time.time()
    # --- columns a 1.0 database may lack (the 1.x releases added them one by one)
    for table, col, decl in (("assets", "description", "TEXT"), ("feedback", "status", "TEXT DEFAULT 'open'"),
                             ("feedback", "resolved_at", "REAL"), ("feedback", "note", "TEXT"), ("collections", "date", "REAL")):
        if table in _tables(c) and col not in _cols(c, table):
            c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
    if "entities" not in _tables(c):
        c.execute("CREATE TABLE entities(code TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT)")
    for tbl in ("collections", "collection_assets", "pictures", "picture_assets", "ratings", "files"):
        if tbl not in _tables(c):   # very old databases: create empty 1.x tables so the renames below are uniform
            if tbl == "collections":
                c.execute("CREATE TABLE collections(slug TEXT PRIMARY KEY, title TEXT, description TEXT, generator TEXT, game TEXT, source TEXT, site_index TEXT, meta TEXT DEFAULT '{}', created_at REAL, updated_at REAL, date REAL)")
            elif tbl == "collection_assets":
                c.execute("CREATE TABLE collection_assets(slug TEXT NOT NULL, asset_id TEXT NOT NULL, position INTEGER DEFAULT 0, PRIMARY KEY(slug, asset_id))")
            elif tbl == "pictures":
                c.execute("CREATE TABLE pictures(id INTEGER PRIMARY KEY AUTOINCREMENT, slug TEXT NOT NULL, path TEXT NOT NULL, caption TEXT, kind TEXT DEFAULT 'picture', mime TEXT, size INTEGER, width INTEGER, height INTEGER, position INTEGER DEFAULT 0, created_at REAL, UNIQUE(slug, path))")
            elif tbl == "picture_assets":
                c.execute("CREATE TABLE picture_assets(picture_id INTEGER NOT NULL, asset_id TEXT NOT NULL, PRIMARY KEY(picture_id, asset_id))")
            elif tbl == "ratings":
                c.execute("CREATE TABLE ratings(asset_id TEXT NOT NULL, voter TEXT NOT NULL, stars INTEGER NOT NULL, ts REAL, PRIMARY KEY(asset_id, voter))")
            elif tbl == "files":
                c.execute("CREATE TABLE files(id INTEGER PRIMARY KEY AUTOINCREMENT, asset_id TEXT NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL, label TEXT, mime TEXT, size INTEGER, width INTEGER, height INTEGER, sort INTEGER DEFAULT 0, meta TEXT DEFAULT '{}', created_at REAL, UNIQUE(asset_id, kind, name))")
    # --- entities: every code that assets use must exist; assets without one get a code from their id
    c.execute("""UPDATE assets SET entity = CASE WHEN instr(id,'-')>1 THEN upper(substr(id,1,instr(id,'-')-1)) ELSE upper(id) END
                 WHERE entity IS NULL OR entity=''""")
    c.execute("""INSERT OR IGNORE INTO entities(code, name, category)
                 SELECT entity, COALESCE(MAX(NULLIF(entity_name, '')), entity), COALESCE(MAX(NULLIF(category,'')), 'Other') FROM assets GROUP BY entity""")
    for col, decl in (("description", "TEXT"), ("role", "TEXT"), ("games", "TEXT DEFAULT '[]'"), ("anim_spec", "TEXT"), ("meta", "TEXT DEFAULT '{}'"), ("created_at", "REAL")):
        if col not in _cols(c, "entities"):
            c.execute(f"ALTER TABLE entities ADD COLUMN {col} {decl}")
    c.execute("UPDATE entities SET created_at=? WHERE created_at IS NULL", (now,))
    # --- assets -> variants (rows, ids and the ratings/feedback that point at them stay as they are)
    c.execute("DROP INDEX IF EXISTS i_files_asset")
    c.execute("DROP INDEX IF EXISTS i_fb_asset")
    c.execute("ALTER TABLE assets RENAME TO variants")
    c.execute("ALTER TABLE variants DROP COLUMN entity_name")
    c.execute("ALTER TABLE variants DROP COLUMN category")
    c.execute("ALTER TABLE variants RENAME COLUMN variant TO label")
    c.execute("ALTER TABLE variants ADD COLUMN parent TEXT")
    c.execute("UPDATE variants SET status = CASE WHEN status='pipeline' THEN 'picked' ELSE 'explore' END")
    c.execute("ALTER TABLE ratings RENAME COLUMN asset_id TO variant_id")
    c.execute("ALTER TABLE feedback RENAME COLUMN asset_id TO variant_id")
    c.execute("ALTER TABLE feedback ADD COLUMN stage_output_id INTEGER")
    c.execute("UPDATE feedback SET status='open' WHERE status IS NULL")
    c.execute("ALTER TABLE collections RENAME TO boards")
    c.execute("ALTER TABLE collection_assets RENAME TO board_variants")
    c.execute("ALTER TABLE board_variants RENAME COLUMN asset_id TO variant_id")
    c.execute("ALTER TABLE pictures RENAME TO board_pictures")
    c.execute("ALTER TABLE picture_assets RENAME TO picture_variants")
    c.execute("ALTER TABLE picture_variants RENAME COLUMN asset_id TO variant_id")
    # --- files: one table for all owners; rebuilt so the foreign key to the old assets table is gone
    c.execute("ALTER TABLE files RENAME TO files_old")
    for stmt in [s for s in SCHEMA.split(";\n") if s.strip()]:
        c.execute(stmt)
    c.execute("""INSERT INTO files(id, owner_type, owner_id, kind, name, label, mime, size, width, height, sort, meta, created_at)
                 SELECT id, 'variant', asset_id, kind, name, label, mime, size, width, height, sort, meta, created_at FROM files_old""")
    # --- legacy builds: whatever a variant had beyond its concept pictures becomes build b1 with stage outputs and a released asset
    moves = []   # (old path, new path) of files that were re-owned
    legacy = [r[0] for r in c.execute("SELECT DISTINCT owner_id FROM files WHERE kind!='concept_image'")]
    for vid in legacy:
        cur = c.execute("INSERT INTO builds(variant_id, n, status, pipeline_version, config, summary, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?)",
                        (vid, 1, "done", "legacy (before 2.0)", "{}", "Imported from the 1.x asset: 3D model, sprites and GIFs it had.", now, now))
        bid = cur.lastrowid
        stage_ids = {}
        has_sprites = False
        for f in c.execute("SELECT id, kind, name FROM files WHERE owner_type='variant' AND owner_id=? AND kind!='concept_image' ORDER BY id", (vid,)).fetchall():
            fid, kind, name = f
            stage = STAGE_OF_KIND.get(kind, "other")
            if kind == "model_image":
                low = name.lower()
                stage = "sheet" if "_sheet" in low else "apose" if "_apose" in low else "sprites"
            has_sprites = has_sprites or kind in ("sprite_sheet", "gif")
            if stage not in stage_ids:
                stage_ids[stage] = c.execute("INSERT INTO stage_outputs(build_id, stage, status, gate, summary, sort, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?)",
                                             (bid, stage, "pass", "{}", "imported", 0, now, now)).lastrowid
            sid = str(stage_ids[stage])
            c.execute("UPDATE files SET owner_type='stage', owner_id=? WHERE id=?", (sid, fid))
            moves.append((os.path.join(data_dir, "assets", vid, kind, name), file_path(data_dir, "stage", sid, kind, name)))
        if has_sprites:
            c.execute("INSERT INTO assets(id, variant_id, build_id, game, name, created_at) VALUES(?,?,?,?,?,?)", (f"{vid}-b1", vid, bid, "", f"{vid} (imported)", now))
            c.execute("UPDATE variants SET status='released' WHERE id=?", (vid,))
        else:
            c.execute("UPDATE variants SET status='in build' WHERE id=? AND status IN ('explore','picked')", (vid,))
    for vid, kind, name in c.execute("SELECT owner_id, kind, name FROM files WHERE owner_type='variant'").fetchall():
        moves.append((os.path.join(data_dir, "assets", vid, kind, name), file_path(data_dir, "variant", vid, kind, name)))
    c.execute("DROP TABLE files_old")
    for src, dst in moves:   # hard links (same volume): the old tree stays intact until the transaction is committed
        if os.path.exists(src):
            _link(src, dst)
    old_tree = os.path.join(data_dir, "assets")

    def after():
        shutil.rmtree(old_tree, ignore_errors=True)
    return after
