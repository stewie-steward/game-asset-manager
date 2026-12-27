"use strict";
/* Game Asset Manager front end: vanilla JS, hash routing, no build step. */
const $app = document.getElementById("app");
const LS = {
  get(k, d) { try { const v = localStorage.getItem("gam." + k); return v === null ? d : JSON.parse(v); } catch (e) { return d; } },
  set(k, v) { try { localStorage.setItem("gam." + k, JSON.stringify(v)); } catch (e) { /* private mode */ } },
};
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const enc = encodeURIComponent;
let SESSION = { auth_required: false, authed: true };
let META = null;
const loadMeta = async (force) => { if (force || !META) META = await api("/api/meta"); return META; };

async function api(path, opts = {}) {
  const o = { headers: {}, ...opts };
  if (o.json !== undefined) { o.body = JSON.stringify(o.json); o.headers["Content-Type"] = "application/json"; delete o.json; }
  const r = await fetch(path, o);
  if (r.status === 401) { await unlock(); return api(path, opts); }
  const t = await r.text();
  let d; try { d = t ? JSON.parse(t) : {}; } catch (e) { d = { error: t }; }
  if (!r.ok) throw new Error(d.error || r.statusText);
  return d;
}

async function unlock() {
  const t = prompt("This server needs an access token for changes:");
  if (!t) throw new Error("no token");
  const r = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ token: t }) });
  if (!r.ok) { alert("Wrong token"); throw new Error("wrong token"); }
  SESSION.authed = true; renderWho();
}
function renderWho() {
  const b = document.getElementById("unlock");
  b.hidden = !(SESSION.auth_required && !SESSION.authed);
  const who = document.getElementById("who");
  who.innerHTML = `<label class="small">Voter <input type="text" id="voter" size="8" value="${esc(voter())}" title="Name used for your ratings and feedback"></label>`;
  document.getElementById("voter").onchange = (e) => LS.set("voter", e.target.value.trim() || "me");
}
const voter = () => LS.get("voter", "me");
document.getElementById("unlock").onclick = () => unlock().catch(() => {});

/* ---------- shared bits ---------- */
function stars(avg, edit, mine, noid) {
  const v = edit ? (mine || 0) : Math.round(avg || 0);
  let h = `<span class="stars${edit ? " edit" : ""}" ${edit && !noid ? 'id="starEdit"' : ""} data-mine="${mine || 0}">`;
  for (let i = 1; i <= 5; i++) h += `<span data-s="${i}" class="${i <= v ? "f" : ""}">&#9733;</span>`;
  return h + "</span>";
}
function ratingLine(r) {
  return r.count ? `${stars(r.avg)} <span class="avg">${r.avg.toFixed(1)} (${r.count})</span>` : `<span class="avg">not rated</span>`;
}
const lightbox = document.getElementById("lightbox");
lightbox.onclick = () => (lightbox.hidden = true);
document.addEventListener("keydown", (e) => { if (e.key === "Escape") lightbox.hidden = true; });
function zoom(url) { lightbox.querySelector("img").src = url; lightbox.hidden = false; }
document.addEventListener("click", (e) => {
  const z = e.target.closest("[data-zoom]");
  if (z) { e.preventDefault(); zoom(z.dataset.zoom); }
});
function setNav(n) { document.querySelectorAll("header nav a").forEach((a) => a.classList.toggle("on", a.dataset.nav === n)); }
function fmtDate(ts) { return ts ? new Date(ts * 1000).toLocaleString() : ""; }
function fmtDay(ts) { return ts ? new Date(ts * 1000).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" }) + " " + new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : ""; }
function toLocalInput(ts) { const d = new Date((ts || Date.now() / 1000) * 1000), p = (n) => String(n).padStart(2, "0"); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`; }
const natural = (a, b) => String(a).localeCompare(String(b), undefined, { numeric: true });
const toast = (msg, bad) => { const t = document.getElementById("toast"); t.textContent = msg; t.className = bad ? "bad" : ""; t.hidden = false; clearTimeout(toast.tm); toast.tm = setTimeout(() => (t.hidden = true), 3500); };

/* ---------- navigation: history, scroll position, stale renders ---------- */
history.scrollRestoration = "manual";   // we restore the position ourselves (the page is rendered async, the browser would restore too early)
let ROUTE_SEQ = 0;                       // a page whose number is no longer current must not paint (slow response after the user moved on)
const SCROLL = {};                       // hash -> scrollY, so Back returns to the same spot in a long list
let PUSHING = false;                     // true when the hash changed by a click or code (a new history entry), false for Back/Forward
let IDX = -1; const HIST = [];           // position in the browser history (history.state.i) and the hash seen there
window.addEventListener("scroll", () => { SCROLL[location.hash || "#/"] = window.scrollY; }, { passive: true });
document.addEventListener("click", (e) => { if (e.target.closest && e.target.closest('a[href^="#/"]')) PUSHING = true; }, true);
function go(hash, replace) {
  PUSHING = true; SCROLL[location.hash || "#/"] = window.scrollY;
  if (replace) { history.replaceState(history.state, "", hash); route(); } else location.hash = hash;
}
function trackHistory() {
  let i = history.state && typeof history.state.i === "number" ? history.state.i : null;
  if (i === null) { i = IDX + 1; history.replaceState({ i }, ""); HIST.length = i; }   // a new entry: forward entries are gone
  HIST[i] = location.hash || "#/"; IDX = i;
}
// "back to the list" goes Back when the list is the previous entry (no duplicate entries), else navigates there
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-back]"); if (!b) return;
  const target = b.getAttribute("href");
  if (HIST[IDX - 1] === target) { e.preventDefault(); PUSHING = false; history.back(); }
});
// prev/next in an asset list replace the entry, so Back leaves the asset instead of walking through every neighbour
document.addEventListener("click", (e) => {
  const s = e.target.closest("[data-step]"); if (!s) return;
  e.preventDefault(); go(s.getAttribute("href"), true);
});
function listContext(ids, origin, label) { try { sessionStorage.setItem("gam.list", JSON.stringify({ ids, origin, label })); } catch (e) { /* ignore */ } }
function getContext() { try { const c = JSON.parse(sessionStorage.getItem("gam.list") || "null"); return c && Array.isArray(c.ids) ? c : { ids: [], origin: "#/entities", label: "Entities" }; } catch (e) { return { ids: [], origin: "#/entities", label: "Entities" }; } }

async function refreshBadge() {
  try {
    const m = await loadMeta(true);
    const n = (m.feedback || {}).open || 0;
    const el = document.getElementById("fbBadge"); el.textContent = n; el.hidden = !n;
  } catch (e) { /* ignore */ }
}

/* ---------- 2.0 shared bits: pipeline stage titles, status chips, gate details, file figures ---------- */
let PIPE = null;
async function loadPipe(force) {
  if (PIPE && !force) return PIPE;
  try { PIPE = await api("/api/pipeline"); } catch (e) { PIPE = { stages: [] }; }
  return PIPE;
}
const stageDef = (id) => (PIPE && PIPE.stages.find((s) => s.id === id)) || { id, title: id };
const stageOrder = (ids) => { const o = (PIPE ? PIPE.stages : []).map((s) => s.id); return [...new Set(ids)].sort((a, b) => { const x = o.indexOf(a), y = o.indexOf(b); return (x < 0 ? 999 : x) - (y < 0 ? 999 : y) || a.localeCompare(b); }); };
const stChip = (s) => `<span class="chip st-${esc(s)}">${esc(s)}</span>`;
const VSTATUS = ["explore", "picked", "in build", "released", "rejected"];
const vChip = (s) => `<span class="chip vs-${esc((s || "explore").replace(" ", "-"))}">${esc(s || "explore")}</span>`;
const fmtVal = (v) => typeof v === "number" ? (Number.isInteger(v) ? String(v) : String(Math.round(v * 1000) / 1000)) : typeof v === "object" && v !== null ? JSON.stringify(v) : String(v);
function gateHtml(g) {
  g = g || {}; const flags = g.flags || [];
  const rest = Object.entries(g).filter(([k, v]) => k !== "flags" && v !== null && v !== "" && !(Array.isArray(v) && !v.length));
  return `${flags.length ? `<div class="chips">${flags.map((f) => `<span class="chip flag" title="gate flag">${esc(f)}</span>`).join("")}</div>` : ""}
    ${rest.length ? `<dl class="kv gate">${rest.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${typeof v === "object" && !Array.isArray(v) ? Object.entries(v).map(([a, b]) => `${esc(a)}: ${esc(fmtVal(b))}`).join(", ") : esc(Array.isArray(v) ? v.map(fmtVal).join(", ") : fmtVal(v))}</dd>`).join("")}</dl>` : ""}`;
}
const isImg = (f) => (f.mime || "").startsWith("image/");
function figures(files, w) {
  const imgs = files.filter((f) => isImg(f) && f.kind !== "sprite_sheet" && f.kind !== "sprite_atlas" && f.kind !== "gif");
  const gifs = files.filter((f) => f.kind === "gif");
  const sheets = files.filter((f) => f.kind === "sprite_sheet");
  const other = files.filter((f) => !isImg(f) || f.kind === "sprite_atlas");
  const cap = (f) => `${esc(f.label || f.name)}${f.meta && f.meta.score !== undefined ? ` <b>${esc(fmtVal(f.meta.score))}</b>` : ""}${f.meta && f.meta.flags && f.meta.flags.length ? ` <span class="flagtxt">${esc(f.meta.flags.join(", "))}</span>` : ""}`;
  return `${imgs.length ? `<div class="figs">${imgs.map((f) => `<figure><img loading="lazy" src="${f.thumb}?w=${w || 420}" data-zoom="${f.url}" alt="${esc(f.name)}"><figcaption>${cap(f)}</figcaption></figure>`).join("")}</div>` : ""}
    ${gifs.length ? `<div class="gifs" style="margin-top:8px">${gifs.map((f) => `<figure><img loading="lazy" src="${f.url}" alt="${esc(f.name)}"><figcaption>${esc(f.label || f.name)}</figcaption></figure>`).join("")}</div>` : ""}
    ${sheets.length ? `<div class="sheetbox" data-sheets="${sheets.map((f) => f.id).join(",")}"></div><div class="thumbs" style="margin-top:8px">${sheets.map((f) => `<a href="${f.url}" data-zoom="${f.url}"><img src="${f.thumb}?w=420" alt="${esc(f.name)}" title="${esc(f.label || f.name)}" style="height:90px"></a>`).join("")}</div>` : ""}
    ${other.length ? `<div class="chips" style="margin-top:8px">${other.map((f) => f.kind === "model_glb" ? `<button class="primary" data-glb="${f.id}">3D viewer (${(f.size / 1048576).toFixed(1)} MB)</button> <a class="chip" href="${f.url}" download>${esc(f.name)}</a>` : `<a class="chip" href="${f.url}" target="_blank" rel="noopener">${esc(f.label || f.name)}</a>`).join(" ")}</div><div class="glbbox"></div>` : ""}`;
}
/* after rendering figures(): start sprite players and wire the 3D viewer buttons inside `root` */
function wireFigures(root, filesById) {
  root.querySelectorAll("[data-sheets]").forEach((b) => { const sh = b.dataset.sheets.split(",").map((i) => filesById[i]).filter(Boolean); sheetPlayer(sh, b); });
  root.querySelectorAll("[data-glb]").forEach((b) => { b.onclick = () => { const f = filesById[b.dataset.glb]; const box = b.closest(".stagebody, section, .cmpcol, body").querySelector(".glbbox"); loadViewer(f, f.name, box); }; });
}

/* ---------- entities ---------- */
async function pageEntities(my) {
  setNav("entities");
  const d = await api("/api/entities"); if (my !== ROUTE_SEQ) return;
  const groups = new Map();
  d.items.forEach((e) => { const k = e.category || "(no category)"; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(e); });
  const card = (e) => `<a class="card" href="#/entity/${enc(e.code)}"><div class="img">${e.cover ? `<img loading="lazy" src="${e.cover}" alt="">` : `<span class="small">no picture</span>`}</div>
    <div class="meta"><span class="id" style="font-family:inherit">${esc(e.name)}</span><span class="sub">${esc(e.code)}${e.role ? " &middot; " + esc(e.role) : ""}</span><span class="sub">${e.variant_count} variant${e.variant_count === 1 ? "" : "s"} &middot; ${e.released_count} released</span></div></a>`;
  $app.innerHTML = `<div class="bar"><b>Entities</b><a class="btn primary" href="#/new-entity">+ New entity</a><span class="small">${d.items.length} game objects. Open one for its variants (design directions) and what the pipeline made of each.</span></div>` +
    ([...groups.keys()].sort(natural).map((k) => `<h2 class="group">${esc(k)} <small>${groups.get(k).length}</small></h2><div class="grid" style="--card:200px">${groups.get(k).map(card).join("")}</div>`).join("") || `<div class="empty">No entities yet. <a href="#/new-entity">Create one</a> or upload a build through the API.</div>`);
  restoreScroll();
}

