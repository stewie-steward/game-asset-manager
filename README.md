# Game Asset Manager

A small web app to review generated game assets: browse them, vote (5 stars), leave feedback, look at the 3D model, play the
sprite animations and see where an asset was used. Software only: **no assets live in this repository**. Everything is stored in a
data folder (SQLite database plus plain files) and filled through an HTTP API, so it works on a server without file access.

- Backend: Python 3, Flask, SQLite (stdlib `sqlite3`). Pillow is optional and only makes thumbnails.
- Front end: one static page, vanilla JS, no build step. The 3D viewer is Google's `<model-viewer>` (Apache-2.0, vendored in `gam/static/vendor/`).

## Data model (2.0)

```
Universe      a style world (Medieval samurai, Futuristic samurai): description and a prompt addition; a variant belongs to at most one
Entity        one game object (Tank): name, category, description/brief, role, games, animation spec as text
 └ Variant    one design direction: concept picture + prompt/seed/generator (id like TNK-M2). status explore | picked | in build | released | rejected
    └ Build   one pipeline run of that variant (b1, b2, ...): pipeline version, config snapshot (team tint ...), status running | done | failed
       └ Stage output   what one stage of the Pipeline tab produced in that build: status pass | flag | fail | pending | skipped,
                        gate details (flags, scores as JSON), a note, and files (candidate pictures, model sheet, GLB, sprite sheets, QA report ...)
    └ Asset   the RELEASED sprite set of one build for one game; id `<variant>-b<n>[-<game>]` (e.g. `TNK-M2-b1-col-strat`). It is a view of the build's
              sprite/GIF/GLB files plus its own in-game pictures; only released builds are assets.
Board         a curated set of variants and pictures for review (1.x called it collection). No structural role.
```

Ratings (5 stars, one vote per voter name) and feedback belong to the **variant**; feedback can also point at one stage output ("comment on this output").
Stage ids are the ids of the Pipeline tab (`concept`, `sheet`, `mesh`, `compare`, `sprites`, `qa` ...); the server accepts other ids with a warning.
Variant ids and asset ids share one namespace (creating either checks the other).

## What it shows

- **Universes**: the style worlds, each with its description, prompt addition and variants grouped by entity. The entity page groups its variants by universe, Explore filters and groups by it.
  The prompt addition is stored and shown (with a copy button) for the generator prompt; the app never changes a variant's own prompt.
- **Entities** (home): cards with cover, variant count, released count. **Entity page**: brief, animation spec, usage per game, then a grid *variants x pipeline stages*
  (Kitsu style): every cell is a thumbnail of what the stage produced, framed in the colour of its gate result; a build selector per row; explore/rejected variants are hidden unless ticked.
- **Variant page**: concept and prompt, rating, status, build selector with **side-by-side compare** (b1 vs b3), the **stage timeline** (each stage with its gate flags and
  scores, candidate pictures with scores, model sheet, mesh seeds, GLB viewer, sprite player, QA report), a comment link per stage output, release button, boards, feedback.
