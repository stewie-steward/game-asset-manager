# Game Asset Manager

A small web app to review generated game assets: browse them, vote (5 stars), leave feedback, look at the 3D model, play the
sprite animations and see where an asset was used. Software only: **no assets live in this repository**. Everything is stored in a
data folder (SQLite database plus plain files) and filled through an HTTP API, so it works on a server without file access.

- Backend: Python 3, Flask, SQLite (stdlib `sqlite3`). Pillow is optional and only makes thumbnails.
- Front end: one static page, vanilla JS, no build step. The 3D viewer is Google's `<model-viewer>` (Apache-2.0, vendored in `gam/static/vendor/`).

## What it shows

| Field | Where |
|---|---|
| Unique id (`TNK-M2`), name, entity, category, generator, style, seed, tags, games | asset header |
| Concept prompt and concept picture | asset page |
| 3D model prompt or method, 3D pictures (iso views), 3D viewer (GLB) | asset page |
| Sprite sheets plus an animated player (team, animation, facing) | asset page |
| Animation GIFs | asset page |
| Collections the asset is in and the collection pictures that show it | asset page |
| Rating (5 stars, one vote per voter name) and feedback with a status (open / worked in / won't do) | asset page, overview cards, **Feedback** list |

Everything can also be created in the app: **+ New asset** (description, entity and category with autocomplete or a new one, concept prompt, optional
picture; the id is generated as `<ENTITY CODE>-<NNN>`), **+ New collection** (title, date, generator, game; then add assets with the picker or from an asset page, upload pictures),
**Edit** on assets and collections. **Feedback** (top bar) lists all feedback newest first; set each entry to *Worked in* once it is in the asset.

The overview groups by **category** (unit, vehicle, building ...), **entity**, **generator**, **source** or **collection**, and filters by stage
(has concept / 3D picture / 3D model / sprites / gifs), rating, feedback and free text.
**Collections** are sets of assets and pictures that belong together: a generation run per generator, an asset demo page, an in-game context screenshot.

## Run it

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
GAM_DATA=./data .venv/bin/python -m gam.app          # http://localhost:8850
.venv/bin/python -m pytest tests                      # needs: pip install pytest
```

As a service (systemd user unit with gunicorn, starts at boot when `loginctl enable-linger` is on):

```sh
deploy/install-user-service.sh 8850 ~/.local/share/game-asset-manager
```

Environment variables:

| Variable | Default | Meaning |
|---|---|---|
| `GAM_DATA` | `./data` | data folder (`gam.sqlite`, `assets/`, `collections/`, `thumbs/`) |
| `GAM_HOST`, `GAM_PORT` | `0.0.0.0`, `8850` | bind address (only for `python -m gam.app`, not the Docker image) |
| `PORT` | `8850` | listening port inside the Docker image (gunicorn). Keep it and map the port from outside (`-p 80:8850`); `GAM_PORT` is ignored there |
| `GAM_BASIC_USER`, `GAM_BASIC_PASS` | empty | set **both** to put a login wall (HTTP basic auth) in front of the whole site: pages, files, thumbnails and API. The browser asks once. `/api/health` stays open for health checks. API clients use `curl -u user:pass`. Without them the app is open. |
| `GAM_WORKERS`, `GAM_THREADS` | `2`, `4` | gunicorn processes and threads (Docker image only) |
| `GAM_TOKEN` | empty | if set, every change (uploads, ratings, feedback) needs this token. Without it the app is open. |
| `GAM_PROTECT_READ` | off | `1` = reading needs the token too (the browser asks once and keeps a cookie) |
| `GAM_MAX_UPLOAD_MB` | `200` | largest single upload |

If you host it on the internet, set `GAM_BASIC_USER`/`GAM_BASIC_PASS` (basic auth only protects you over HTTPS, so put it behind a TLS reverse proxy) or `GAM_TOKEN` (and `GAM_PROTECT_READ=1` for private assets) and put it behind HTTPS (a reverse proxy such as nginx or Caddy).
Back up the data folder; `GET /api/export` returns all metadata as JSON.

## Docker (compose or swarm)

Image: `ghcr.io/stewie-steward/game-asset-manager:latest` (linux/amd64 and linux/arm64), built by CI on every push to `main` (the package is private by default: make it public in the GitHub package settings, or `docker login ghcr.io`). Or build it yourself: `docker build -t game-asset-manager .`

```sh
docker run -d --name gam -p 8850:8850 -v gam_data:/data \
  -e GAM_BASIC_USER=stefan -e GAM_BASIC_PASS='a long password' ghcr.io/stewie-steward/game-asset-manager:latest
```

Compose or swarm: copy `stack.example.yml`, set `GAM_BASIC_USER` / `GAM_BASIC_PASS` in the environment (or an env file), then `docker compose -f stack.example.yml up -d` or `docker stack deploy -c stack.example.yml gam`.
To use another host port map it (`-p 80:8850`); do not change the container's `PORT`. Run exactly **one replica** (SQLite on one volume). Everything lives in the volume `/data` (database and all files): back it up. TLS is the reverse proxy's job.
Moving an existing installation (keeps ratings, feedback, entities, in-app edits, which a manifest re-import would not): stop the old app, make a consistent copy of the database with `sqlite3 gam.sqlite ".backup copy.sqlite"`, then copy the data folder (`assets/`, `collections/`, with the database as `gam.sqlite`) into the volume mounted at `/data`. The container runs as root, so bind mounts need no permission changes.
Fill a fresh instance from anywhere over HTTP, no file access needed: `GAM_URL=https://assets.example.com GAM_USER=stefan GAM_PASS=... python3 tools/gam_client.py import manifest.json` (`ping` checks the login).

## API

All responses are JSON. Send the token as `Authorization: Bearer <token>` (or header `X-GAM-Token`). Ids match `[A-Za-z0-9][A-Za-z0-9._~-]*`.

| Call | Purpose |
|---|---|
| `GET /api/health`, `GET /api/meta` | liveness; filter values (generators, categories, entities with counts, collections, feedback counts) |
| `GET /api/assets?q=&category=&entity=&generator=&source=&collection=&has=concept\|model_image\|3d\|sprites\|gif&min_rating=&unrated=1&with_feedback=1\|open&sort=id\|rating\|newest` | list |
| `POST /api/assets` `{id, name, description, entity, entity_name, category, generator, style, seed, concept_prompt, model_prompt, model_method, tags[], games[], meta{}, ...}` | create. **Without `id` the server generates `<ENTITY CODE>-<NNN>`** (needs `entity` or `entity_name`). Id taken: `409`, or `?on_conflict=update\|skip\|rename` (rename stores `<id>-v2` and keeps `original_code`) |
| `GET /api/entities`, `PUT /api/entities/<code>` `{name, category}`, `POST /api/entities/<code>/merge` `{into, variant}`, `DELETE ...` | entities are the game objects (Barracks, Tank). An asset's `entity_name` and `category` always come from its entity; an unknown entity is created on first use (code from `entity`, else derived from `entity_name`). Rename/category change propagates to all its assets; merge moves assets (ids never change, `meta.original_entity` keeps the old code) |
| `GET/PUT/PATCH/DELETE /api/assets/<id>` | read, upsert/update fields, delete (with its files) |
| `PUT /api/assets/<id>/files/<kind>/<name>?label=&sort=&meta={json}` (raw body) or `POST /api/assets/<id>/files` (multipart: `file`, `kind`, `label`, `meta`) | upload a file. `kind` is `concept_image`, `model_image`, `model_glb`, `sprite_sheet`, `sprite_atlas`, `gif` or `other`. Same name replaces. |
| `DELETE /api/files/<file id>` | remove a file |
| `POST /api/assets/<id>/rating` `{stars: 0-5, voter}` | vote (0 clears) |
| `POST /api/assets/<id>/feedback` `{text, author}`, `DELETE /api/feedback/<id>` | feedback |
| `GET /api/feedback?status=open\|done\|wontfix&asset=&q=` | all feedback, newest first, with asset info and counts per status |
| `PATCH /api/feedback/<id>` `{status: open\|done\|wontfix, note}` | mark feedback as worked into the asset (`done`) or decided against (`wontfix`) |
| `PUT /api/collections/<slug>` `{title, description, generator, game, source, date, site_index, assets: [ids]}` | create or update a collection (`assets` replaces the membership). `date` is unix seconds or ISO (`2026-12-11`, `2026-12-11T06:30`, `...Z`); lists are newest first |
| `POST /api/collections` `{title, ...same fields}` | create without choosing a slug (made from the title); date defaults to now |
| `POST /api/collections/<slug>/assets` `{ids: []}` | add assets |
| `PUT /api/collections/<slug>/files/<path>?kind=picture\|download&caption=&assets=A,B&position=` (raw body) | upload a collection picture or download (a PDF). Without `kind` it is a file of the collection's static demo site. |
| `GET /api/collections`, `GET /api/collections/<slug>`, `DELETE ...`, `DELETE /api/pictures/<id>` | read and delete |
| `GET /files/<id>/<kind>/<name>`, `GET /thumb/<file id>?w=320` | file and thumbnail |
| `GET /files/_c/<slug>/<path>` | collection files; a demo site `site/index.html` is served here and may reference asset files relatively (`../../../<id>/<kind>/<name>`) |
| `GET /api/export` | everything as JSON |

Sprite sheets are PNGs with one row per facing (0 = up, then clockwise) and one column per frame; the player reads
`meta` = `{"team": "blue", "clip": "move", "frame": 128, "frames": 8, "facings": 8}` from the upload.

### Uploader CLI (no file access to the server needed)

```sh
python3 tools/gam_client.py --url https://assets.example.com --token-file ~/.config/gam/token import manifest.json --on-conflict rename
```

`tools/gam_client.py` is stdlib only; the manifest format is documented at the top of the script (assets with their files, collections with
pictures and an optional demo site). Re-running it is safe (`--on-conflict update` replaces fields and files of the same name).

### curl example

```sh
H="Authorization: Bearer $GAM_TOKEN"; U=http://localhost:8850
curl -H "$H" -H 'Content-Type: application/json' -d '{"id":"TNK-M2","name":"Tank","generator":"Z-Image-Turbo","concept_prompt":"..."}' $U/api/assets
curl -H "$H" -H 'Content-Type: image/png' --data-binary @tank.png "$U/api/assets/TNK-M2/files/concept_image/tank.png"
curl -H "$H" -H 'Content-Type: model/gltf-binary' --data-binary @tank.glb "$U/api/assets/TNK-M2/files/model_glb/tank.glb"
```

## Licence

MIT (`LICENSE`). `gam/static/vendor/model-viewer.min.js` is Apache-2.0 (`model-viewer.LICENSE`).
