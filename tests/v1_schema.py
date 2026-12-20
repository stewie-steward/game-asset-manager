"""Schema of the 1.4.0 release, used to build old databases for the migration tests."""
SCHEMA_V1 = """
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