- **Asset page**: the released sprite set with the player (team, clip, facing), GIFs, GLB viewer, iso pictures, in-game pictures.
- **Explore**: every variant, grouped and filtered (entity, status, generator, board, stage + gate result, rating, feedback, text), cards or rows with clickable stars.
- **Boards**, **Feedback** (all feedback newest first, status open / worked in / won't do, optional note), **Pipeline** (every stage box shows how many outputs exist and links to the list of them).
- Everything can be created in the app: **+ New entity**, **+ New variant** (entity and category with autocomplete or new; the id is generated `<ENTITY CODE>-<NNN>`), **+ New board**, edit forms.

## Upgrading from 1.x

Start the 2.0 image on a 1.x data folder and it migrates itself in one transaction at start (several gunicorn workers are safe): a backup of the old database goes to `<DATA>/backups/`,
**nothing is deleted**. Every 1.x asset becomes a variant with the same id (ratings, feedback, boards and board pictures keep pointing at it); its concept pictures stay on the variant,
everything else it had (3D model, sprites, GIFs, iso pictures) moves into a "legacy" build `b1` with stage outputs `mesh` / `sprites` and a released asset `<id>-b1`; files are moved with hard links
and the old `assets/` tree is removed only after the commit. Collections became boards (`/api/collections` still works), the entity of an asset is a table row (an asset without one gets a code from its id).
To clean a database afterwards (not run automatically): `python -m gam.admin keep-only --board SLUG [--data DIR] [--yes]` keeps only the variants on one board with their concept picture, ratings and
feedback and deletes everything else (variants, builds, assets, boards, files, thumbnails; it takes a backup first and prints a dry run without `--yes`).

## Pipeline tab

The **Pipeline** tab draws how assets are made in *your* installation (diagram, then documentation per stage). The content is one JSON document, so every
installation describes its own pipeline. It lives in `$DATA/pipeline.json` (or the file named by `PIPELINE_FILE`) and is read and replaced over the API:

```sh
python3 tools/gam_client.py --url https://assets.example.com --user NAME --password PW pipeline put pipeline.json     # or: pipeline get [file]
curl -X PUT -H 'Content-Type: application/json' -u NAME:PW --data-binary @pipeline.json https://assets.example.com/api/pipeline
```

`GET /api/pipeline` returns the document (`404` with a hint when none is set), `PUT` validates and replaces it (`400` with the reason when invalid; needs the token or basic auth like every write), `DELETE` removes it. It is also part of `GET /api/export`. `GET /api/health` shows `version` and `features`, so you can tell whether a server runs a version with this tab. `pipeline.example.json` is a generic starting point.

```json
{ "title": "...", "description": "markdown", "updated": "2026-12-19",
  "stages": [ { "id": "concept", "title": "Concept pictures", "summary": "one line shown in the box",
      "kind": "generate | process | review | gate | manual | output", "status": "live | planned | optional | manual | deprecated",
      "tool": "...", "runs_on": "...", "inputs": ["..."], "outputs": ["..."], "produces": ["concept_image", "model_glb", "sprite_sheet"],
      "docs": "markdown: paragraphs, - lists, 1. lists, ### headings, ``` code, `code`, **bold**, [text](https://...)",
      "links": [ { "label": "...", "url": "https://... | /path | #/route" } ] } ],
  "edges": [ { "from": "check", "to": "model", "label": "fail: new seed" } ],
  "sections": [ { "title": "Conventions", "body": "markdown" } ] }
```

Stage ids are unique (`[A-Za-z0-9._~-]`). `edges` is optional (default: the stages in order). Edges that point back to an earlier stage are drawn as dashed loops on the right, so retries and best-of-N loops are possible.
Planned stages are drawn with a dashed frame. All text is escaped, links must be `http(s)`, relative or `#`. Maximum 200 stages, 512 KB.

## Run it

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
DATA=./data .venv/bin/python -m gam.app          # http://localhost:8850
.venv/bin/python -m pytest tests                      # needs: pip install pytest
```

As a service (systemd user unit with gunicorn, starts at boot when `loginctl enable-linger` is on):

```sh
deploy/install-user-service.sh 8850 ~/.local/share/game-asset-manager
```

Environment variables:

| Variable | Default | Meaning |
|---|---|---|
| `DATA` | `./data` | data folder (`gam.sqlite`, `files/`, `collections/` (board pictures), `thumbs/`, `backups/`) |
| `PORT` | `8850` | listening port (dev server and Docker image). In Docker keep it and map the port from outside, e.g. `-p 80:8850` |
| `HOST` | `0.0.0.0` | bind address (only for `python -m gam.app`; the Docker image always binds all interfaces) |
| `BASIC_USER`, `BASIC_PASS` | empty | set **both** to put a login wall (HTTP basic auth) in front of the whole site: pages, files, thumbnails and API. The browser asks once. `/api/health` stays open for health checks. API clients use `curl -u user:pass`. Without them the app is open. |
| `WORKERS`, `THREADS` | `2`, `4` | gunicorn processes and threads (Docker image only) |
| `TOKEN` | empty | if set, every change (uploads, ratings, feedback) needs this token. Without it the app is open. |
| `PROTECT_READ` | off | `1` = reading needs the token too (the browser asks once and keeps a cookie) |
| `MAX_UPLOAD_MB` | `200` | largest single upload |
| `PIPELINE_FILE` | `$DATA/pipeline.json` | where the pipeline document of the Pipeline tab is stored |

If you host it on the internet, set `BASIC_USER`/`BASIC_PASS` (basic auth only protects you over HTTPS, so put it behind a TLS reverse proxy) or `TOKEN` (and `PROTECT_READ=1` for private assets) and put it behind HTTPS (a reverse proxy such as nginx or Caddy).
Back up the data folder; `GET /api/export` returns all metadata as JSON.

## Docker (compose or swarm)

Image: `ghcr.io/stewie-steward/game-asset-manager:latest` (linux/amd64 and linux/arm64), built by CI on every push to `main` (the package is private by default: make it public in the GitHub package settings, or `docker login ghcr.io`). Or build it yourself: `docker build -t game-asset-manager .`

```sh
docker run -d --name gam -p 8850:8850 -v gam_data:/data \
  -e BASIC_USER=stefan -e BASIC_PASS='a long password' ghcr.io/stewie-steward/game-asset-manager:latest