const SHOWALL = { v: LS.get("showall", false) };
async function pageEntity(my, code) {
  setNav("entities");
  let e;
  try { [e] = await Promise.all([api("/api/entities/" + enc(code)), loadPipe()]); }
  catch (err) { if (my !== ROUTE_SEQ) return; $app.innerHTML = `<div class="empty">Entity not found: ${esc(code)}. <a href="#/entities">Back</a></div>`; return; }
  if (my !== ROUTE_SEQ) return;
  const hidden = e.variants.filter((v) => v.status === "explore" || v.status === "rejected");
  const vs = SHOWALL.v ? e.variants : e.variants.filter((v) => v.status !== "explore" && v.status !== "rejected");
  const cols = stageOrder(e.stages);
  const sel = {};   // variant -> build index shown in its row
  vs.forEach((v) => { sel[v.id] = v.builds.length - 1; });
  const rowHtml = (v) => {
    const b = v.builds[sel[v.id]];
    const cells = cols.map((s) => { const o = b && b.stages[s]; return `<td>${o ? `<a class="cell st-${esc(o.status)}" href="#/variant/${enc(v.id)}?build=${b.n}#stage-${enc(s)}" title="${esc(stageDef(s).title)}: ${esc(o.status)}">${o.thumb ? `<img loading="lazy" src="${o.thumb}?w=160" alt="">` : `<span>${esc(o.status)}</span>`}</a>` : `<span class="cell empty-cell"></span>`}</td>`; }).join("");
    return `<th class="vhead"><a href="#/variant/${enc(v.id)}"><div class="vthumb">${v.concept_thumb ? `<img loading="lazy" src="${v.concept_thumb}?w=200" alt="">` : ""}</div></a>
      <div><a href="#/variant/${enc(v.id)}"><b class="mono">${esc(v.id)}</b></a> ${vChip(v.status)}<div class="small">${esc([v.generator, v.style].filter(Boolean).join(" / "))}</div>
      <div>${ratingLine(v.rating)}${v.feedback_count ? ` <span class="avg" title="feedback entries">&#128172; ${v.feedback_count}${v.feedback_open ? ` (${v.feedback_open} open)` : ""}</span>` : ""}</div>
      ${v.builds.length > 1 ? `<label class="small">Build <select data-build="${esc(v.id)}">${v.builds.map((x, i) => `<option value="${i}" ${i === sel[v.id] ? "selected" : ""}>b${x.n}${x.status !== "done" ? " (" + x.status + ")" : ""}</option>`).join("")}</select></label>` : b ? `<span class="small">build b${b.n}</span>` : `<span class="small">no build yet</span>`}
      ${v.assets.length ? `<div class="chips">${v.assets.map((a) => `<a class="chip" href="#/asset/${enc(a.id)}">${esc(a.game || "released")} b${a.build}</a>`).join("")}</div>` : ""}</div></th>${cells}`;
  };
  const usage = Object.entries(e.usage || {});
  const byUni = new Map();   // universe name -> variants; "no universe" last
  [...vs].sort((a, b) => (!a.universe_name - !b.universe_name) || natural(a.universe_name || "", b.universe_name || "")).forEach((v) => {
    const k = v.universe || ""; if (!byUni.has(k)) byUni.set(k, []); byUni.get(k).push(v); });
  const uniRow = (slug, list) => byUni.size === 1 && !slug ? "" : `<tr class="unirow"><th colspan="${cols.length + 1}">${slug ? `<a href="#/universe/${enc(slug)}">${esc(list[0].universe_name)}</a>` : "No universe"} <small>${list.length}</small></th></tr>`;
  listContext([...byUni.values()].flat().map((v) => v.id), "#/entity/" + enc(code), e.name);
  $app.innerHTML = `<div class="navrow"><a href="#/entities" data-back>&larr; Entities</a></div>
  <section class="box"><div class="head"><div class="headtxt"><h1 style="margin:0 0 6px">${esc(e.name)}</h1>
    <div class="chips"><span class="chip">${esc(e.code)}</span>${e.category ? `<span class="chip">${esc(e.category)}</span>` : ""}${e.role ? `<span class="chip">${esc(e.role)}</span>` : ""}${(e.games || []).map((g) => `<span class="chip" title="game it is used in">${esc(g)}</span>`).join("")}</div></div>
    <div class="row"><a class="btn" href="#/entity/${enc(code)}/edit">Edit</a><a class="btn primary" href="#/new-variant?entity=${enc(e.name)}">+ New variant</a></div></div>
    ${e.description ? `<p style="margin:10px 0 0">${esc(e.description).replace(/\n/g, "<br>")}</p>` : `<p class="small">No brief yet. <a href="#/entity/${enc(code)}/edit">Add a description</a>.</p>`}
    ${e.anim_spec ? `<details style="margin-top:8px"><summary><b>Animation spec</b> <span class="small">what each clip has to show</span></summary><div class="prompt" style="margin-top:6px">${esc(e.anim_spec)}</div></details>` : ""}
    ${usage.length ? `<div style="margin-top:8px"><b>Used in</b> ${usage.map(([g, ids]) => `<span class="chip">${esc(g)}: ${ids.map((i) => `<a href="#/asset/${enc(i)}">${esc(i)}</a>`).join(", ")}</span>`).join(" ")}</div>` : `<div class="small" style="margin-top:8px">No released asset yet.</div>`}</section>
  <div class="bar" style="margin-top:14px"><b>Variants</b><span class="small">${vs.length} shown</span>
    ${hidden.length ? `<label class="small"><input type="checkbox" id="showAll" ${SHOWALL.v ? "checked" : ""}> also show explore / rejected (${hidden.length})</label>` : ""}
    <span class="small">Columns are the pipeline stages; the picture is what the stage produced, the frame colour its gate result (<span class="chip st-pass">pass</span> <span class="chip st-flag">flag</span> <span class="chip st-fail">fail</span> <span class="chip st-pending">pending</span>).</span></div>
  ${vs.length ? `<div class="vwrap"><table class="vgrid"><thead><tr><th>Variant</th>${cols.map((s) => `<th class="sh"><a href="#/stage/${enc(s)}" title="all outputs of this stage">${esc(stageDef(s).title)}</a></th>`).join("")}</tr></thead>
    <tbody>${[...byUni].map(([slug, list]) => uniRow(slug, list) + list.map((v) => `<tr data-vid="${esc(v.id)}">${rowHtml(v)}</tr>`).join("")).join("")}</tbody></table></div>` : `<div class="empty">No variants to show. ${hidden.length ? "Tick the box above to see the explore/rejected ones, or " : ""}<a href="#/new-variant?entity=${enc(e.name)}">create a variant</a>.</div>`}
  ${!cols.length && vs.length ? `<p class="small">No pipeline build for these variants yet. A build is created by <code>tools/gam_client.py build put manifest.json</code> (see the README).</p>` : ""}`;
  const sa = document.getElementById("showAll");
  if (sa) sa.onchange = () => { SHOWALL.v = sa.checked; LS.set("showall", sa.checked); pageEntity(++ROUTE_SEQ, code); };
  $app.onchange = (ev) => {
    const s = ev.target.closest("select[data-build]"); if (!s) return;
    const v = vs.find((x) => x.id === s.dataset.build); sel[v.id] = +s.value;
    const tr = s.closest("tr"); tr.innerHTML = rowHtml(v);
  };
  restoreScroll();
}

async function pageEntityForm(my, code) {
  setNav("entities");
  const m = await loadMeta(true); if (my !== ROUTE_SEQ) return;
  let e = { code: "", name: "", category: "", description: "", role: "", games: [], anim_spec: "" };
  if (code) { try { e = await api("/api/entities/" + enc(code)); } catch (err) { $app.innerHTML = `<div class="empty">Entity not found.</div>`; return; } }
  $app.innerHTML = `<div class="navrow"><a href="${code ? "#/entity/" + enc(code) : "#/entities"}" data-back>&larr; ${code ? esc(e.name) : "Entities"}</a></div>
  <form class="box form" id="eform"><h1 style="margin:0 0 10px">${code ? "Edit " + esc(e.name) : "New entity"}</h1>
    <div class="cols"><label>Name<input type="text" id="eName" required value="${esc(e.name)}" placeholder="e.g. Tank"></label>
      <label>Code <input type="text" id="eCode" value="${esc(e.code)}" ${code ? "readonly" : ""} pattern="[A-Za-z0-9][A-Za-z0-9._~\\-]{0,30}" placeholder="auto from the name"></label>
      <label>Category <input type="text" id="eCat" list="dlCat" value="${esc(e.category || "")}"></label></div>
    <datalist id="dlCat">${m.categories.map((c) => `<option value="${esc(c)}">`).join("")}</datalist>
    <label>Brief / description<textarea id="eDesc" rows="4" placeholder="What is this game object, what is it for, what must it look like?">${esc(e.description || "")}</textarea></label>
    <div class="cols"><label>Role in the game<input type="text" id="eRole" value="${esc(e.role || "")}" placeholder="e.g. main battle unit"></label>
      <label>Games it is used in <span class="small">(comma separated)</span><input type="text" id="eGames" value="${esc((e.games || []).join(", "))}"></label></div>
    <label>Animation spec <span class="small">(readable text: one line per clip, what it has to show)</span><textarea id="eAnim" rows="7">${esc(e.anim_spec || "")}</textarea></label>
    <div class="row"><button class="primary" type="submit">${code ? "Save" : "Create entity"}</button><a class="btn" href="${code ? "#/entity/" + enc(code) : "#/entities"}" data-back>Cancel</a><span class="small" id="eMsg"></span></div></form>`;
  document.getElementById("eform").onsubmit = async (ev) => {
    ev.preventDefault();
    const v = (i) => document.getElementById(i).value.trim();
    const name = v("eName"); let c = code || v("eCode");
    if (!c) c = (name.match(/[A-Za-z0-9]+/g) || []).length > 1 ? name.match(/[A-Za-z0-9]+/g).map((w) => w[0]).join("").toUpperCase() : name.replace(/[^A-Za-z0-9]/g, "").slice(0, 4).toUpperCase();
    const body = { name, category: v("eCat") || null, description: v("eDesc") || null, role: v("eRole") || null, games: v("eGames") ? v("eGames").split(",").map((x) => x.trim()).filter(Boolean) : [], anim_spec: document.getElementById("eAnim").value.trim() || null };
    try { await api("/api/entities/" + enc(c), { method: "PUT", json: body }); META = null; toast("saved"); go("#/entity/" + enc(c), true); }
    catch (err) { const mm = document.getElementById("eMsg"); mm.textContent = "error: " + err.message; mm.style.color = "var(--bad)"; }
  };
}

/* ---------- universes: the style worlds variants belong to ---------- */
async function pageUniverses(my) {
  setNav("universes");
  const d = await api("/api/universes"); if (my !== ROUTE_SEQ) return;
  const card = (u) => `<a class="card" href="#/universe/${enc(u.slug)}"><div class="img">${u.cover ? `<img loading="lazy" src="${u.cover}" alt="">` : `<span class="small">no picture</span>`}</div>
    <div class="meta"><span class="id" style="font-family:inherit">${esc(u.name)}</span><span class="sub" title="${esc(u.description || "")}">${esc(u.description || "")}</span><span class="sub">${u.variant_count} variant${u.variant_count === 1 ? "" : "s"} of ${u.entity_count} entities</span></div></a>`;
  $app.innerHTML = `<div class="bar"><b>Universes</b><a class="btn primary" href="#/new-universe">+ New universe</a><span class="small">The style worlds variants belong to.${d.unassigned ? ` ${d.unassigned} variants are in no universe yet.` : ""}</span></div>` +
    (d.items.length ? `<div class="grid" style="--card:240px">${d.items.map(card).join("")}</div>` : `<div class="empty">No universes yet. <a href="#/new-universe">Create one</a>.</div>`);
  restoreScroll();
}

async function pageUniverse(my, slug) {
  setNav("universes");
  let u;
  try { u = await api("/api/universes/" + enc(slug)); }
  catch (err) { if (my !== ROUTE_SEQ) return; $app.innerHTML = `<div class="empty">Universe not found: ${esc(slug)}. <a href="#/universes">Back</a></div>`; return; }
  if (my !== ROUTE_SEQ) return;
  const groups = new Map();
  u.variants.forEach((v) => { const k = v.entity_name || v.entity; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(v); });
  const names = [...groups.keys()].sort(natural);
  listContext(names.flatMap((n) => groups.get(n).map((v) => v.id)), "#/universe/" + enc(slug), u.name);
  const card = (v) => `<a class="card" href="#/variant/${enc(v.id)}"><div class="img">${v.concept_thumb ? `<img loading="lazy" src="${v.concept_thumb}" alt="${esc(v.id)}">` : `<span class="small">no picture</span>`}</div>
    <div class="meta"><span class="id">${esc(v.id)}</span><span>${ratingLine(v.rating)}</span><div class="badges">${vChip(v.status)}</div></div></a>`;
  $app.innerHTML = `<div class="navrow"><a href="#/universes" data-back>&larr; Universes</a></div>
  <section class="box"><div class="head"><div class="headtxt"><h1 style="margin:0 0 6px">${esc(u.name)}</h1><span class="small">${u.variants.length} variants of ${names.length} entities</span></div>
    <div class="row"><a class="btn" href="#/universe/${enc(slug)}/edit">Edit</a><a class="btn primary" href="#/new-variant?universe=${enc(slug)}">+ New variant</a></div></div>
    <p style="margin:10px 0 0">${u.description ? esc(u.description).replace(/\n/g, "<br>") : `<span class="small">No description yet.</span>`}</p>
    <div class="row" style="margin-top:10px"><b>Prompt addition</b> ${u.prompt_addition ? `<button class="ghost" id="uCopy">Copy</button>` : ""}</div>${u.prompt_addition ? `<div class="prompt">${esc(u.prompt_addition)}</div>` : `<div class="small">none</div>`}</section>
  ${names.map((n) => `<h2 class="group">${esc(n)} <small>${groups.get(n).length}</small></h2><div class="grid">${groups.get(n).map(card).join("")}</div>`).join("") || `<div class="empty">No variants in this universe yet.</div>`}`;
  const cp = document.getElementById("uCopy");
  if (cp) cp.onclick = () => { navigator.clipboard?.writeText(u.prompt_addition); cp.textContent = "Copied"; };
  restoreScroll();
}

async function pageUniverseForm(my, slug) {
  setNav("universes");
  let u = { name: "", description: "", prompt_addition: "" };
  if (slug) { try { u = await api("/api/universes/" + enc(slug)); } catch (err) { $app.innerHTML = `<div class="empty">Universe not found.</div>`; return; } }
  if (my !== ROUTE_SEQ) return;
  const back = slug ? "#/universe/" + enc(slug) : "#/universes";
  $app.innerHTML = `<div class="navrow"><a href="${back}" data-back>&larr; ${slug ? esc(u.name) : "Universes"}</a></div>
  <form class="box form" id="uform"><h1 style="margin:0 0 10px">${slug ? "Edit " + esc(u.name) : "New universe"}</h1>
    <label>Name<input type="text" id="uName" required value="${esc(u.name)}" placeholder="e.g. Medieval samurai"></label>
    <label>Description<textarea id="uDesc" rows="4" placeholder="What world is this, what does it look like?">${esc(u.description || "")}</textarea></label>
    <label><span>Prompt addition <span class="small">(the words added to a generator prompt so a picture fits this world)</span></span><textarea id="uPrompt" rows="5">${esc(u.prompt_addition || "")}</textarea></label>
    <div class="row"><button class="primary" type="submit">${slug ? "Save" : "Create universe"}</button><a class="btn" href="${back}" data-back>Cancel</a>${slug ? `<button type="button" class="ghost" id="uDel">Delete</button>` : ""}<span class="small" id="uMsg"></span></div></form>`;
  const fail = (err) => { const m = document.getElementById("uMsg"); m.textContent = "error: " + err.message; m.style.color = "var(--bad)"; };
  document.getElementById("uform").onsubmit = async (ev) => {
    ev.preventDefault();
    const v = (i) => document.getElementById(i).value.trim();
    const body = { name: v("uName"), description: v("uDesc"), prompt_addition: v("uPrompt") };
    try { const r = await api(slug ? "/api/universes/" + enc(slug) : "/api/universes", { method: slug ? "PUT" : "POST", json: body }); META = null; toast("saved"); go("#/universe/" + enc(r.slug), true); }
    catch (err) { fail(err); }
  };
  const del = document.getElementById("uDel");
  if (del) del.onclick = async () => {
    if (!confirm(`Delete the universe ${u.name}? Its variants stay, without a universe.`)) return;
    try { await api("/api/universes/" + enc(slug), { method: "DELETE" }); META = null; toast("deleted"); go("#/universes", true); } catch (err) { fail(err); }
  };
}

/* ---------- variant page: header, concept, builds, stage timeline, feedback ---------- */
async function pageVariant(my, id) {
  setNav("entities");
  let v;
  try { [v] = await Promise.all([api("/api/variants/" + enc(id)), loadPipe(), loadMeta()]); }
  catch (e) { if (my !== ROUTE_SEQ) return; $app.innerHTML = `<div class="empty">Variant not found: ${esc(id)}. <a href="#/entities">Back</a></div>`; return; }
  if (my !== ROUTE_SEQ) return;
  const ctx = getContext(), ix = ctx.ids.indexOf(id);
  const prev = ix > 0 ? ctx.ids[ix - 1] : null, next = ix >= 0 && ix < ctx.ids.length - 1 ? ctx.ids[ix + 1] : null;
  const origin = ix >= 0 ? ctx.origin : "#/entity/" + enc(v.entity), label = ix >= 0 ? ctx.label : v.entity_name || v.entity;
  const q = new URLSearchParams((location.hash.split("?")[1] || "").split("#")[0]);
  const bn = +q.get("build") || (v.builds.length ? v.builds[v.builds.length - 1].n : 0), cmp = +q.get("cmp") || 0;
  const build = v.builds.find((b) => b.n === bn), cbuild = v.builds.find((b) => b.n === cmp);
  const mine = (v.ratings.find((r) => r.voter === voter()) || {}).stars || 0;
  const concept = v.files.filter((f) => f.kind === "concept_image");
  const parent = v.parent;
  const kv = [["Entity", { href: "#/entity/" + enc(v.entity), text: `${v.entity_name || v.entity} (${v.entity})` }], ["Category", v.category], ["Universe", v.universe_info ? { href: "#/universe/" + enc(v.universe), text: v.universe_info.name } : ""], ["Generator", v.generator], ["Style / LoRA", v.style], ["Label", v.label], ["Seed", v.seed],
    ["Parent variant", parent ? { href: "#/variant/" + enc(parent), text: parent } : ""], ["Source", v.source], ["Original code", v.original_code], ["Original entity", v.meta && v.meta.original_entity ? `${v.meta.original_entity.name} (${v.meta.original_entity.code})` : ""],
    ["Games", (v.games || []).join(", ")], ["Created", fmtDate(v.created_at)]].filter(([, x]) => x);
  const copy = (t) => `<button class="ghost" data-copy="${esc(t)}">Copy</button>`;
  const inB = new Set(v.boards.map((c) => c.slug));
  const stageComments = v.feedback.filter((f) => f.stage);
  const stageCard = (s, b) => {
    const d = stageDef(s.stage), com = v.feedback.filter((f) => f.stage_output_id === s.id);
    return `<section class="box stage st-${esc(s.status)}" id="stage-${esc(s.stage)}" data-so="${s.id}"><div class="stagehead"><h3 style="margin:0">${esc(d.title)} ${stChip(s.status)} ${d.status === "planned" ? `<span class="badge">planned</span>` : ""}</h3>
      <span class="small">${esc(s.stage)}${s.updated_at ? " &middot; " + fmtDate(s.updated_at) : ""}</span></div>
      ${s.summary ? `<p class="small" style="margin:4px 0">${esc(s.summary)}</p>` : ""}${gateHtml(s.gate)}${s.note ? `<p style="margin:6px 0"><b>Note:</b> ${esc(s.note)}</p>` : ""}
      <div class="stagebody">${figures(s.files)}</div>
      <div class="stagecom">${com.map((f) => `<div class="fb${f.status !== "open" ? " done" : ""}" data-fbrow><small>${esc(f.author || "me")} &middot; ${fmtDate(f.ts)}</small> ${fbSelect(f)}<div>${esc(f.text)}</div>${f.note ? `<div class="small">Note: ${esc(f.note)}</div>` : ""}</div>`).join("")}
        <a href="#" class="small" data-comment="${s.id}" onclick="return false">+ comment on this output</a></div></section>`;
  };
  const missing = build && PIPE ? PIPE.stages.filter((s) => (s.status === "live" || !s.status) && !build.stages.some((x) => x.stage === s.id) && s.kind !== "manual").map((s) => s.title) : [];
  let buildHtml = "";
  if (!v.builds.length) buildHtml = `<section class="box"><h3>Builds</h3><p class="small">No pipeline run for this variant yet. A build (b1, b2, ...) is one run of the pipeline on this concept; it appears here with the output of every stage. Create it with <code>python3 run_unit.py ${esc(v.entity)} --concept ...</code> and <code>tools/gam_client.py build put manifest.json</code>.</p></section>`;
  else {
    const bsel = (cur, name) => `<select data-bsel="${name}">${name === "cmp" ? `<option value="0">none</option>` : ""}${v.builds.filter((b) => name !== "cmp" || b.n !== bn).map((b) => `<option value="${b.n}" ${b.n === cur ? "selected" : ""}>b${b.n} ${b.status !== "done" ? "(" + b.status + ") " : ""}${esc(b.pipeline_version || "")}</option>`).join("")}</select>`;
    const info = (b) => `<dl class="kv"><dt>Pipeline</dt><dd>${esc(b.pipeline_version || "")}</dd><dt>Status</dt><dd>${esc(b.status)}</dd><dt>Run</dt><dd>${fmtDate(b.created_at)}</dd>${Object.entries(b.config || {}).map(([k, x]) => `<dt>${esc(k)}</dt><dd>${esc(fmtVal(x))}</dd>`).join("")}</dl>${b.summary ? `<p class="small">${esc(b.summary)}</p>` : ""}`;
    buildHtml = `<section class="box"><div class="head"><h3 style="margin:0">Builds</h3><div class="row"><label class="small">Build ${bsel(bn, "build")}</label><label class="small">Compare with ${bsel(cmp, "cmp")}</label></div></div>
      <div class="two" style="margin-top:10px"><div>${build ? info(build) : ""}</div>
      <div>${build && build.assets.length ? `<b>Released as</b> ${build.assets.map((a) => `<a class="chip" href="#/asset/${enc(a.id)}">${esc(a.game || "asset")} (${esc(a.id)})</a>`).join(" ")}` : `<span class="small">Not released yet.</span>`}
        ${build ? `<div class="row" style="margin-top:8px"><button id="releaseBtn">Release this build as an asset...</button><button class="ghost" id="delBuild">Delete build</button></div>` : ""}
        ${missing.length ? `<p class="small" style="margin-top:8px">Stages without output in this build: ${esc(missing.join(", "))}</p>` : ""}</div></div></section>`;
    if (build && cbuild) {
      const ids = stageOrder([...build.stages.map((s) => s.stage), ...cbuild.stages.map((s) => s.stage)]);
      const side = (b, st) => st ? `<div class="cmpcol"><div class="small"><b>b${b.n}</b> ${stChip(st.status)}</div>${gateHtml(st.gate)}<div class="stagebody">${figures(st.files, 300)}</div></div>` : `<div class="cmpcol"><div class="small"><b>b${b.n}</b>: no output</div></div>`;
      buildHtml += ids.map((s) => `<section class="box"><h3 style="margin:0 0 8px">${esc(stageDef(s).title)}</h3><div class="cmp">${side(build, build.stages.find((x) => x.stage === s))}${side(cbuild, cbuild.stages.find((x) => x.stage === s))}</div></section>`).join("");
    } else if (build) buildHtml += `<div class="timeline">${build.stages.map((s) => stageCard(s, build)).join("") || `<div class="empty">This build has no stage output yet.</div>`}</div>`;
  }
  $app.innerHTML = `<div class="navrow"><a href="${esc(origin)}" data-back>&larr; ${esc(label)}</a><span>${ix >= 0 ? `<span class="small">${ix + 1} / ${ctx.ids.length}</span> &nbsp; ` : ""}${prev ? `<a href="#/variant/${enc(prev)}" data-step>&lsaquo; ${esc(prev)}</a>` : ""} ${next ? `&nbsp; <a href="#/variant/${enc(next)}" data-step>${esc(next)} &rsaquo;</a>` : ""}</span></div>
  <div class="layout">
  <section class="box"><div class="head"><div class="headtxt"><h1 class="mono" style="margin:0">${esc(v.id)}</h1><div style="font-size:17px">${esc(v.description || (v.name && !v.name.includes(v.id) ? v.name : ""))}</div></div>
    <div class="ratebox" id="rateBox">${stars(0, true, mine)}<div class="small rateinfo" id="rateInfo">${v.rating.count ? `average ${v.rating.avg.toFixed(1)} from ${v.rating.count} vote(s)` : "no votes yet"}</div><div class="small">click a star (again to clear)</div></div></div>
    <div class="row" style="margin-top:8px"><a class="btn" href="#/variant/${enc(v.id)}/edit">Edit</a>
      <label class="small">Status <select id="vStatus" class="vsel">${VSTATUS.map((s) => `<option ${s === v.status ? "selected" : ""}>${s}</option>`).join("")}</select></label>
      <div class="chips">${(v.tags || []).map((t) => `<span class="chip">${esc(t)}</span>`).join("")}</div></div>
    <dl class="kv" style="margin-top:10px">${kv.map(([k, x]) => `<dt>${k}</dt><dd>${x && x.href ? `<a href="${x.href}">${esc(x.text)}</a>` : esc(x)}</dd>`).join("")}</dl>
    ${v.notes ? `<p>${esc(v.notes)}</p>` : ""}</section>
  <section class="box"><h3>Concept</h3><div class="two"><div>${concept.length ? concept.map((f) => `<img class="pic" src="${f.thumb}?w=900" data-zoom="${f.url}" alt="${esc(v.id)}">`).join("") : `<div class="small">No concept picture.</div>`}</div>
    <div><div class="row"><b>Concept prompt</b> ${v.concept_prompt ? copy(v.concept_prompt) : ""}</div>${v.concept_prompt ? `<div class="prompt">${esc(v.concept_prompt)}</div>` : `<div class="small">none</div>`}
    ${v.universe_info && v.universe_info.prompt_addition ? `<div class="row" style="margin-top:8px"><b>Prompt addition of ${esc(v.universe_info.name)}</b> ${copy(v.universe_info.prompt_addition)}</div><div class="prompt">${esc(v.universe_info.prompt_addition)}</div>` : ""}
    ${v.negative_prompt ? `<div class="row" style="margin-top:8px"><b>Negative prompt</b></div><div class="prompt">${esc(v.negative_prompt)}</div>` : ""}
    ${v.model_prompt || v.model_method ? `<div class="row" style="margin-top:8px"><b>3D prompt / method (1.x field)</b></div><div class="prompt">${esc([v.model_method, v.model_prompt].filter(Boolean).join("\n"))}</div>` : ""}</div></div></section>
  ${buildHtml}
  <section class="box"><h3>Boards</h3>${v.boards.length ? `<div class="chips">${v.boards.map((c) => `<span class="chip"><a href="#/board/${enc(c.slug)}">${esc(c.title || c.slug)}</a> <a href="#" class="x" data-rmcol="${esc(c.slug)}" title="remove from this board" onclick="return false">&times;</a></span>`).join("")}</div>` : `<div class="small">On no board.</div>`}
    <div class="row" style="margin-top:8px"><select id="addCol"><option value="">Add to board...</option>${META.boards.filter((c) => !inB.has(c.slug)).map((c) => `<option value="${esc(c.slug)}">${esc(c.title || c.slug)}</option>`).join("")}</select><a class="small" href="#/new-board?variant=${enc(v.id)}">or new board with this variant</a></div>
    ${v.pictures.length ? `<div class="pictures" style="margin-top:12px">${v.pictures.map((p) => `<figure><img loading="lazy" src="${p.thumb}?w=600" data-zoom="${p.url}" alt=""><figcaption><a href="#/board/${enc(p.slug)}">${esc(p.collection_title || p.slug)}</a>: ${esc(p.caption || "")}</figcaption></figure>`).join("")}</div>` : ""}</section>
  <section class="box"><h3>Feedback</h3><textarea id="fbText" placeholder="What should be changed? (e.g. more red, thicker barrel, helmet too round)"></textarea>
    <div class="row" style="margin-top:6px"><button class="primary" id="fbSend">Add feedback</button><span class="small" id="fbMsg"></span><a class="small" href="#/feedback" style="margin-left:auto">all feedback</a></div>
    <div id="fbList">${v.feedback.map(fbHtml).join("") || `<div class="small" style="margin-top:8px">No feedback yet.</div>`}</div></section>
  </div>`;
  document.querySelectorAll("[data-copy]").forEach((b) => (b.onclick = () => { navigator.clipboard?.writeText(b.dataset.copy); b.textContent = "Copied"; }));
  const byId = {}; (v.builds || []).forEach((b) => b.stages.forEach((s) => s.files.forEach((f) => { byId[f.id] = f; })));
  wireFigures($app, byId);
  const se = document.getElementById("starEdit");
  se.dataset.mine = mine;
  se.onclick = async (e) => {
    const s = +e.target.dataset.s; if (!s) return;
    const st = s === +se.dataset.mine ? 0 : s;
    try {
      const r = await api(`/api/variants/${enc(id)}/rating`, { method: "POST", json: { stars: st, voter: voter() } });
      se.dataset.mine = st; se.querySelectorAll("span").forEach((x) => x.classList.toggle("f", +x.dataset.s <= st));
      document.getElementById("rateInfo").textContent = r.rating.count ? `saved: average ${r.rating.avg.toFixed(1)} from ${r.rating.count} vote(s)` : "rating cleared";
    } catch (err) { document.getElementById("rateInfo").textContent = "error: " + err.message; }
  };
  document.getElementById("fbSend").onclick = async () => {
    const t = document.getElementById("fbText").value.trim(); if (!t) return;
    try {
      const r = await api(`/api/variants/${enc(id)}/feedback`, { method: "POST", json: { text: t, author: voter() } });
      document.getElementById("fbText").value = "";
      const l = document.getElementById("fbList"); if (l.querySelector(".fb") === null) l.innerHTML = "";
      l.insertAdjacentHTML("afterbegin", fbHtml(r)); document.getElementById("fbMsg").textContent = "saved"; refreshBadge();
    } catch (err) { document.getElementById("fbMsg").textContent = "error: " + err.message; }
  };
  document.getElementById("vStatus").onchange = async (e) => { try { await api("/api/variants/" + enc(id), { method: "PATCH", json: { status: e.target.value } }); META = null; toast("status saved"); } catch (err) { toast(err.message, true); } };
  $app.onchange = (e) => {
    const s = e.target.closest("select[data-bsel]"); if (!s) return;
    const n = new URLSearchParams(); const b = s.dataset.bsel === "build" ? +s.value : bn, c = s.dataset.bsel === "cmp" ? +s.value : (cmp === b ? 0 : cmp);
    go(`#/variant/${enc(id)}?build=${b}${c ? "&cmp=" + c : ""}`, true);
  };
  $app.onclick = async (e) => {
    const d = e.target.closest("[data-delfb]");
    if (d && confirm("Delete this feedback?")) { await api("/api/feedback/" + d.dataset.delfb, { method: "DELETE" }); d.closest(".fb").remove(); refreshBadge(); return; }
    const rm = e.target.closest("[data-rmcol]");
    if (rm && confirm("Remove this variant from the board?")) { await api(`/api/boards/${enc(rm.dataset.rmcol)}/variants/${enc(id)}`, { method: "DELETE" }); META = null; route(true); return; }
    const cm = e.target.closest("[data-comment]");
    if (cm) { const t = prompt("Comment on this stage output (it becomes feedback on the variant):"); if (!t || !t.trim()) return;
      try { await api(`/api/variants/${enc(id)}/feedback`, { method: "POST", json: { text: t.trim(), author: voter(), stage_output_id: +cm.dataset.comment } }); refreshBadge(); route(true); } catch (err) { toast(err.message, true); } return; }
    if (e.target.id === "releaseBtn") {
      const g = prompt(`Release b${bn} of ${id} as an asset. For which game? (leave empty for none)`, (v.games || [])[0] || (v.entity_info && (v.entity_info.games || [])[0]) || "");
      if (g === null) return;
      try { const r = await api(`/api/variants/${enc(id)}/builds/${bn}/release`, { method: "POST", json: { game: g.trim() } }); toast(r.created ? "released as " + r.id : "already released as " + r.id); route(true); } catch (err) { toast(err.message, true); }
    }
    if (e.target.id === "delBuild" && confirm(`Delete build b${bn} with all its stage outputs and files?`)) {
      try { await api(`/api/variants/${enc(id)}/builds/${bn}`, { method: "DELETE" }); go(`#/variant/${enc(id)}`, true); } catch (err) { toast(err.message, true); }
    }
  };
  document.getElementById("addCol").onchange = async (e) => {
    if (!e.target.value) return;
    try { await api(`/api/boards/${enc(e.target.value)}/variants`, { method: "POST", json: { ids: [id] } }); META = null; toast("added to board"); route(true); } catch (err) { toast(err.message, true); }
  };
  const hh = (location.hash.split("#")[2] || ""); if (hh) setTimeout(() => { const el = document.getElementById(decodeURIComponent(hh)); if (el) { el.scrollIntoView({ block: "start" }); el.classList.add("flash"); setTimeout(() => el.classList.remove("flash"), 1600); } }, 60);
  else restoreScroll();
}
const fbHtml = (x) => `<div class="fb${(x.status || "open") !== "open" ? " done" : ""}" data-fbrow><div class="fbhead"><small>${esc(x.author || "me")} &middot; ${fmtDate(x.ts)}${x.stage ? ` &middot; on <b>${esc(x.stage)}</b> b${x.build}` : ""} <a href="#" data-delfb="${x.id}" onclick="return false" title="delete">&times;</a></small>${fbSelect(x)}</div><div>${esc(x.text).replace(/\n/g, "<br>")}</div>${x.note ? `<div class="small">Note: ${esc(x.note)}</div>` : ""}</div>`;

/* ---------- released asset page ---------- */
async function pageAsset(my, id) {
  setNav("entities");
  let a;
  try { a = await api("/api/assets/" + enc(id)); } catch (e) { if (my !== ROUTE_SEQ) return; $app.innerHTML = `<div class="empty">Asset not found: ${esc(id)}. <a href="#/entities">Back</a></div>`; return; }
  if (my !== ROUTE_SEQ) return;
  if (a.type === "variant") { go("#/variant/" + enc(id), true); return; }   // 1.x links used the design id
  const v = a.variant, F = (k) => a.files.filter((f) => f.kind === k);
  const byId = {}; a.files.forEach((f) => { byId[f.id] = f; });
  const glb = F("model_glb")[0];
  $app.innerHTML = `<div class="navrow"><a href="#/entity/${enc(v.entity)}" data-back>&larr; ${esc(v.entity_name || v.entity)}</a></div>
  <div class="layout"><section class="box"><div class="head"><div class="headtxt"><h1 class="mono" style="margin:0">${esc(a.id)}</h1><div class="small">Released sprite set${a.game ? " for " + esc(a.game) : ""}</div></div>
    <div class="row"><a class="btn" href="#/variant/${enc(v.id)}?build=${a.build.n}">Open build b${a.build.n} (all stages)</a><button class="ghost" id="unrel">Unrelease</button></div></div>
    <dl class="kv" style="margin-top:8px"><dt>Entity</dt><dd><a href="#/entity/${enc(v.entity)}">${esc(v.entity_name || v.entity)} (${esc(v.entity)})</a></dd><dt>Variant</dt><dd><a href="#/variant/${enc(v.id)}">${esc(v.id)}</a> ${vChip(v.status)}</dd>
      <dt>Build</dt><dd>b${a.build.n} ${esc(a.build.pipeline_version || "")}</dd>${a.game ? `<dt>Game</dt><dd>${esc(a.game)}</dd>` : ""}<dt>Released</dt><dd>${fmtDate(a.created_at)}</dd>
      ${Object.entries(a.build.config || {}).map(([k, x]) => `<dt>${esc(k)}</dt><dd>${esc(fmtVal(x))}</dd>`).join("")}</dl>${a.notes ? `<p>${esc(a.notes)}</p>` : ""}</section>
  <section class="box"><h3>Sprites</h3>${F("sprite_sheet").length ? `<div data-sheets="${F("sprite_sheet").map((f) => f.id).join(",")}"></div><div class="thumbs" style="margin-top:12px">${F("sprite_sheet").map((f) => `<a href="${f.url}" data-zoom="${f.url}"><img src="${f.thumb}?w=420" alt="${esc(f.name)}" title="${esc(f.label || f.name)}" style="height:110px"></a>`).join("")}</div>` : `<div class="small">No sprite sheets.</div>`}</section>
  <section class="box"><h3>Animations (gif)</h3>${F("gif").length ? `<div class="gifs">${F("gif").map((f) => `<figure><img loading="lazy" src="${f.url}" alt=""><figcaption>${esc(f.label || f.name)}</figcaption></figure>`).join("")}</div>` : `<div class="small">No gifs.</div>`}</section>
  <section class="box"><h3>3D model</h3>${glb ? `<div id="viewerBox"><button class="primary" id="loadViewer">Open 3D viewer (${(glb.size / 1048576).toFixed(1)} MB)</button> <a href="${glb.url}" download>download .glb</a></div>` : `<div class="small">No 3D model file.</div>`}
    ${F("model_image").length ? `<div class="thumbs" style="margin-top:10px">${F("model_image").map((f) => `<img src="${f.thumb}?w=300" data-zoom="${f.url}" alt="${esc(f.label || f.name)}" title="${esc(f.label || f.name)}" style="height:110px">`).join("")}</div>` : ""}</section>
  <section class="box"><h3>In-game pictures</h3>${F("ingame").length ? `<div class="pictures">${F("ingame").map((f) => `<figure><img loading="lazy" src="${f.thumb}?w=600" data-zoom="${f.url}" alt=""><figcaption>${esc(f.label || f.name)}</figcaption></figure>`).join("")}</div>` : `<div class="small">None yet (kind <code>ingame</code>).</div>`}</section></div>`;
  document.querySelectorAll("[data-sheets]").forEach((b) => sheetPlayer(b.dataset.sheets.split(",").map((i) => byId[i]), b));
  const lv = document.getElementById("loadViewer"); if (lv) lv.onclick = () => loadViewer(glb, a.id, document.getElementById("viewerBox"));
  document.getElementById("unrel").onclick = async () => { if (confirm(`Unrelease ${id}? The build and its files stay.`)) { await api("/api/assets/" + enc(id), { method: "DELETE" }); META = null; go("#/variant/" + enc(v.id) + "?build=" + a.build.n, true); } };
  restoreScroll();
}

/* ---------- stage filter: every output of one pipeline stage ---------- */
const STF = { status: "" };
async function pageStage(my, stage) {
  setNav("pipeline");
  const [d] = await Promise.all([api("/api/stage-outputs?stage=" + enc(stage) + (STF.status ? "&status=" + enc(STF.status) : "")), loadPipe()]); if (my !== ROUTE_SEQ) return;
  const c = d.counts[stage] || { total: 0 };
  $app.innerHTML = `<div class="navrow"><a href="#/pipeline" data-back>&larr; Pipeline</a></div><div class="bar"><b>${esc(stageDef(stage).title)}</b><span class="small">${esc(stage)} &middot; ${c.total} output${c.total === 1 ? "" : "s"}</span>
    <div class="seg" id="stSeg">${[["", "All"], ["pass", "pass " + (c.pass || 0)], ["flag", "flag " + (c.flag || 0)], ["fail", "fail " + (c.fail || 0)], ["pending", "pending " + (c.pending || 0)]].map(([k, l]) => `<button data-s="${k}" class="${STF.status === k ? "on" : ""}">${l}</button>`).join("")}</div></div>
    <div class="grid" style="--card:200px">${d.items.map((o) => `<a class="card st-${esc(o.status)}" href="#/variant/${enc(o.variant_id)}?build=${o.build}#stage-${enc(stage)}"><div class="img">${o.thumb ? `<img loading="lazy" src="${o.thumb}" alt="">` : `<span class="small">${esc(o.status)}</span>`}</div>
      <div class="meta"><span class="id">${esc(o.variant_id)} b${o.build}</span><span class="sub">${esc(o.entity_name || "")}</span><span>${stChip(o.status)}</span>${(o.gate.flags || []).length ? `<span class="small flagtxt">${esc(o.gate.flags.join(", "))}</span>` : ""}</div></a>`).join("") || `<div class="empty">No outputs for this stage${STF.status ? " with this status" : ""}.</div>`}</div>`;
  document.getElementById("stSeg").onclick = (e) => { if (e.target.dataset.s === undefined) return; STF.status = e.target.dataset.s; pageStage(++ROUTE_SEQ, stage); };
  restoreScroll();
}

/* ---------- explore: every variant, filterable (the 1.x overview) ---------- */
const DEF = { q: "", group: "entity", category: "", entity: "", universe: "", generator: "", status: "", board: "", stage: "", stage_status: "", rating: "", sort: "id", view: "cards", size: 190 };
let FILTER = { ...DEF, ...LS.get("xfilter", {}) };

async function pageExplore(my) {
  setNav("explore");
  await Promise.all([loadMeta(), loadPipe()]); if (my !== ROUTE_SEQ) return;
  const f = FILTER;
  const opts = (arr, cur, all) => `<option value="">${all}</option>` + arr.map((x) => { const v = typeof x === "string" ? x : x.v, l = typeof x === "string" ? x : x.l; return `<option value="${esc(v)}" ${v === cur ? "selected" : ""}>${esc(l)}</option>`; }).join("");
  $app.innerHTML = `
  <div class="bar">
    <input type="search" id="q" placeholder="Search id, entity, description, prompt, notes, tags" value="${esc(f.q)}" size="26">
    <a class="btn primary" href="#/new-variant">+ New variant</a>
    <div class="seg" id="groupSeg" title="Group by">${[["entity", "Entity"], ["universe", "Universe"], ["category", "Category"], ["status", "Status"], ["generator", "Generator"], ["board", "Board"], ["none", "None"]].map(([v, l]) => `<button data-g="${v}" class="${f.group === v ? "on" : ""}">${l}</button>`).join("")}</div>
    <select id="fEntity">${opts(META.entities.map((e) => ({ v: e.code, l: `${e.name} (${e.count})` })), f.entity, "All entities")}</select>
    <select id="fUniverse">${opts([...META.universes.map((u) => ({ v: u.slug, l: `${u.name} (${u.count})` })), { v: "none", l: "no universe" }], f.universe, "All universes")}</select>
    <select id="fStatus">${opts(VSTATUS, f.status, "Any status")}</select>
    <select id="fGenerator">${opts(META.generators, f.generator, "All generators")}</select>
    <select id="fBoard">${opts(META.boards.map((c) => ({ v: c.slug, l: c.title || c.slug })), f.board, "All boards")}</select>
    <select id="fStage">${opts((PIPE ? PIPE.stages : []).map((s) => ({ v: s.id, l: "has " + s.title })), f.stage, "Any stage")}</select>
    <select id="fStageSt">${opts(["pass", "flag", "fail", "pending"], f.stage_status, "any gate result")}</select>
    <select id="fRating">${opts([{ v: "unrated", l: "not rated" }, { v: "any", l: "rated" }, { v: "3", l: "3+ stars" }, { v: "4", l: "4+ stars" }, { v: "5", l: "5 stars" }, { v: "fb_open", l: "open feedback" }, { v: "fb", l: "has feedback" }], f.rating, "Any rating")}</select>
    <select id="fSort">${opts([{ v: "rating", l: "sort: rating" }, { v: "newest", l: "sort: newest" }], f.sort === "id" ? "" : f.sort, "sort: id")}</select>
    <div class="seg" id="viewSeg" title="Layout">${[["cards", "Cards"], ["rows", "Rows"]].map(([v, l]) => `<button data-v="${v}" class="${f.view === v ? "on" : ""}">${l}</button>`).join("")}</div>
    <label>Size <input type="range" id="size" min="110" max="360" value="${f.size}"></label>
    <button id="reset" class="ghost">Reset</button><span class="count" id="count"></span>
  </div><div id="list"><div class="empty">Loading...</div></div>`;
  const save = () => LS.set("xfilter", FILTER);
  const reload = () => { save(); loadExplore(my); };
  const bind = (id, key) => (document.getElementById(id).onchange = (e) => { FILTER[key] = e.target.value; reload(); });
  bind("fEntity", "entity"); bind("fUniverse", "universe"); bind("fStatus", "status"); bind("fGenerator", "generator"); bind("fBoard", "board"); bind("fStage", "stage"); bind("fStageSt", "stage_status"); bind("fRating", "rating"); bind("fSort", "sort");
  let tm; document.getElementById("q").oninput = (e) => { clearTimeout(tm); tm = setTimeout(() => { FILTER.q = e.target.value; reload(); }, 250); };
  const rerender = () => { save(); pageExplore(my); };
  document.getElementById("groupSeg").onclick = (e) => { const g = e.target.dataset.g; if (!g) return; FILTER.group = g; rerender(); };
  document.getElementById("viewSeg").onclick = (e) => { const v = e.target.dataset.v; if (!v) return; FILTER.view = v; rerender(); };
  document.getElementById("size").oninput = (e) => { FILTER.size = +e.target.value; save(); document.getElementById("list").style.setProperty("--card", FILTER.size + "px"); };
  document.getElementById("reset").onclick = () => { FILTER = { ...DEF }; rerender(); };
  await loadExplore(my);
}

async function loadExplore(my) {
  const f = FILTER, p = new URLSearchParams();
  if (f.q) p.set("q", f.q);
  ["category", "entity", "universe", "generator", "status", "board", "stage", "stage_status"].forEach((k) => f[k] && p.set(k, f[k]));
  if (f.rating === "unrated") p.set("unrated", "1"); else if (f.rating === "fb") p.set("with_feedback", "1"); else if (f.rating === "fb_open") p.set("with_feedback", "open");
  else if (f.rating === "any") p.set("min_rating", "0.5"); else if (f.rating) p.set("min_rating", f.rating);
  p.set("sort", f.sort); p.set("voter", voter());
  const d = await api("/api/variants?" + p);
  if (my !== ROUTE_SEQ) return;
  listContext(d.items.map((a) => a.id), "#/explore", "Explore");
  document.getElementById("count").textContent = `${d.total} variants`;
  const el = document.getElementById("list");
  el.style.setProperty("--card", f.size + "px");
  if (!d.items.length) { el.innerHTML = `<div class="empty">No variants match.</div>`; return; }
  const key = (a) => {
    switch (f.group) {
      case "category": return [a.category || "(none)"];
      case "entity": return [a.entity_name || a.entity || "(none)"];
      case "status": return [a.status || "explore"];
      case "universe": return [a.universe_name || "(no universe)"];
      case "generator": return [a.generator || "(none)"];
      case "board": return a.boards.length ? a.boards : ["(on no board)"];
      default: return [""];
    }
  };
  const bch = (a) => `${vChip(a.status)}${a.builds.length ? ` <span class="badge on">${a.builds.length} build${a.builds.length === 1 ? "" : "s"}</span>` : ""}${a.assets.length ? ` <span class="badge on">${a.assets.length} released</span>` : ""}`;
  const fbChip = (a) => a.feedback_count ? `&#128172; ${a.feedback_count}${a.feedback_open ? ` (${a.feedback_open} open)` : ""}` : "feedback";
  const row = (a) => `<div class="rowitem" data-id="${esc(a.id)}">
      <a href="#/variant/${enc(a.id)}" class="rpic">${a.concept_thumb ? `<img loading="lazy" src="${a.concept_thumb}" alt="">` : ""}</a>
      <div class="rinfo"><a href="#/variant/${enc(a.id)}"><b class="mono">${esc(a.id)}</b></a> <span class="small">${esc([a.entity_name, a.universe_name, a.generator, a.style].filter(Boolean).join(" / "))}</span> ${bch(a)}
        ${a.description ? `<div class="small">${esc(a.description)}</div>` : ""}${a.excerpt ? `<div class="small excerpt" title="click to expand">${esc(a.excerpt)}</div>` : ""}
        <div class="chips">${a.boards.map((c) => `<a class="chip" href="#/board/${enc(c)}">${esc(c)}</a>`).join("")}</div></div>
      <div class="rrate">${stars(0, true, a.mine, true)}<div class="avg">${a.rating.count ? "avg " + a.rating.avg.toFixed(1) + " (" + a.rating.count + ")" : "not rated"}</div><a class="avg" href="#/variant/${enc(a.id)}">${fbChip(a)}</a></div></div>`;
  const card = (a) => { const sub = [a.entity_name, a.universe_name, a.generator].filter(Boolean).join(" / ");
    return `<a class="card" href="#/variant/${enc(a.id)}"><div class="img">${a.concept_thumb ? `<img loading="lazy" src="${a.concept_thumb}" alt="${esc(a.id)}">` : `<span class="small">no picture</span>`}</div>
      <div class="meta"><span class="id">${esc(a.id)}</span><span class="sub" title="${esc(sub)}">${esc(sub)}</span><span>${ratingLine(a.rating)}${a.feedback_count ? ` <span class="avg">&#128172; ${a.feedback_count}</span>` : ""}</span><div class="badges">${bch(a)}</div></div></a>`; };
  const groups = new Map();
  d.items.forEach((a) => key(a).forEach((k) => { if (!groups.has(k)) groups.set(k, []); groups.get(k).push(a); }));
  const names = [...groups.keys()].sort(natural);
  el.innerHTML = names.map((n) => `${n ? `<h2 class="group">${esc(n)} <small>${groups.get(n).length}</small></h2>` : ""}${f.view === "rows" ? `<div class="rows">${groups.get(n).map(row).join("")}</div>` : `<div class="grid">${groups.get(n).map(card).join("")}</div>`}`).join("");
  el.onclick = async (e) => {
    const ex = e.target.closest(".excerpt"); if (ex) { ex.classList.toggle("open"); return; }
    const st = e.target.closest(".stars.edit span"); if (!st) return;
    const rw = st.closest(".rowitem"), box = st.closest(".stars"); const cur = +box.dataset.mine || 0, s_ = +st.dataset.s, v = s_ === cur ? 0 : s_;
    try {
      const r = await api(`/api/variants/${enc(rw.dataset.id)}/rating`, { method: "POST", json: { stars: v, voter: voter() } });
      box.dataset.mine = v; box.querySelectorAll("span").forEach((x) => x.classList.toggle("f", +x.dataset.s <= v));
      rw.querySelector(".rrate .avg").textContent = r.rating.count ? `avg ${r.rating.avg.toFixed(1)} (${r.rating.count})` : "not rated";
    } catch (err) { alert(err.message); }
  };
  restoreScroll();
}
function restoreScroll() { if (RESTORE_Y !== null) { window.scrollTo(0, RESTORE_Y); RESTORE_Y = null; } }
let RESTORE_Y = null;

/* ---------- create / edit variant ---------- */
const deriveCode = (name, taken) => {
  const w = (name.match(/[A-Za-z0-9]+/g) || []);
  let b = (w.length > 1 ? w.map((x) => x[0]).join("") : (w[0] || "").slice(0, 4)).toUpperCase();
  if (!b) return "";
  let c = b, n = 2; while (taken.has(c.toLowerCase())) c = b + n++;
  return c;
};
async function pageVariantForm(my, id) {
  setNav("explore");
  const m = await loadMeta(true); if (my !== ROUTE_SEQ) return;
  let a = { entity: "", entity_name: "", category: "", description: "", concept_prompt: "", negative_prompt: "", generator: "", style: "", label: "", notes: "", status: "explore", parent: "", universe: "" };
  if (id) { try { a = await api("/api/variants/" + enc(id)); } catch (e) { $app.innerHTML = `<div class="empty">Variant not found: ${esc(id)}</div>`; return; } if (my !== ROUTE_SEQ) return; }
  const preset = new URLSearchParams((location.hash.split("?")[1] || ""));
  const byName = new Map(m.entities.map((e) => [e.name.toLowerCase(), e])), codes = new Set(m.entities.map((e) => e.code.toLowerCase()));
  $app.innerHTML = `<div class="navrow"><a href="${id ? "#/variant/" + enc(id) : "#/explore"}" data-back>&larr; ${id ? esc(id) : "Explore"}</a></div>
  <form class="box form" id="aform"><h1 style="margin:0 0 10px">${id ? "Edit " + esc(id) : "New variant"}</h1>
    <label>Description<textarea id="fDesc" rows="2" placeholder="What is this design direction? (short)">${esc(a.description)}</textarea></label>
    <div class="cols">
      <label><span>Entity <span class="small">(pick an existing one or type a new name)</span></span><input type="text" id="fEnt" list="dlEnt" autocomplete="off" required value="${esc(a.entity_name || a.entity || preset.get("entity") || "")}"></label>
      <label><span>Entity code <span class="small" id="codeHint"></span></span><input type="text" id="fCode" value="${esc(a.entity || "")}" pattern="[A-Za-z0-9][A-Za-z0-9._~\\-]{0,30}"></label>
      <label><span>Category <span class="small">(pick or type a new one)</span></span><input type="text" id="fCat" list="dlCat" autocomplete="off" value="${esc(a.category || "")}"></label>
    </div>
    <datalist id="dlEnt">${m.entities.map((e) => `<option value="${esc(e.name)}">${esc(e.code)} / ${esc(e.category || "")}</option>`).join("")}</datalist>
    <datalist id="dlCat">${m.categories.map((c) => `<option value="${esc(c)}">`).join("")}</datalist>
    <datalist id="dlGen">${m.generators.map((c) => `<option value="${esc(c)}">`).join("")}</datalist>
    <label><span>Universe <span class="small">(the style world it belongs to, <a href="#/new-universe">new universe</a>)</span></span><select id="fUni"><option value="">none</option>${m.universes.map((u) => `<option value="${esc(u.slug)}" ${u.slug === (a.universe || preset.get("universe")) ? "selected" : ""}>${esc(u.name)}</option>`).join("")}</select></label>
    <div class="small" id="uniHint"></div>
    <label>Concept prompt<textarea id="fPrompt" rows="6">${esc(a.concept_prompt)}</textarea></label>
    ${id ? `<label>Negative prompt<textarea id="fNeg" rows="2">${esc(a.negative_prompt)}</textarea></label><label>Notes<textarea id="fNotes" rows="2">${esc(a.notes)}</textarea></label>
    <div class="cols"><label>Status<select id="fStatus">${VSTATUS.map((s) => `<option ${s === a.status ? "selected" : ""}>${s}</option>`).join("")}</select></label>
      <label>Parent variant <span class="small">(this one derives from)</span><input type="text" id="fParent" value="${esc(a.parent || "")}"></label>
      <label>Label<input type="text" id="fLabel" value="${esc(a.label || "")}"></label></div>` : ""}
    <div class="cols"><label><span>Generator <span class="small">(optional)</span></span><input type="text" id="fGen" list="dlGen" value="${esc(a.generator)}"></label>
      <label><span>Style / LoRA <span class="small">(optional)</span></span><input type="text" id="fStyle" value="${esc(a.style)}"></label></div>
    ${id ? "" : `<div class="cols"><label><span>Concept picture <span class="small">(optional)</span></span><input type="file" id="fFile" accept="image/*"></label>
      <label><span>Add to board <span class="small">(optional)</span></span><select id="fCol"><option value="">none</option>${m.boards.map((c) => `<option value="${esc(c.slug)}">${esc(c.title || c.slug)}</option>`).join("")}</select></label></div>`}
    <div class="row"><button class="primary" type="submit">${id ? "Save" : "Create variant"}</button><a class="btn" href="${id ? "#/variant/" + enc(id) : "#/explore"}" data-back>Cancel</a><span class="small" id="fMsg">${id ? "" : "The id is generated: ENTITY CODE and the next free number."}</span></div>
  </form>`;
  const uni = document.getElementById("fUni"), uniHint = () => { const u = m.universes.find((x) => x.slug === uni.value); document.getElementById("uniHint").textContent = u && u.prompt_addition ? "Prompt addition of this universe: " + u.prompt_addition : ""; };
  uni.onchange = uniHint; uniHint();
  const ent = document.getElementById("fEnt"), code = document.getElementById("fCode"), cat = document.getElementById("fCat"), hint = document.getElementById("codeHint");
  let codeEdited = false; code.oninput = () => (codeEdited = true);
  const sync = () => {
    const e = byName.get(ent.value.trim().toLowerCase());
    if (e) { code.value = e.code; code.readOnly = true; cat.value = e.category || ""; cat.readOnly = true; hint.textContent = "(existing entity)"; }
    else { code.readOnly = false; cat.readOnly = false; hint.textContent = ent.value.trim() ? "(new entity: suggestion, you may edit)" : ""; if (!codeEdited) code.value = deriveCode(ent.value, codes); }
  };
  ent.oninput = sync; ent.onchange = sync;
  if (id || ent.value) { const e = byName.get(ent.value.trim().toLowerCase()); if (e) { code.readOnly = true; cat.readOnly = true; hint.textContent = "(existing entity)"; } else if (!id) sync(); }
  document.getElementById("aform").onsubmit = async (ev) => {
    ev.preventDefault();
    const val = (i) => document.getElementById(i).value.trim();
    const body = { description: val("fDesc"), entity_name: val("fEnt"), entity: val("fCode"), category: val("fCat") || "Other", concept_prompt: val("fPrompt"), generator: val("fGen"), style: val("fStyle"), universe: val("fUni") };
    if (id) Object.assign(body, { negative_prompt: val("fNeg"), notes: val("fNotes"), status: val("fStatus"), parent: val("fParent") || null, label: val("fLabel") });
    const msg = document.getElementById("fMsg"); msg.textContent = "saving...";
    try {
      let aid = id;
      if (id) await api("/api/variants/" + enc(id), { method: "PATCH", json: body });
      else {
        const r = await api("/api/variants", { method: "POST", json: body }); aid = r.id;
        const file = document.getElementById("fFile").files[0];
        if (file) await api(`/api/variants/${enc(aid)}/files/concept_image/${enc(file.name)}`, { method: "PUT", body: file, headers: { "Content-Type": file.type || "image/png" } });
        const col = document.getElementById("fCol").value;
        if (col) await api(`/api/boards/${enc(col)}/variants`, { method: "POST", json: { ids: [aid] } });
      }
      META = null; toast(id ? "saved" : `created ${aid}`); go("#/variant/" + enc(aid), true);
    } catch (err) { msg.textContent = "error: " + err.message; msg.style.color = "var(--bad)"; }
  };
}

/* ---------- boards (what 1.x called collections) ---------- */
let COLLGROUP = LS.get("collgroup", "none");
async function pageBoards(my) {
  setNav("boards");
  const d = await api("/api/boards"); if (my !== ROUTE_SEQ) return;
  const groups = new Map();
  d.items.forEach((c) => { const k = COLLGROUP === "generator" ? (c.generator || "Mixed / by game") : ""; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(c); });
  const names = [...groups.keys()].sort((a, b) => (groups.get(b)[0].date || 0) - (groups.get(a)[0].date || 0));
  const cardC = (c) => `<a class="card" href="#/board/${enc(c.slug)}"><div class="img">${c.cover ? `<img loading="lazy" src="${c.cover}" alt="">` : ""}</div><div class="meta"><span class="id" style="font-family:inherit">${esc(c.title || c.slug)}</span>
    <span class="sub">${esc(fmtDay(c.date))}</span><span class="sub">${c.variant_count} variants &middot; ${c.picture_count} pictures${c.game ? " &middot; " + esc(c.game) : ""}</span></div></a>`;
  $app.innerHTML = `<div class="bar"><b>Boards</b><a class="btn primary" href="#/new-board">+ New board</a>
    <div class="seg" id="cgSeg"><button data-c="none" class="${COLLGROUP === "none" ? "on" : ""}">Newest first</button><button data-c="generator" class="${COLLGROUP === "generator" ? "on" : ""}">By generator</button></div>
    <span class="small">A board is a curated set of variants and pictures for review: a generation run, a demo page, an in-game screenshot. It has no structural role.</span></div>` +
    (names.map((k) => `${k ? `<h2 class="group">${esc(k)} <small>${groups.get(k).length}</small></h2>` : ""}<div class="grid" style="--card:240px">${groups.get(k).map(cardC).join("")}</div>`).join("") || `<div class="empty">No boards yet.</div>`);
  document.getElementById("cgSeg").onclick = (e) => { const c = e.target.dataset.c; if (!c) return; COLLGROUP = c; LS.set("collgroup", c); pageBoards(++ROUTE_SEQ); };
  restoreScroll();
}

async function pageBoard(my, slug) {
  setNav("boards");
  let c; try { c = await api("/api/boards/" + enc(slug)); } catch (e) { if (my !== ROUTE_SEQ) return; $app.innerHTML = `<div class="empty">Board not found. <a href="#/boards">Back</a></div>`; return; }
  if (my !== ROUTE_SEQ) return;
  listContext(c.variants.map((a) => a.id), "#/board/" + enc(slug), c.title || slug);
  const dl = c.pictures.filter((p) => p.kind === "download"), pics = c.pictures.filter((p) => p.kind !== "download");
  $app.innerHTML = `<div class="navrow"><a href="#/boards" data-back>&larr; Boards</a></div>
  <section class="box"><div class="head"><div class="headtxt"><h1 style="margin:0 0 6px">${esc(c.title || c.slug)}</h1><div class="small">${esc(fmtDay(c.date))}</div></div>
    <div class="row"><a class="btn" href="#/board/${enc(slug)}/edit">Edit</a><button class="ghost" id="delCol">Delete</button></div></div>
    <div class="chips" style="margin-top:6px">${c.generator ? `<span class="chip">${esc(c.generator)}</span>` : ""}${c.game ? `<span class="chip">${esc(c.game)}</span>` : ""}${c.source ? `<span class="chip">${esc(c.source)}</span>` : ""}</div>
    <p>${esc(c.description || "")}</p>
    <div class="row">${c.site_url ? `<a class="chip" href="${c.site_url}" target="_blank" rel="noopener"><b>Open demo page</b></a>` : ""}${dl.map((p) => `<a class="chip" href="${p.url}" target="_blank" rel="noopener">${esc(p.caption || p.path)}</a>`).join("")}</div></section>
  ${pics.length ? `<h2 class="group">Pictures <small>${pics.length}</small></h2><div class="pictures">${pics.map((p) => `<figure><img loading="lazy" src="${p.thumb}?w=700" data-zoom="${p.url}" alt=""><figcaption>${esc(p.caption || p.path)}${p.variants.length ? `<br>${p.variants.map((x) => `<a href="#/variant/${enc(x)}">${esc(x)}</a>`).join(" ")}` : ""} <a href="#" class="x" data-delpic="${p.id}" title="delete picture" onclick="return false">&times;</a></figcaption></figure>`).join("")}</div>` : ""}
  <div class="row" style="margin-top:12px"><label class="btn">Upload pictures<input type="file" id="picUp" accept="image/*" multiple hidden></label><span class="small" id="picMsg"></span></div>
  <h2 class="group">Variants <small>${c.variants.length}</small> <button id="addToggle" style="margin-left:auto">+ Add variants</button></h2>
  <div id="addPanel" class="box" hidden><div class="row"><input type="search" id="addQ" placeholder="Search id, entity, description, prompt" size="30"><button class="primary" id="addGo">Add selected</button><span class="small" id="addMsg"></span></div><div class="grid" id="addRes" style="--card:110px;margin-top:10px"></div></div>
  <div class="grid" id="colAssets" style="--card:170px">${c.variants.map((a) => `<a class="card" href="#/variant/${enc(a.id)}"><div class="img">${a.concept_thumb ? `<img loading="lazy" src="${a.concept_thumb}" alt="">` : ""}</div><div class="meta"><span class="id">${esc(a.id)}</span><span>${ratingLine(a.rating)}</span><div class="badges">${vChip(a.status)}</div></div></a>`).join("")}</div>`;
  document.getElementById("delCol").onclick = async () => { if (confirm(`Delete the board "${c.title}" (its ${c.variants.length} variants stay)?`)) { await api("/api/boards/" + enc(slug), { method: "DELETE" }); META = null; go("#/boards", true); } };
  document.getElementById("picUp").onchange = async (e) => {
    const msg = document.getElementById("picMsg"); let n = 0;
    for (const f of e.target.files) { msg.textContent = `uploading ${++n}/${e.target.files.length}...`; await api(`/api/boards/${enc(slug)}/files/${enc(f.name)}?kind=picture&caption=${enc(f.name.replace(/\.[^.]+$/, ""))}`, { method: "PUT", body: f, headers: { "Content-Type": f.type || "image/png" } }); }
    route(true);
  };
  $app.onclick = async (e) => {
    const dp = e.target.closest("[data-delpic]");
    if (dp && confirm("Delete this picture from the board?")) { await api("/api/pictures/" + dp.dataset.delpic, { method: "DELETE" }); route(true); }
  };
  const have = new Set(c.variants.map((a) => a.id)), sel = new Set();
  const panel = document.getElementById("addPanel");
  document.getElementById("addToggle").onclick = () => { panel.hidden = !panel.hidden; if (!panel.hidden) { search(); document.getElementById("addQ").focus(); } };
  let tm; document.getElementById("addQ").oninput = () => { clearTimeout(tm); tm = setTimeout(search, 250); };
  async function search() {
    const q = document.getElementById("addQ").value.trim();
    const d = await api("/api/variants?" + new URLSearchParams({ q, sort: q ? "id" : "newest" }));
    const items = d.items.filter((a) => !have.has(a.id)).slice(0, 80);
    document.getElementById("addRes").innerHTML = items.map((a) => `<label class="pick card${sel.has(a.id) ? " sel" : ""}" data-id="${esc(a.id)}" title="${esc([a.entity_name, a.description].filter(Boolean).join(" - "))}"><input type="checkbox" ${sel.has(a.id) ? "checked" : ""}><div class="img">${a.concept_thumb ? `<img loading="lazy" src="${a.concept_thumb}?w=160" alt="">` : ""}</div><div class="meta"><span class="id" style="font-size:12px">${esc(a.id)}</span></div></label>`).join("") || `<div class="small">No more matches.</div>`;
    document.getElementById("addMsg").textContent = `${sel.size} selected` + (d.items.length > 80 ? " (first 80 matches shown, refine the search)" : "");
  }
  document.getElementById("addRes").onchange = (e) => { const l = e.target.closest(".pick"); if (e.target.checked) sel.add(l.dataset.id); else sel.delete(l.dataset.id); l.classList.toggle("sel", e.target.checked); document.getElementById("addMsg").textContent = `${sel.size} selected`; };
  document.getElementById("addGo").onclick = async () => { if (!sel.size) return; await api(`/api/boards/${enc(slug)}/variants`, { method: "POST", json: { ids: [...sel] } }); META = null; route(true); };
  restoreScroll();
}

async function pageBoardForm(my, slug) {
  setNav("boards");
  const m = await loadMeta(); if (my !== ROUTE_SEQ) return;
  const preset = new URLSearchParams((location.hash.split("?")[1] || ""));
  let c = { title: "", description: "", generator: "", game: "", source: "", date: Date.now() / 1000 };
  if (slug) { try { c = await api("/api/boards/" + enc(slug)); } catch (e) { $app.innerHTML = `<div class="empty">Board not found.</div>`; return; } if (my !== ROUTE_SEQ) return; }
  const games = [...new Set((await api("/api/boards")).items.map((x) => x.game).filter(Boolean))];
  $app.innerHTML = `<div class="navrow"><a href="${slug ? "#/board/" + enc(slug) : "#/boards"}" data-back>&larr; ${slug ? esc(c.title) : "Boards"}</a></div>
  <form class="box form" id="cform"><h1 style="margin:0 0 10px">${slug ? "Edit board" : "New board"}</h1>
    <label>Title<input type="text" id="cTitle" required value="${esc(c.title)}" placeholder="e.g. FLUX.2 klein round 3"></label>
    <div class="cols"><label>Date and time<input type="datetime-local" id="cDate" value="${toLocalInput(c.date)}"></label>
      <label><span>Generator <span class="small">(optional, groups the list)</span></span><input type="text" id="cGen" list="dlGen" value="${esc(c.generator || "")}"></label>
      <label><span>Game <span class="small">(optional)</span></span><input type="text" id="cGame" list="dlGame" value="${esc(c.game || "")}"></label></div>
    <datalist id="dlGen">${m.generators.map((x) => `<option value="${esc(x)}">`).join("")}</datalist><datalist id="dlGame">${games.map((x) => `<option value="${esc(x)}">`).join("")}</datalist>
    <label>Description<textarea id="cDesc" rows="3">${esc(c.description || "")}</textarea></label>
    <div class="row"><button class="primary" type="submit">${slug ? "Save" : "Create board"}</button><a class="btn" href="${slug ? "#/board/" + enc(slug) : "#/boards"}" data-back>Cancel</a><span class="small" id="cMsg">${slug ? "" : "Add variants on the next page (or from a variant page)."}</span></div></form>`;
  document.getElementById("cform").onsubmit = async (ev) => {
    ev.preventDefault();
    const v = (i) => document.getElementById(i).value.trim();
    const body = { title: v("cTitle"), description: v("cDesc"), generator: v("cGen") || null, game: v("cGame") || null, date: v("cDate") ? new Date(v("cDate")).getTime() / 1000 : null };
    try {
      let s = slug;
      if (slug) await api("/api/boards/" + enc(slug), { method: "PATCH", json: body });
      else { if (preset.get("variant")) body.variants = [preset.get("variant")]; s = (await api("/api/boards", { method: "POST", json: body })).slug; }
      META = null; toast(slug ? "saved" : "board created"); go("#/board/" + enc(s), true);
    } catch (err) { const m_ = document.getElementById("cMsg"); m_.textContent = "error: " + err.message; m_.style.color = "var(--bad)"; }
  };
}

/* ---------- feedback ---------- */
const FB_LABEL = { open: "Open", done: "Worked in", wontfix: "Won't do" };
const fbSelect = (x) => `<select class="fbstatus st-${x.status || "open"}" data-fbid="${x.id}" title="Has this been worked into the asset?">${Object.entries(FB_LABEL).map(([v, l]) => `<option value="${v}" ${(x.status || "open") === v ? "selected" : ""}>${l}</option>`).join("")}</select>`;
async function setFbStatus(sel) {
  const id = sel.dataset.fbid, status = sel.value;
  try {
    await api("/api/feedback/" + id, { method: "PATCH", json: { status } });
    sel.className = `fbstatus st-${status}`;
    const row = sel.closest("[data-fbrow]"); if (row) { row.dataset.status = status; row.classList.toggle("done", status !== "open"); }
    refreshBadge();
    if (typeof FB_AFTER === "function") FB_AFTER(row, status);
  } catch (err) { toast(err.message, true); }
}
document.addEventListener("change", (e) => { if (e.target.matches && e.target.matches("select.fbstatus")) setFbStatus(e.target.closest("select")); });
let FB_AFTER = null;
const FBF = { status: "open", q: "" };

async function pageFeedback(my) {
  setNav("feedback"); FB_AFTER = null;
  $app.innerHTML = `<div class="empty">Loading...</div>`;
  const p = new URLSearchParams(); if (FBF.status !== "all") p.set("status", FBF.status); if (FBF.q) p.set("q", FBF.q);
  const d = await api("/api/feedback?" + p); if (my !== ROUTE_SEQ) return;
  const c = d.counts, all = c.open + c.done + c.wontfix;
  $app.innerHTML = `<div class="bar"><b>Feedback</b>
    <div class="seg" id="fbSeg">${[["open", `Open ${c.open}`], ["done", `Worked in ${c.done}`], ["wontfix", `Won't do ${c.wontfix}`], ["all", `All ${all}`]].map(([v, l]) => `<button data-s="${v}" class="${FBF.status === v ? "on" : ""}">${l}</button>`).join("")}</div>
    <input type="search" id="fbq" placeholder="Search text, variant, entity" value="${esc(FBF.q)}" size="24">
    <span class="small">Newest first. Set "Worked in" once the point is in the asset (new prompt, new picture, ...).</span></div>
    <div id="fbItems">${d.items.map((x) => `<div class="fbrow${x.status !== "open" ? " done" : ""}" data-fbrow data-status="${x.status}">
      <a class="fbthumb" href="#/variant/${enc(x.asset_id)}">${x.thumb ? `<img loading="lazy" src="${x.thumb}?w=200" alt="">` : ""}</a>
      <div class="fbbody"><div><a href="#/variant/${enc(x.asset_id)}"><b class="mono">${esc(x.asset_id)}</b></a> <span class="small">${esc([x.entity_name, x.generator].filter(Boolean).join(" / "))}</span>${x.stage ? ` <span class="chip">on ${esc(x.stage)} b${x.build}</span>` : ""}</div>
        <div class="fbtext">${esc(x.text).replace(/\n/g, "<br>")}</div>
        <div class="small">${esc(x.author || "me")} &middot; ${fmtDate(x.ts)}${x.resolved_at ? ` &middot; ${x.status === "wontfix" ? "closed" : "worked in"} ${fmtDate(x.resolved_at)}` : ""}</div>
        <div class="fbnote"><input type="text" data-note="${x.id}" placeholder="Note (what was changed)" value="${esc(x.note || "")}"></div></div>
      <div class="fbctl">${fbSelect(x)}</div></div>`).join("") || `<div class="empty">Nothing here.</div>`}</div>`;
  document.getElementById("fbSeg").onclick = (e) => { const s = e.target.dataset.s; if (!s) return; FBF.status = s; pageFeedback(++ROUTE_SEQ); };
  let tm; document.getElementById("fbq").oninput = (e) => { clearTimeout(tm); tm = setTimeout(() => { FBF.q = e.target.value; pageFeedback(++ROUTE_SEQ); }, 300); };
  document.getElementById("fbItems").onchange = async (e) => {
    const n = e.target.closest("[data-note]"); if (!n) return;
    try { await api("/api/feedback/" + n.dataset.note, { method: "PATCH", json: { note: n.value } }); toast("note saved"); } catch (err) { toast(err.message, true); }
  };
  FB_AFTER = (row, status) => { if (FBF.status !== "all" && FBF.status !== status && row) { row.classList.add("gone"); setTimeout(() => row.remove(), 250); } };
  restoreScroll();
}

let mvLoaded = null;
function loadViewer(glb, id, box) {
  box.innerHTML = `<div class="small">Loading 3D viewer and model (${(glb.size / 1048576).toFixed(1)} MB)...</div>`;
  mvLoaded = mvLoaded || new Promise((res, rej) => { const s = document.createElement("script"); s.type = "module"; s.src = "/static/vendor/model-viewer.min.js"; s.onload = res; s.onerror = rej; document.head.appendChild(s); });
  mvLoaded.then(() => {
    box.innerHTML = `<model-viewer loading="eager" reveal="auto" src="${glb.url}" alt="${esc(id)}" camera-controls auto-rotate shadow-intensity="0.6" exposure="1.1" interaction-prompt="none" environment-image="neutral"></model-viewer>
      <div class="small">Drag to rotate, scroll or pinch to zoom. <a href="${glb.url}" download>download .glb</a></div>`;
    const mv = box.querySelector("model-viewer");
    mv.addEventListener("error", () => { box.insertAdjacentHTML("beforeend", `<div class="small" style="color:var(--bad)">The model could not be shown.</div>`); });
  }).catch(() => { box.innerHTML = `<div class="small">The viewer script failed to load.</div>`; });
}

/* sprite sheet player: rows = facings (0 = up, clockwise), columns = frames; several players can live on one page */
function sheetPlayer(sheets, box) {
  const teams = [...new Set(sheets.map((s) => s.meta.team).filter(Boolean))];
  const clips = [...new Set(sheets.map((s) => s.meta.clip).filter(Boolean))];
  if (!teams.length || !clips.length) { box.innerHTML = `<div class="small">Sprite sheets without team/clip metadata: open them below.</div>`; return; }
  const dirs = ["N (up)", "NE", "E", "SE", "S (down)", "SW", "W", "NW"];
  const st = { team: teams.includes("blue") ? "blue" : teams[0], clip: clips.includes("move") ? "move" : clips[0], facing: 4, fps: 8, img: null };
  box.innerHTML = `<div class="player"><canvas></canvas><div class="ctl">
    <label class="small">Team <select class="pTeam">${teams.map((t) => `<option>${t}</option>`).join("")}</select></label>
    <label class="small">Animation <select class="pClip">${clips.map((t) => `<option>${t}</option>`).join("")}</select></label>
    <label class="small">Facing <select class="pFace">${dirs.map((d, i) => `<option value="${i}">${i}: ${d}</option>`).join("")}</select></label>
    <label class="small">Speed <input type="range" class="pFps" min="2" max="20" value="8"></label>
    <div class="small">Sprite sheet frames at game size; background is a mock ground colour.</div></div></div>`;
  const q = (c) => box.querySelector(c), cv = q("canvas"), cx = cv.getContext("2d");
  q(".pTeam").value = st.team; q(".pClip").value = st.clip; q(".pFace").value = st.facing;
  let frame = 0, last = 0, cur = null;
  function pick() {
    cur = sheets.find((s) => s.meta.team === st.team && s.meta.clip === st.clip);
    if (!cur) { st.img = null; return; }
    const im = new Image(); im.onload = () => { st.img = im; frame = 0; }; im.src = cur.url;
  }
  q(".pTeam").onchange = (e) => { st.team = e.target.value; pick(); };
  q(".pClip").onchange = (e) => { st.clip = e.target.value; pick(); };
  q(".pFace").onchange = (e) => { st.facing = +e.target.value; };
  q(".pFps").oninput = (e) => { st.fps = +e.target.value; };
  pick();
  function tick(t) {
    if (!document.body.contains(cv)) return;
    if (st.img && cur) {
      const fs = cur.meta.frame || 128, n = cur.meta.frames || Math.round(st.img.width / fs);
      const scale = Math.max(1, Math.round(256 / fs * 10) / 10);
      const w = Math.round(fs * Math.min(scale, 3)); if (cv.width !== w) { cv.width = w; cv.height = w; cv.style.width = Math.min(w, 420) + "px"; }
      if (t - last > 1000 / st.fps) { frame = (frame + 1) % n; last = t; }
      cx.clearRect(0, 0, cv.width, cv.height);
      cx.imageSmoothingEnabled = true;
      cx.drawImage(st.img, frame * fs, st.facing * fs, fs, fs, 0, 0, cv.width, cv.height);
    }
    requestAnimationFrame(tick);
  }
  requestAnimationFrame(tick);
}

/* ---------- pipeline (diagram + documentation from /api/pipeline) ---------- */
function mdInline(t) {
  return t.replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
    .replace(/\[([^\]]+)\]\(((?:https?:\/\/|\/|#)[^\s)]*)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
}
/* tiny markdown subset (paragraphs, -, 1., ###, fenced code, `code`, **bold**, [t](url)); everything is escaped first */
function md(src) {
  const lines = esc(src || "").split("\n"); const out = []; let list = null, code = null, para = [];
  const flushP = () => { if (para.length) { out.push("<p>" + mdInline(para.join(" ")) + "</p>"); para = []; } };
  const flushL = () => { if (list) { out.push(`</${list}>`); list = null; } };
  for (const l of lines) {
    if (code !== null) { if (/^```/.test(l)) { out.push("<pre>" + code.join("\n") + "</pre>"); code = null; } else code.push(l); continue; }
    if (/^```/.test(l)) { flushP(); flushL(); code = []; continue; }
    let m;
    if (!l.trim()) { flushP(); flushL(); }
    else if ((m = l.match(/^\s*[-*] (.*)/))) { flushP(); if (list !== "ul") { flushL(); out.push("<ul>"); list = "ul"; } out.push("<li>" + mdInline(m[1]) + "</li>"); }
    else if ((m = l.match(/^\s*\d+\. (.*)/))) { flushP(); if (list !== "ol") { flushL(); out.push("<ol>"); list = "ol"; } out.push("<li>" + mdInline(m[1]) + "</li>"); }
    else if ((m = l.match(/^#{1,4} (.*)/))) { flushP(); flushL(); out.push("<h4>" + mdInline(m[1]) + "</h4>"); }
    else { flushL(); para.push(l.trim()); }
  }
  if (code) out.push("<pre>" + code.join("\n") + "</pre>");
  flushP(); flushL();
  return out.join("");
}

/* layered top-to-bottom layout; back edges (loops) are found by DFS and drawn on the right */
function pipelineLayout(doc) {
  const st = doc.stages, byId = new Map(st.map((x, i) => [x.id, i]));
  let edges = Array.isArray(doc.edges) ? doc.edges.filter((e) => byId.has(e.from) && byId.has(e.to) && e.from !== e.to) : st.slice(1).map((x, i) => ({ from: st[i].id, to: x.id }));
  const adj = st.map(() => []); edges.forEach((e, k) => adj[byId.get(e.from)].push([byId.get(e.to), k]));
  const back = new Set(), state = st.map(() => 0);
  const dfs = (u) => { state[u] = 1; for (const [v, k] of adj[u]) { if (state[v] === 1) back.add(k); else if (state[v] === 0) dfs(v); } state[u] = 2; };
  const hasIn = new Set(edges.map((e) => e.to));
  st.forEach((x, i) => { if (!hasIn.has(x.id) && state[i] === 0) dfs(i); });
  st.forEach((x, i) => { if (state[i] === 0) dfs(i); });
  const fwd = edges.map((e, k) => [byId.get(e.from), byId.get(e.to), k]).filter((x) => !back.has(x[2]));
  const layer = st.map(() => 0);
  for (let it = 0; it < st.length; it++) { let ch = false; for (const [a, b] of fwd) if (layer[b] < layer[a] + 1) { layer[b] = layer[a] + 1; ch = true; } if (!ch) break; }
  const rows = []; st.forEach((x, i) => { (rows[layer[i]] = rows[layer[i]] || []).push(i); });
  return { edges, back, rows: rows.filter(Boolean), layer };
}

function pipelineSvg(doc) {
  const L = pipelineLayout(doc), NW = 220, NH = 62, GX = 36, GY = 54, PAD = 20;
  const rows = L.rows, maxN = Math.max(...rows.map((r) => r.length)), W = maxN * (NW + GX) - GX + PAD * 2;
  const span = (e) => L.layer[idx.get(e.to)] - L.layer[idx.get(e.from)];
  const idx = new Map(doc.stages.map((x, i) => [x.id, i]));
  const nBack = L.edges.filter((e, k) => L.back.has(k)).length, RM = nBack ? 40 + nBack * 24 : 10;
  const nLong = L.edges.filter((e, k) => !L.back.has(k) && span(e) > 1).length, LM = nLong ? 30 + nLong * 24 : 0;
  const pos = new Map();
  rows.forEach((r, ri) => { const w = r.length * (NW + GX) - GX, x0 = PAD + (W - PAD * 2 - w) / 2; r.forEach((i, ci) => pos.set(doc.stages[i].id, { x: x0 + ci * (NW + GX), y: PAD + ri * (NH + GY) })); });
  const H = PAD * 2 + rows.length * (NH + GY) - GY, short = (t, n) => { t = String(t || ""); return t.length > n ? t.slice(0, n - 1) + "…" : t; };
  const labelBox = (x, y, t) => t ? `<rect class="pl-bg" x="${x - t.length * 3.2 - 4}" y="${y - 9}" width="${t.length * 6.4 + 8}" height="16" rx="4"/><text class="pl-lab" x="${x}" y="${y + 3}" text-anchor="middle">${esc(t)}</text>` : "";
  let paths = "", bi = 0, li = 0;
  L.edges.forEach((e, k) => {
    const a = pos.get(e.from), b = pos.get(e.to);
    if (L.back.has(k)) {
      const xr = W - PAD + 22 + (bi++) * 24, sx = a.x + NW, sy = a.y + NH / 2, tx = b.x + NW, ty = b.y + NH / 2;
      paths += `<path class="pl-edge back" marker-end="url(#pl-arr)" d="M${sx},${sy} C${xr},${sy} ${xr},${ty} ${tx},${ty}"/>` + labelBox(xr - 2, (sy + ty) / 2, e.label || "");
    } else if (span(e) > 1) {        // skips a stage: route around the left side so it does not run through the boxes in between
      const xl = PAD - 22 - (li++) * 24, sx = a.x, sy = a.y + NH / 2, tx = b.x, ty = b.y + NH / 2;
      paths += `<path class="pl-edge long" marker-end="url(#pl-arr)" d="M${sx},${sy} C${xl},${sy} ${xl},${ty} ${tx},${ty}"/>` + labelBox(xl + 2, (sy + ty) / 2, e.label || "");
    } else {
      const sx = a.x + NW / 2, sy = a.y + NH, tx = b.x + NW / 2, ty = b.y, my = (sy + ty) / 2;
      paths += `<path class="pl-edge" marker-end="url(#pl-arr)" d="M${sx},${sy} C${sx},${my} ${tx},${my} ${tx},${ty}"/>` + labelBox((sx + tx) / 2 + (sx === tx ? 0 : 0), my, e.label || "");
    }
  });
  let nodes = "";
  const ord = new Map(rows.flat().map((si, n) => [doc.stages[si].id, n + 1]));
  doc.stages.forEach((x) => {
    const p = pos.get(x.id); if (!p) return;
    nodes += `<g class="pl-node kind-${esc(x.kind || "process")} st-${esc(x.status || "live")}" data-stage="${esc(x.id)}" transform="translate(${p.x},${p.y})" tabindex="0" role="link" aria-label="${esc(x.title)}">
      <rect width="${NW}" height="${NH}" rx="10"/><text class="pl-num" x="12" y="21">${ord.get(x.id)}</text>
      <text class="pl-t" x="34" y="21">${esc(short(x.title, 26))}</text>
      <text class="pl-s" x="12" y="40">${esc(short(x.summary || x.tool || "", 36))}</text>
      <text class="pl-s2" x="12" y="55">${esc(short([x.status && x.status !== "live" ? x.status : "", x.runs_on, (STAGE_COUNTS[x.id] || {}).total ? STAGE_COUNTS[x.id].total + " outputs" : ""].filter(Boolean).join(" · "), 40))}</text></g>`;
  });
  return `<svg class="pl-svg" viewBox="${-LM} 0 ${W + RM + LM} ${H}" style="min-width:${Math.min(W + RM + LM, 560)}px" role="img" aria-label="Pipeline diagram">
    <defs><marker id="pl-arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" class="pl-arrow"/></marker></defs>${paths}${nodes}</svg>`;
}

let STAGE_COUNTS = {};
async function pagePipeline(my) {
  setNav("pipeline");
  try { STAGE_COUNTS = (await loadMeta(true)).stages || {}; PIPE = null; } catch (e) { STAGE_COUNTS = {}; }
  let doc = null, missing = false;
  try { doc = await api("/api/pipeline"); } catch (e) { if (/no pipeline/i.test(e.message)) missing = true; else throw e; }
  if (my !== ROUTE_SEQ) return;
  if (missing || !doc) {
    $app.innerHTML = `<div class="bar"><b>Pipeline</b></div><section class="box"><h3>No pipeline configured yet</h3>
      <p>This tab draws the asset pipeline of this installation from a JSON document. Upload one with
      <code>curl -X PUT -H 'Content-Type: application/json' --data-binary @pipeline.json $URL/api/pipeline</code>
      (or <code>tools/gam_client.py pipeline put pipeline.json</code>), or place it at <code>$DATA/pipeline.json</code>.
      A generic example is <code>pipeline.example.json</code> in the repository; the schema is in the README.</p></section>`;
    return;
  }
  const kinds = [["generate", "generate"], ["process", "process"], ["review", "automatic check"], ["gate", "decision"], ["manual", "manual"], ["output", "delivery"]];
  const stages = pipelineLayout(doc).rows.flat().map((i) => doc.stages[i]);   // same order as the numbers in the diagram
  const chips = (a) => (a || []).map((x) => `<span class="badge">${esc(x)}</span>`).join(" ");
  const card = (x, i) => `<section class="box pl-card" id="st-${esc(x.id)}" data-card="${esc(x.id)}">
    <h3><span class="pl-badge kind-${esc(x.kind || "process")}">${i + 1}</span> ${esc(x.title)}
      ${x.status && x.status !== "live" ? `<span class="badge pl-status st-${esc(x.status)}">${esc(x.status)}</span>` : ""}</h3>
    ${x.summary ? `<p class="pl-sum">${mdInline(esc(x.summary))}</p>` : ""}
    <dl class="kv">${x.tool ? `<dt>Tool</dt><dd>${esc(x.tool)}</dd>` : ""}${x.runs_on ? `<dt>Runs on</dt><dd>${esc(x.runs_on)}</dd>` : ""}
      ${(x.inputs || []).length ? `<dt>Input</dt><dd>${chips(x.inputs)}</dd>` : ""}${(x.outputs || []).length ? `<dt>Output</dt><dd>${chips(x.outputs)}</dd>` : ""}
      ${(x.produces || []).length ? `<dt>Ends up in the manager as</dt><dd>${chips(x.produces)}</dd>` : ""}
      ${(STAGE_COUNTS[x.id] || {}).total ? `<dt>Outputs</dt><dd><a href="#/stage/${enc(x.id)}"><b>${STAGE_COUNTS[x.id].total}</b> in the manager</a>: ${["pass", "flag", "fail", "pending", "skipped"].filter((k) => STAGE_COUNTS[x.id][k]).map((k) => `<a class="chip st-${k}" href="#/stage/${enc(x.id)}">${STAGE_COUNTS[x.id][k]} ${k}</a>`).join(" ")}</dd>` : ""}</dl>
    ${x.docs ? `<div class="pl-docs">${md(x.docs)}</div>` : ""}
    ${(x.links || []).length ? `<p>${x.links.map((l) => `<a href="${esc(l.url)}"${/^#/.test(l.url) ? "" : ' target="_blank" rel="noopener"'}>${esc(l.label || l.url)}</a>`).join(" · ")}</p>` : ""}</section>`;
  $app.innerHTML = `<div class="bar"><b>${esc(doc.title || "Pipeline")}</b><span class="small">${stages.length} stages${doc.updated ? " · updated " + esc(doc.updated) : ""} · <a href="/api/pipeline" target="_blank">JSON</a></span></div>
    ${doc.description ? `<div class="pl-desc">${md(doc.description)}</div>` : ""}
    <div class="pl-legend">${kinds.map(([k, l]) => `<span><i class="pl-sw kind-${k}"></i>${l}</span>`).join("")}<span><i class="pl-sw planned"></i>planned</span><span><i class="pl-loop"></i>loop / retry</span></div>
    <div class="pl-wrap">${pipelineSvg(doc)}</div>
    <h2 class="group">Stages <small>click a box in the diagram to jump here</small></h2><div class="layout">${stages.map(card).join("")}</div>
    ${(doc.sections || []).map((x) => `<h2 class="group">${esc(x.title)}</h2><section class="box pl-docs">${md(x.body)}</section>`).join("")}`;
  const jump = (id) => {
    const el = document.getElementById("st-" + id); if (!el) return;
    el.scrollIntoView({ behavior: "smooth", block: "start" }); el.classList.add("flash"); setTimeout(() => el.classList.remove("flash"), 1600);
  };
  $app.onclick = (e) => { const n = e.target.closest("[data-stage]"); if (n) jump(n.dataset.stage); };
  $app.onkeydown = (e) => { if (e.key === "Enter") { const n = e.target.closest && e.target.closest("[data-stage]"); if (n) jump(n.dataset.stage); } };
  restoreScroll();
}

/* ---------- router ---------- */
async function route(keepScroll) {
  const my = ++ROUTE_SEQ;
  $app.onclick = null; $app.onchange = null; $app.onkeydown = null; FB_AFTER = null;
  const back = !PUSHING && keepScroll !== true;      // Back/Forward (or a typed hash): return to the saved position
  PUSHING = false;
  trackHistory();
  const hash = location.hash || "#/";
  RESTORE_Y = keepScroll === true ? window.scrollY : back ? (SCROLL[hash] ?? 0) : 0;
  if (!back && keepScroll !== true) window.scrollTo(0, 0);
  const m = hash.replace(/^#/, "").split("#")[0].split("?")[0].split("/").filter(Boolean).map(decodeURIComponent);
  try {
    if (!m.length || m[0] === "entities") await pageEntities(my);
    else if (m[0] === "entity" && m[1] && m[2] === "edit") await pageEntityForm(my, m[1]);
    else if (m[0] === "entity" && m[1]) await pageEntity(my, m[1]);
    else if (m[0] === "new-entity") await pageEntityForm(my, null);
    else if (m[0] === "explore") await pageExplore(my);
    else if (m[0] === "universes") await pageUniverses(my);
    else if (m[0] === "universe" && m[1] && m[2] === "edit") await pageUniverseForm(my, m[1]);
    else if (m[0] === "universe" && m[1]) await pageUniverse(my, m[1]);
    else if (m[0] === "new-universe") await pageUniverseForm(my, null);
    else if (m[0] === "variant" && m[1] && m[2] === "edit") await pageVariantForm(my, m[1]);
    else if (m[0] === "variant" && m[1]) await pageVariant(my, m[1]);
    else if (m[0] === "new-variant") await pageVariantForm(my, null);
    else if (m[0] === "asset" && m[1]) await pageAsset(my, m[1]);
    else if (m[0] === "boards" || m[0] === "collections") await pageBoards(my);
    else if ((m[0] === "board" || m[0] === "collection") && m[1] && m[2] === "edit") await pageBoardForm(my, m[1]);
    else if (m[0] === "board" || m[0] === "collection") await pageBoard(my, m[1]);
    else if (m[0] === "new-board" || m[0] === "new-collection") await pageBoardForm(my, null);
    else if (m[0] === "stage" && m[1]) await pageStage(my, m[1]);
    else if (m[0] === "feedback") await pageFeedback(my);
    else if (m[0] === "pipeline") await pagePipeline(my);
    else await pageEntities(my);
  } catch (e) { if (my === ROUTE_SEQ) $app.innerHTML = `<div class="empty">Error: ${esc(e.message)}</div>`; }
  if (my === ROUTE_SEQ) { if (RESTORE_Y) window.scrollTo(0, RESTORE_Y); RESTORE_Y = null; }
}
window.addEventListener("hashchange", (e) => {
  // the old page is still on screen here: remember where it was scrolled (does not depend on scroll events having fired)
  try { SCROLL[new URL(e.oldURL).hash || "#/"] = window.scrollY; } catch (err) { /* ignore */ }
  route();
});
(async () => {
  try { SESSION = await api("/api/session"); } catch (e) { /* ignore */ }
  renderWho();
  route();
  refreshBadge();
})();
