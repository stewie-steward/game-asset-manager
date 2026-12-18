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
function badges(a) {
  const h = a.has || {};
  const b = (on, t) => `<span class="badge${on ? " on" : ""}">${t}</span>`;
  return `<div class="badges">${h.concept ? b(1, "concept") : ""}${h.model_image ? b(1, "3D pic") : ""}${h.glb ? b(1, "3D") : ""}${h.sprites ? b(1, "sprites") : ""}${h.gif ? b(1, "gif") : ""}</div>`;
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
const natural = (a, b) => String(a).localeCompare(String(b), undefined, { numeric: true });

/* ---------- overview ---------- */
const DEF = { q: "", group: "category", category: "", entity: "", generator: "", source: "", has: "", rating: "", sort: "id", view: "cards", size: 190, thumb: "concept", collection: "", game: "", tag: "" };
let FILTER = { ...DEF, ...LS.get("filter", {}) };
let LASTLIST = [];

async function pageAssets() {
  setNav("assets");
  META = META || await api("/api/meta");
  const f = FILTER;
  const opts = (arr, cur, all) => `<option value="">${all}</option>` + arr.map((x) => { const v = typeof x === "string" ? x : x.v, l = typeof x === "string" ? x : x.l; return `<option value="${esc(v)}" ${v === cur ? "selected" : ""}>${esc(l)}</option>`; }).join("");
  const ents = META.entities.map((e) => ({ v: e.entity, l: `${e.entity} ${e.name || ""}` }));
  $app.innerHTML = `
  <div class="bar">
    <input type="search" id="q" placeholder="Search id, prompt, notes, tags" value="${esc(f.q)}" size="26">
    <div class="seg" id="groupSeg" title="Group by">${[["category", "Category"], ["entity", "Entity"], ["generator", "Generator"], ["source", "Source"], ["collection", "Collection"], ["none", "None"]].map(([v, l]) => `<button data-g="${v}" class="${f.group === v ? "on" : ""}">${l}</button>`).join("")}</div>
    <select id="fCategory">${opts(META.categories, f.category, "All categories")}</select>
    <select id="fEntity">${opts(ents, f.entity, "All entities")}</select>
    <select id="fGenerator">${opts(META.generators, f.generator, "All generators")}</select>
    <select id="fSource">${opts(META.sources, f.source, "All sources")}</select>
    <select id="fCollection">${opts(META.collections.map((c) => ({ v: c.slug, l: c.title || c.slug })), f.collection, "All collections")}</select>
    <select id="fHas">${opts([{ v: "concept", l: "with concept" }, { v: "model_image", l: "with 3D picture" }, { v: "glb", l: "with 3D model" }, { v: "sprites", l: "with sprites" }, { v: "gif", l: "with gifs" }], f.has, "Any stage")}</select>
    <select id="fRating">${opts([{ v: "unrated", l: "not rated" }, { v: "any", l: "rated" }, { v: "3", l: "3+ stars" }, { v: "4", l: "4+ stars" }, { v: "5", l: "5 stars" }, { v: "fb", l: "has feedback" }], f.rating, "Any rating")}</select>
    <select id="fSort">${opts([{ v: "rating", l: "sort: rating" }, { v: "newest", l: "sort: newest" }], f.sort === "id" ? "" : f.sort, "sort: id")}</select>
    <div class="seg" id="viewSeg" title="Layout">${[["cards", "Cards"], ["rows", "Rows"]].map(([v, l]) => `<button data-v="${v}" class="${f.view === v ? "on" : ""}">${l}</button>`).join("")}</div>
    <div class="seg" id="thumbSeg" title="Card picture">${[["concept", "Concept"], ["model", "3D"]].map(([v, l]) => `<button data-t="${v}" class="${f.thumb === v ? "on" : ""}">${l}</button>`).join("")}</div>
    <label>Size <input type="range" id="size" min="110" max="360" value="${f.size}"></label>
    <button id="reset" class="ghost">Reset</button>
    <span class="count" id="count"></span>
  </div>
  <div id="list"><div class="empty">Loading...</div></div>`;
  const save = () => LS.set("filter", FILTER);
  const reload = () => { save(); loadList(); };
  const bind = (id, key) => (document.getElementById(id).onchange = (e) => { FILTER[key] = e.target.value; reload(); });
  bind("fCategory", "category"); bind("fEntity", "entity"); bind("fGenerator", "generator"); bind("fSource", "source");
  bind("fCollection", "collection"); bind("fHas", "has"); bind("fRating", "rating"); bind("fSort", "sort");
  let tm; document.getElementById("q").oninput = (e) => { clearTimeout(tm); tm = setTimeout(() => { FILTER.q = e.target.value; reload(); }, 250); };
  document.getElementById("groupSeg").onclick = (e) => { const g = e.target.dataset.g; if (!g) return; FILTER.group = g; save(); pageAssets(); };
  document.getElementById("viewSeg").onclick = (e) => { const v = e.target.dataset.v; if (!v) return; FILTER.view = v; save(); pageAssets(); };
  document.getElementById("thumbSeg").onclick = (e) => { const t = e.target.dataset.t; if (!t) return; FILTER.thumb = t; save(); pageAssets(); };
  document.getElementById("size").oninput = (e) => { FILTER.size = +e.target.value; save(); document.getElementById("list").style.setProperty("--card", FILTER.size + "px"); };
  document.getElementById("reset").onclick = () => { FILTER = { ...DEF }; save(); pageAssets(); };
  loadList();
}

async function loadList() {
  const f = FILTER, p = new URLSearchParams();
  if (f.q) p.set("q", f.q);
  ["category", "entity", "generator", "source", "collection", "has", "game", "tag"].forEach((k) => f[k] && p.set(k, f[k]));
  if (f.rating === "unrated") p.set("unrated", "1");
  else if (f.rating === "fb") p.set("with_feedback", "1");
  else if (f.rating === "any") p.set("min_rating", "0.5");
  else if (f.rating) p.set("min_rating", f.rating);
  p.set("sort", f.sort); p.set("voter", voter());
  const d = await api("/api/assets?" + p);
  LASTLIST = d.items.map((a) => a.id);
  sessionStorage.setItem("gam.list", JSON.stringify(LASTLIST));
  document.getElementById("count").textContent = `${d.total} assets`;
  const el = document.getElementById("list");
  el.style.setProperty("--card", f.size + "px");
  if (!d.items.length) { el.innerHTML = `<div class="empty">No assets match.</div>`; return; }
  const key = (a) => {
    switch (f.group) {
      case "category": return [a.category || "(none)"];
      case "entity": return [`${a.entity || "(none)"} ${a.entity_name || ""}`.trim()];
      case "generator": return [a.generator || "(none)"];
      case "source": return [a.source || "(none)"];
      case "collection": return a.collections.length ? a.collections : ["(in no collection)"];
      default: return [""];
    }
  };
  const row = (a) => `<div class="rowitem" data-id="${esc(a.id)}">
      <a href="#/asset/${enc(a.id)}" class="rpic">${a.concept_thumb ? `<img loading="lazy" src="${a.concept_thumb}" alt="">` : ""}</a>
      <a href="#/asset/${enc(a.id)}" class="rpic">${a.model_thumb ? `<img loading="lazy" src="${a.model_thumb}" alt="">` : ""}</a>
      <div class="rpic">${a.gif ? `<img loading="lazy" src="${a.gif}" alt="">` : ""}</div>
      <div class="rinfo"><a href="#/asset/${enc(a.id)}"><b class="mono">${esc(a.id)}</b></a> <span class="small">${esc([a.entity_name, a.generator, a.style].filter(Boolean).join(" / "))}</span>
        ${a.excerpt ? `<div class="small excerpt" title="click to expand">${esc(a.excerpt)}</div>` : ""}
        <div class="chips">${a.collections.map((c) => `<a class="chip" href="#/collection/${enc(c)}">${esc(c)}</a>`).join("")}</div>${badges(a)}</div>
      <div class="rrate">${stars(0, true, a.mine, true)}<div class="avg">${a.rating.count ? "avg " + a.rating.avg.toFixed(1) + " (" + a.rating.count + ")" : "not rated"}</div><a class="avg" href="#/asset/${enc(a.id)}">${a.feedback_count ? "&#128172; " + a.feedback_count : "feedback"}</a></div></div>`;
  const groups = new Map();
  d.items.forEach((a) => key(a).forEach((k) => { if (!groups.has(k)) groups.set(k, []); groups.get(k).push(a); }));
  const names = [...groups.keys()].sort(natural);
  const card = (a) => {
    const t = f.thumb === "model" ? (a.model_thumb || a.concept_thumb) : (a.concept_thumb || a.model_thumb);
    const sub = [a.entity_name, a.generator].filter(Boolean).join(" / ");
    return `<a class="card" href="#/asset/${enc(a.id)}"><div class="img">${t ? `<img loading="lazy" src="${t}" alt="${esc(a.id)}">` : `<span class="small">no picture</span>`}</div>
      <div class="meta"><span class="id">${esc(a.id)}</span><span class="sub" title="${esc(sub)}">${esc(sub)}</span>
      <span>${ratingLine(a.rating)}${a.feedback_count ? ` <span class="avg" title="feedback entries">&#128172; ${a.feedback_count}</span>` : ""}</span>${badges(a)}</div></a>`;
  };
  el.innerHTML = names.map((n) => `${n ? `<h2 class="group">${esc(n)} <small>${groups.get(n).length}</small></h2>` : ""}${f.view === "rows" ? `<div class="rows">${groups.get(n).map(row).join("")}</div>` : `<div class="grid">${groups.get(n).map(card).join("")}</div>`}`).join("");
  el.onclick = async (e) => {
    const ex = e.target.closest(".excerpt"); if (ex) { ex.classList.toggle("open"); return; }
    const st = e.target.closest(".stars.edit span"); if (!st) return;
    const rw = st.closest(".rowitem"), box = st.closest(".stars"); const cur = +box.dataset.mine || 0, s_ = +st.dataset.s, v = s_ === cur ? 0 : s_;
    try {
      const r = await api(`/api/assets/${enc(rw.dataset.id)}/rating`, { method: "POST", json: { stars: v, voter: voter() } });
      box.dataset.mine = v; box.querySelectorAll("span").forEach((x) => x.classList.toggle("f", +x.dataset.s <= v));
      rw.querySelector(".rrate .avg").textContent = r.rating.count ? `avg ${r.rating.avg.toFixed(1)} (${r.rating.count})` : "not rated";
    } catch (err) { alert(err.message); }
  };
}

/* ---------- asset detail ---------- */
async function pageAsset(id) {
  setNav("assets");
  let a;
  try { a = await api("/api/assets/" + enc(id)); } catch (e) { $app.innerHTML = `<div class="empty">Asset not found: ${esc(id)}. <a href="#/">Back</a></div>`; return; }
  const list = JSON.parse(sessionStorage.getItem("gam.list") || "[]");
  const ix = list.indexOf(id);
  const prev = ix > 0 ? list[ix - 1] : null, next = ix >= 0 && ix < list.length - 1 ? list[ix + 1] : null;
  const F = (k) => a.files.filter((f) => f.kind === k);
  const concept = F("concept_image"), models = F("model_image"), glb = F("model_glb")[0], sheets = F("sprite_sheet"), gifs = F("gif");
  const mine = (a.ratings.find((r) => r.voter === voter()) || {}).stars || 0;
  const kv = [["Entity", [a.entity, a.entity_name].filter(Boolean).join(" ")], ["Category", a.category], ["Generator", a.generator], ["Style / LoRA", a.style], ["Seed", a.seed],
    ["Status", a.status], ["Source", a.source], ["Original code", a.original_code], ["Games", (a.games || []).join(", ")], ["Created", fmtDate(a.created_at)]]
    .filter(([, v]) => v);
  const copy = (txt) => `<button class="ghost" data-copy="${esc(txt)}">Copy</button>`;
  $app.innerHTML = `
  <div class="navrow"><a href="#/">&larr; All assets</a><span>${prev ? `<a href="#/asset/${enc(prev)}">&lsaquo; ${esc(prev)}</a>` : ""} ${next ? `&nbsp; <a href="#/asset/${enc(next)}">${esc(next)} &rsaquo;</a>` : ""}</span></div>
  <div class="layout">
  <section class="box"><div class="row"><h1 style="margin:0;font-family:ui-monospace,monospace">${esc(a.id)}</h1><span style="font-size:18px">${esc(a.name || "")}</span>
    <span class="spacer"></span><div id="rateBox" style="text-align:right">${stars(0, true, mine)}<div class="small" id="rateInfo">${a.rating.count ? `average ${a.rating.avg.toFixed(1)} from ${a.rating.count} vote(s)` : "no votes yet"} &middot; click a star (again to clear)</div></div></div>
    <div class="chips" style="margin-top:8px">${(a.tags || []).map((t) => `<span class="chip">${esc(t)}</span>`).join("")}</div>
    <dl class="kv" style="margin-top:10px">${kv.map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join("")}</dl>
    ${a.notes ? `<p>${esc(a.notes)}</p>` : ""}</section>

  <section class="box"><h3>Concept</h3><div class="two"><div>${concept.length ? concept.map((f) => `<img class="pic" src="${f.thumb}?w=900" data-zoom="${f.url}" alt="${esc(a.id)}">`).join("") : `<div class="small">No concept picture.</div>`}</div>
    <div><div class="row"><b>Concept prompt</b> ${a.concept_prompt ? copy(a.concept_prompt) : ""}</div>${a.concept_prompt ? `<div class="prompt">${esc(a.concept_prompt)}</div>` : `<div class="small">none</div>`}
    ${a.negative_prompt ? `<div class="row" style="margin-top:8px"><b>Negative prompt</b></div><div class="prompt">${esc(a.negative_prompt)}</div>` : ""}</div></div></section>

  <section class="box"><h3>3D model</h3><div class="two"><div>${models.length ? `<img class="pic" src="${models[0].thumb}?w=900" data-zoom="${models[0].url}" alt="3D iso">` : `<div class="small">No 3D picture.</div>`}
    ${models.length > 1 ? `<div class="thumbs" style="margin-top:8px">${models.slice(1).map((f) => `<img src="${f.thumb}?w=300" data-zoom="${f.url}" alt="${esc(f.label || f.name)}" title="${esc(f.label || f.name)}" style="height:90px">`).join("")}</div>` : ""}</div>
    <div><div class="row"><b>3D model prompt / method</b> ${a.model_prompt ? copy(a.model_prompt) : ""}</div>
    ${a.model_method ? `<p style="margin:6px 0">${esc(a.model_method)}</p>` : ""}${a.model_prompt ? `<div class="prompt">${esc(a.model_prompt)}</div>` : `<div class="small">No text prompt (image to 3D).</div>`}
    <div style="margin-top:12px" id="viewerBox">${glb ? `<button class="primary" id="loadViewer">Open 3D viewer (${(glb.size / 1048576).toFixed(1)} MB)</button> <a href="${glb.url}" download>download .glb</a>` : `<span class="small">No 3D model file.</span>`}</div></div></div></section>

  <section class="box"><h3>Sprites</h3>${sheets.length ? `<div id="playerBox"></div><div class="thumbs" style="margin-top:12px">${sheets.map((f) => `<a href="${f.url}" data-zoom="${f.url}"><img src="${f.thumb}?w=420" alt="${esc(f.name)}" title="${esc(f.label || f.name)}" style="height:110px;image-rendering:auto"></a>`).join("")}</div>` : `<div class="small">No sprite sheets.</div>`}</section>

  <section class="box"><h3>Animations (gif)</h3>${gifs.length ? `<div class="gifs">${gifs.map((f) => `<figure><img loading="lazy" src="${f.url}" alt="${esc(f.name)}"><figcaption>${esc(f.label || f.name)}</figcaption></figure>`).join("")}</div>` : `<div class="small">No gifs.</div>`}</section>

  <section class="box"><h3>Collections</h3>${a.collections.length ? `<div class="chips">${a.collections.map((c) => `<a class="chip" href="#/collection/${enc(c.slug)}">${esc(c.title || c.slug)}</a>`).join("")}</div>` : `<div class="small">Not in a collection.</div>`}
    ${a.pictures.length ? `<div class="pictures" style="margin-top:12px">${a.pictures.map((p) => `<figure><img loading="lazy" src="${p.thumb}?w=600" data-zoom="${p.url}" alt=""><figcaption><a href="#/collection/${enc(p.slug)}">${esc(p.collection_title || p.slug)}</a>: ${esc(p.caption || "")}</figcaption></figure>`).join("")}</div>` : ""}</section>

  <section class="box"><h3>Feedback</h3><textarea id="fbText" placeholder="What should be changed? (e.g. more red, thicker barrel, helmet too round)"></textarea>
    <div class="row" style="margin-top:6px"><button class="primary" id="fbSend">Add feedback</button><span class="small" id="fbMsg"></span></div>
    <div id="fbList">${a.feedback.map(fbHtml).join("") || `<div class="small" style="margin-top:8px">No feedback yet.</div>`}</div></section>
  </div>`;

  document.querySelectorAll("[data-copy]").forEach((b) => (b.onclick = () => { navigator.clipboard?.writeText(b.dataset.copy); b.textContent = "Copied"; }));
  const se = document.getElementById("starEdit");
  se.onclick = async (e) => {
    const s = +e.target.dataset.s; if (!s) return;
    const stars_ = s === mineNow() ? 0 : s;
    try {
      const r = await api(`/api/assets/${enc(id)}/rating`, { method: "POST", json: { stars: stars_, voter: voter() } });
      se.dataset.mine = stars_;
      se.querySelectorAll("span").forEach((x) => x.classList.toggle("f", +x.dataset.s <= stars_));
      document.getElementById("rateInfo").textContent = r.rating.count ? `saved. average ${r.rating.avg.toFixed(1)} from ${r.rating.count} vote(s)` : "rating cleared";
    } catch (err) { document.getElementById("rateInfo").textContent = "error: " + err.message; }
  };
  se.dataset.mine = mine;
  function mineNow() { return +se.dataset.mine; }
  document.getElementById("fbSend").onclick = async () => {
    const t = document.getElementById("fbText").value.trim(); if (!t) return;
    try {
      const r = await api(`/api/assets/${enc(id)}/feedback`, { method: "POST", json: { text: t, author: voter() } });
      document.getElementById("fbText").value = "";
      const l = document.getElementById("fbList"); if (l.querySelector(".fb") === null) l.innerHTML = "";
      l.insertAdjacentHTML("afterbegin", fbHtml(r)); document.getElementById("fbMsg").textContent = "saved";
    } catch (err) { document.getElementById("fbMsg").textContent = "error: " + err.message; }
  };
  $app.onclick = async (e) => {
    const d = e.target.closest("[data-delfb]");
    if (d && confirm("Delete this feedback?")) { await api("/api/feedback/" + d.dataset.delfb, { method: "DELETE" }); d.closest(".fb").remove(); }
  };
  const lv = document.getElementById("loadViewer");
  if (lv) lv.onclick = () => loadViewer(glb, a.id);
  if (sheets.length) sheetPlayer(sheets);
}
const fbHtml = (x) => `<div class="fb"><small>${esc(x.author || "me")} &middot; ${fmtDate(x.ts)} <a href="#" data-delfb="${x.id}" onclick="return false" title="delete">&times;</a></small><div>${esc(x.text).replace(/\n/g, "<br>")}</div></div>`;

let mvLoaded = null;
function loadViewer(glb, id) {
  const box = document.getElementById("viewerBox");
  box.innerHTML = `<div class="small">Loading 3D viewer and model (${(glb.size / 1048576).toFixed(1)} MB)...</div>`;
  mvLoaded = mvLoaded || new Promise((res, rej) => { const s = document.createElement("script"); s.type = "module"; s.src = "/static/vendor/model-viewer.min.js"; s.onload = res; s.onerror = rej; document.head.appendChild(s); });
  mvLoaded.then(() => {
    box.innerHTML = `<model-viewer loading="eager" reveal="auto" src="${glb.url}" alt="${esc(id)}" camera-controls auto-rotate shadow-intensity="0.6" exposure="1.1" interaction-prompt="none" environment-image="neutral"></model-viewer>
      <div class="small">Drag to rotate, scroll or pinch to zoom. <a href="${glb.url}" download>download .glb</a></div>`;
    const mv = box.querySelector("model-viewer");
    mv.addEventListener("error", () => { box.insertAdjacentHTML("beforeend", `<div class="small" style="color:var(--bad)">The model could not be shown.</div>`); });
  }).catch(() => { box.innerHTML = `<div class="small">The viewer script failed to load.</div>`; });
}

/* sprite sheet player: rows = facings (0 = up, clockwise), columns = frames */
function sheetPlayer(sheets) {
  const box = document.getElementById("playerBox");
  const teams = [...new Set(sheets.map((s) => s.meta.team).filter(Boolean))];
  const clips = [...new Set(sheets.map((s) => s.meta.clip).filter(Boolean))];
  if (!teams.length || !clips.length) { box.remove(); return; }
  const dirs = ["N (up)", "NE", "E", "SE", "S (down)", "SW", "W", "NW"];
  const st = { team: teams.includes("blue") ? "blue" : teams[0], clip: clips.includes("move") ? "move" : clips[0], facing: 4, fps: 8, img: null };
  box.innerHTML = `<div class="player"><canvas id="cv"></canvas><div class="ctl">
    <label class="small">Team <select id="pTeam">${teams.map((t) => `<option>${t}</option>`).join("")}</select></label>
    <label class="small">Animation <select id="pClip">${clips.map((t) => `<option>${t}</option>`).join("")}</select></label>
    <label class="small">Facing <select id="pFace">${dirs.map((d, i) => `<option value="${i}">${i}: ${d}</option>`).join("")}</select></label>
    <label class="small">Speed <input type="range" id="pFps" min="2" max="20" value="8"></label>
    <div class="small">Sprite sheet frames at game size; background is a mock ground colour.</div></div></div>`;
  const cv = document.getElementById("cv"), cx = cv.getContext("2d");
  document.getElementById("pTeam").value = st.team; document.getElementById("pClip").value = st.clip; document.getElementById("pFace").value = st.facing;
  let frame = 0, last = 0, cur = null;
  function pick() {
    cur = sheets.find((s) => s.meta.team === st.team && s.meta.clip === st.clip);
    if (!cur) { st.img = null; return; }
    const im = new Image(); im.onload = () => { st.img = im; frame = 0; }; im.src = cur.url;
  }
  document.getElementById("pTeam").onchange = (e) => { st.team = e.target.value; pick(); };
  document.getElementById("pClip").onchange = (e) => { st.clip = e.target.value; pick(); };
  document.getElementById("pFace").onchange = (e) => { st.facing = +e.target.value; };
  document.getElementById("pFps").oninput = (e) => { st.fps = +e.target.value; };
  pick();
  function tick(t) {
    if (!document.body.contains(cv)) return;
    if (st.img && cur) {
      const fs = cur.meta.frame || 128, n = cur.meta.frames || Math.round(st.img.width / fs);
      const disp = Math.min(fs, 384); const scale = Math.max(1, Math.round(256 / fs * 10) / 10);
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

/* ---------- collections ---------- */
async function pageCollections() {
  setNav("collections");
  const d = await api("/api/collections");
  const groups = new Map();
  d.items.forEach((c) => { const k = c.generator || "Mixed / by game"; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(c); });
  $app.innerHTML = `<div class="bar"><b>Collections</b><span class="small">A collection is a set of assets and pictures belonging together: a generation run, a demo page, an in-game context screenshot.</span></div>` +
    ([...groups.keys()].sort(natural).map((k) => `<h2 class="group">${esc(k)} <small>${groups.get(k).length}</small></h2><div class="grid" style="--card:240px">${groups.get(k).map((c) => `
    <a class="card" href="#/collection/${enc(c.slug)}"><div class="img">${c.cover ? `<img loading="lazy" src="${c.cover}" alt="">` : ""}</div><div class="meta"><span class="id" style="font-family:inherit">${esc(c.title || c.slug)}</span>
    <span class="sub">${c.asset_count} assets &middot; ${c.picture_count} pictures${c.game ? " &middot; " + esc(c.game) : ""}</span></div></a>`).join("")}</div>`).join("") || `<div class="empty">No collections yet.</div>`);
}

async function pageCollection(slug) {
  setNav("collections");
  let c; try { c = await api("/api/collections/" + enc(slug)); } catch (e) { $app.innerHTML = `<div class="empty">Collection not found. <a href="#/collections">Back</a></div>`; return; }
  const dl = c.pictures.filter((p) => p.kind === "download"), pics = c.pictures.filter((p) => p.kind !== "download");
  $app.innerHTML = `<div class="navrow"><a href="#/collections">&larr; Collections</a></div>
  <section class="box"><h1 style="margin:0 0 6px">${esc(c.title || c.slug)}</h1>
    <div class="chips">${c.generator ? `<span class="chip">${esc(c.generator)}</span>` : ""}${c.game ? `<span class="chip">${esc(c.game)}</span>` : ""}${c.source ? `<span class="chip">${esc(c.source)}</span>` : ""}</div>
    <p>${esc(c.description || "")}</p>
    <div class="row">${c.site_url ? `<a class="chip" href="${c.site_url}" target="_blank" rel="noopener"><b>Open demo page</b></a>` : ""}${dl.map((p) => `<a class="chip" href="${p.url}" target="_blank" rel="noopener">${esc(p.caption || p.path)}</a>`).join("")}</div></section>
  ${pics.length ? `<h2 class="group">Pictures <small>${pics.length}</small></h2><div class="pictures">${pics.map((p) => `<figure><img loading="lazy" src="${p.thumb}?w=700" data-zoom="${p.url}" alt=""><figcaption>${esc(p.caption || p.path)}${p.assets.length ? `<br>${p.assets.map((x) => `<a href="#/asset/${enc(x)}">${esc(x)}</a>`).join(" ")}` : ""}</figcaption></figure>`).join("")}</div>` : ""}
  <h2 class="group">Assets <small>${c.assets.length}</small></h2>
  <div class="grid" style="--card:170px">${c.assets.map((a) => { const t = a.concept_thumb || a.model_thumb; return `<a class="card" href="#/asset/${enc(a.id)}"><div class="img">${t ? `<img loading="lazy" src="${t}" alt="">` : ""}</div><div class="meta"><span class="id">${esc(a.id)}</span><span>${ratingLine(a.rating)}</span></div></a>`; }).join("")}</div>`;
}

/* ---------- router ---------- */
async function route() {
  window.scrollTo(0, 0);
  const h = location.hash.replace(/^#/, "") || "/";
  const m = h.split("/").filter(Boolean).map(decodeURIComponent);
  try {
    if (!m.length) await pageAssets();
    else if (m[0] === "asset" && m[1]) await pageAsset(m[1]);
    else if (m[0] === "collections") await pageCollections();
    else if (m[0] === "collection" && m[1]) await pageCollection(m[1]);
    else await pageAssets();
  } catch (e) { $app.innerHTML = `<div class="empty">Error: ${esc(e.message)}</div>`; }
}
window.addEventListener("hashchange", route);
(async () => {
  try { SESSION = await api("/api/session"); } catch (e) { /* ignore */ }
  renderWho();
  route();
})();