```

Compose or swarm: copy `stack.example.yml`, set `BASIC_USER` / `BASIC_PASS` in the environment (or an env file), then `docker compose -f stack.example.yml up -d` or `docker stack deploy -c stack.example.yml gam`.
To use another host port map it (`-p 80:8850`); leave the container's `PORT` alone. Run exactly **one replica** (SQLite on one volume). Everything lives in the volume `/data` (database and all files): back it up. TLS is the reverse proxy's job.
Moving an existing installation (keeps ratings, feedback, entities, in-app edits, which a manifest re-import would not): stop the old app, make a consistent copy of the database with `sqlite3 gam.sqlite ".backup copy.sqlite"`, then copy the data folder (`files/`, `collections/`, with the database as `gam.sqlite`) into the volume mounted at `/data`. The container runs as root, so bind mounts need no permission changes.
Fill a fresh instance from anywhere over HTTP, no file access needed: `URL=https://assets.example.com BASIC_USER=stefan BASIC_PASS=... python3 tools/gam_client.py import manifest.json` (`ping` checks the login).

## API

All responses are JSON. Send the token as `Authorization: Bearer <token>` (or header `X-GAM-Token`). Ids match `[A-Za-z0-9][A-Za-z0-9._~-]*`.

| Call | Purpose |
|---|---|
| `GET /api/health`, `GET /api/meta` | liveness (`version`, `features`: `pipeline`, `builds`, counts); filter values, entities with counts, boards, feedback counts, per-stage output counts |
| `GET /api/entities`, `GET /api/entities/<code>`, `PUT /api/entities/<code>` `{name, category, description, role, games[], anim_spec}`, `POST /api/entities/<code>/merge` `{into}`, `DELETE ...` | entities (game objects). `GET <code>` returns its variants with the build/stage summary used by the grid and the usage per game |
| `GET /api/universes`, `GET/PUT/PATCH/DELETE /api/universes/<slug>` `{name, description, prompt_addition}`, `POST /api/universes` (slug from the name) | universes. A variant takes `universe` (slug or name, empty = none); deleting a universe keeps its variants |
| `GET /api/variants?universe=<slug\|none>&q=&entity=&category=&generator=&status=&board=&stage=&stage_status=&has=build\|asset&min_rating=&unrated=1&with_feedback=1\|open&hide_inactive=1&sort=id\|rating\|newest` | list variants |
| `POST /api/variants` `{id, entity, entity_name, category, description, generator, style, seed, concept_prompt, status, parent, tags[], games[], meta{}, ...}` | create. **Without `id` the server generates `<ENTITY CODE>-<NNN>`**. Id taken: `409`, or `?on_conflict=update\|skip\|rename` |
| `GET/PUT/PATCH/DELETE /api/variants/<id>` | read (with files, ratings, feedback, builds with all stage outputs, boards, released assets), upsert/update, delete |
| `PUT /api/variants/<id>/files/<kind>/<name>?label=&sort=&meta={json}` (raw body) or `POST /api/variants/<id>/files` (multipart) | upload a file of the variant (the concept picture is kind `concept_image`) |
| `PUT /api/variants/<id>/builds/<n\|new>` `{status, pipeline_version, config{}, summary, stages: {<stage id>: {status, gate{}, note, summary}}}` | create or update a build (`new` = next number). Unknown stage ids are accepted, the answer lists `warnings` |
| `GET /api/variants/<id>/builds[/<n>]`, `DELETE /api/variants/<id>/builds/<n>` | read, delete (with its files) |
| `PUT /api/variants/<id>/builds/<n>/stages/<stage>/files/<kind>/<name>?label=&sort=&meta=` or `POST .../stages/<stage>/files` | upload a file of a stage output (creates the stage output when missing). Kinds are free words; `sprite_sheet` with `meta {team, clip, frame, frames, facings}` drives the player |
| `PUT/DELETE /api/variants/<id>/builds/<n>/stages/<stage>` | set or remove one stage output |
| `POST /api/variants/<id>/builds/<n>/release` `{game, name, notes}` | release the build as an asset for a game (`201`, or `created:false` when it already is) |
| `GET /api/assets[?game=&entity=&variant=]`, `GET/PATCH/DELETE /api/assets/<id>`, `PUT /api/assets/<id>/files/<kind>/<name>` | released assets (DELETE = unrelease). **1.x compatibility:** a variant id works in `GET/PATCH/PUT/DELETE /api/assets/<id>`, `POST /api/assets` (creates a variant), `/api/assets/<id>/rating`, `/feedback`, `/files/...` |
| `GET /api/stage-outputs?stage=&status=&variant=` | every output of a stage with variant, build and gate (the Pipeline tab links here) |
| `DELETE /api/files/<file id>` | remove a file |
| `POST /api/variants/<id>/rating` `{stars: 0-5, voter}` | vote (0 clears) |
| `POST /api/variants/<id>/feedback` `{text, author, stage_output_id \| (build, stage)}`, `DELETE /api/feedback/<id>` | feedback, optionally on one stage output |
| `GET /api/feedback?status=open\|done\|wontfix&variant=&q=` | all feedback, newest first, with variant info and counts; every item has `asset_id` (= `variant_id`), `status`, `note`, `stage`, `build` |
| `PATCH /api/feedback/<id>` `{status: open\|done\|wontfix, note}` | mark feedback as worked in (`done`) or decided against (`wontfix`) |
| `PUT /api/boards/<slug>` `{title, description, generator, game, source, date, site_index, variants: [ids]}`, `POST /api/boards` (slug from the title) | create or update a board (`variants` replaces the membership). `date` is unix seconds or ISO; lists are newest first |
| `POST /api/boards/<slug>/variants` `{ids: []}`, `DELETE /api/boards/<slug>/variants/<id>` | membership |
| `PUT /api/boards/<slug>/files/<path>?kind=picture\|download&caption=&variants=A,B&position=` (raw body) | upload a board picture or download. Without `kind` it is a file of the board's static demo site (`/files/_b/<slug>/site/index.html`) |
| `GET /api/boards`, `GET /api/boards/<slug>`, `DELETE ...`, `DELETE /api/pictures/<id>` | read and delete. `/api/collections...` is the 1.x alias of all board calls |
| `GET /files/<v\|s\|a>/<owner id>/<kind>/<name>`, `GET /thumb/<file id>?w=320` | files (v = variant, s = stage output id, a = asset) and thumbnails |
| `GET/PUT/DELETE /api/pipeline` | the pipeline document of the Pipeline tab (see above) |
| `GET /api/export` | everything as JSON |

Sprite sheets are PNGs with one row per facing (0 = up, then clockwise) and one column per frame; the player reads
`meta` = `{"team": "blue", "clip": "move", "frame": 128, "frames": 8, "facings": 8}` from the upload.

### Uploader CLI (no file access to the server needed)

```sh
python3 tools/gam_client.py --url https://assets.example.com --token-file ~/.config/gam/token import manifest.json --on-conflict rename
```

`tools/gam_client.py` is stdlib only; the manifest formats are documented at the top of the script. Besides `import` (variants and boards in bulk, re-running is safe with
`--on-conflict update`) it has the command for a pipeline run:

```sh
python3 tools/gam_client.py --url ... build put stage_manifest.json     # variant + build + one entry per stage (status, gate, files) in one go; --resume skips uploaded files
python3 tools/gam_client.py --url ... entity put TNK entity.json        # brief, role, games, animation spec
```

### curl example

```sh
H="Authorization: Bearer $TOKEN"; U=http://localhost:8850
curl -H "$H" -H 'Content-Type: application/json' -d '{"id":"TNK-M2","entity_name":"Tank","category":"Vehicle","generator":"Z-Image-Turbo","concept_prompt":"..."}' $U/api/variants
curl -H "$H" -H 'Content-Type: image/png' --data-binary @tank.png "$U/api/variants/TNK-M2/files/concept_image/tank.png"
curl -X PUT -H "$H" -H 'Content-Type: application/json' -d '{"pipeline_version":"v3","stages":{"mesh":{"status":"flag","gate":{"flags":["island"]}}}}' $U/api/variants/TNK-M2/builds/new
curl -H "$H" -H 'Content-Type: model/gltf-binary' --data-binary @tank.glb "$U/api/variants/TNK-M2/builds/1/stages/mesh/files/model_glb/tank.glb"
curl -H "$H" -H 'Content-Type: application/json' -d '{"game":"Col Strat"}' $U/api/variants/TNK-M2/builds/1/release
```

## Licence

MIT (`LICENSE`). `gam/static/vendor/model-viewer.min.js` is Apache-2.0 (`model-viewer.LICENSE`).
