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
function getContext() { try { const c = JSON.parse(sessionStorage.getItem("gam.list") || "null"); return c && Array.isArray(c.ids) ? c : { ids: [], origin: "#/", label: "All assets" }; } catch (e) { return { ids: [], origin: "#/", label: "All assets" }; } }

async function refreshBadge() {
  try {
    const m = await loadMeta(true);
    const n = (m.feedback || {}).open || 0;
    const el = document.getElementById("fbBadge"); el.textContent = n; el.hidden = !n;
  } catch (e) { /* ignore */ }
}

/* ---------- overview ---------- */
const DEF = { q: "", group: "category", category: "", entity: "", generator: "", source: "", has: "", rating: "", sort: "id", view: "cards", size: 190, thumb: "concept", collection: "", game: "", tag: "" };
let FILTER = { ...DEF, ...LS.get("filter", {}) };

async function pageAssets(my) {
  setNav("assets");
  await loadMeta(); if (my !== ROUTE_SEQ) return;
  const f = FILTER;
  const opts = (arr, cur, all) => `<option value="">${all}</option>` + arr.map((x) => { const v = typeof x === "string" ? x : x.v, l = typeof x === "string" ? x : x.l; return `<option value="${esc(v)}" ${v === cur ? "selected" : ""}>${esc(l)}</option>`; }).join("");
  const ents = META.entities.map((e) => ({ v: e.code, l: `${e.name} (${e.count})` }));
  $app.innerHTML = `
  <div class="bar">
    <input type="search" id="q" placeholder="Search id, entity, description, prompt, notes, tags" value="${esc(f.q)}" size="26">
    <a class="btn primary" href="#/new-asset">+ New asset</a>
    <div class="seg" id="groupSeg" title="Group by">${[["category", "Category"], ["entity", "Entity"], ["generator", "Generator"], ["source", "Source"], ["collection", "Collection"], ["none", "None"]].map(([v, l]) => `<button data-g="${v}" class="${f.group === v ? "on" : ""}">${l}</button>`).join("")}</div>
    <select id="fCategory">${opts(META.categories, f.category, "All categories")}</select>
    <select id="fEntity">${opts(ents, f.entity, "All entities")}</select>
    <select id="fGenerator">${opts(META.generators, f.generator, "All generators")}</select>
    <select id="fSource">${opts(META.sources, f.source, "All sources")}</select>
    <select id="fCollection">${opts(META.collections.map((c) => ({ v: c.slug, l: c.title || c.slug })), f.collection, "All collections")}</select>
    <select id="fHas">${opts([{ v: "concept", l: "with concept" }, { v: "model_image", l: "with 3D picture" }, { v: "glb", l: "with 3D model" }, { v: "sprites", l: "with sprites" }, { v: "gif", l: "with gifs" }], f.has, "Any stage")}</select>
    <select id="fRating">${opts([{ v: "unrated", l: "not rated" }, { v: "any", l: "rated" }, { v: "3", l: "3+ stars" }, { v: "4", l: "4+ stars" }, { v: "5", l: "5 stars" }, { v: "fb_open", l: "open feedback" }, { v: "fb", l: "has feedback" }], f.rating, "Any rating")}</select>
    <select id="fSort">${opts([{ v: "rating", l: "sort: rating" }, { v: "newest", l: "sort: newest" }], f.sort === "id" ? "" : f.sort, "sort: id")}</select>
    <div class="seg" id="viewSeg" title="Layout">${[["cards", "Cards"], ["rows", "Rows"]].map(([v, l]) => `<button data-v="${v}" class="${f.view === v ? "on" : ""}">${l}</button>`).join("")}</div>
    <div class="seg" id="thumbSeg" title="Card picture">${[["concept", "Concept"], ["model", "3D"]].map(([v, l]) => `<button data-t="${v}" class="${f.thumb === v ? "on" : ""}">${l}</button>`).join("")}</div>
    <label>Size <input type="range" id="size" min="110" max="360" value="${f.size}"></label>
    <button id="reset" class="ghost">Reset</button>
    <span class="count" id="count"></span>
  </div>
  <div id="list"><div class="empty">Loading...</div></div>`;
  const save = () => LS.set("filter", FILTER);
  const reload = () => { save(); loadList(my); };
  const bind = (id, key) => (document.getElementById(id).onchange = (e) => { FILTER[key] = e.target.value; reload(); });
  bind("fCategory", "category"); bind("fEntity", "entity"); bind("fGenerator", "generator"); bind("fSource", "source");
  bind("fCollection", "collection"); bind("fHas", "has"); bind("fRating", "rating"); bind("fSort", "sort");
  let tm; document.getElementById("q").oninput = (e) => { clearTimeout(tm); tm = setTimeout(() => { FILTER.q = e.target.value; reload(); }, 250); };
  const rerender = () => { save(); pageAssets(my); };
  document.getElementById("groupSeg").onclick = (e) => { const g = e.target.dataset.g; if (!g) return; FILTER.group = g; rerender(); };
  document.getElementById("viewSeg").onclick = (e) => { const v = e.target.dataset.v; if (!v) return; FILTER.view = v; rerender(); };
  document.getElementById("thumbSeg").onclick = (e) => { const t = e.target.dataset.t; if (!t) return; FILTER.thumb = t; rerender(); };
  document.getElementById("size").oninput = (e) => { FILTER.size = +e.target.value; save(); document.getElementById("list").style.setProperty("--card", FILTER.size + "px"); };
  document.getElementById("reset").onclick = () => { FILTER = { ...DEF }; rerender(); };
  await loadList(my);
}

async function loadList(my) {
  const f = FILTER, p = new URLSearchParams();
  if (f.q) p.set("q", f.q);
  ["category", "entity", "generator", "source", "collection", "has", "game", "tag"].forEach((k) => f[k] && p.set(k, f[k]));
  if (f.rating === "unrated") p.set("unrated", "1");
  else if (f.rating === "fb") p.set("with_feedback", "1");
  else if (f.rating === "fb_open") p.set("with_feedback", "open");
  else if (f.rating === "any") p.set("min_rating", "0.5");
  else if (f.rating) p.set("min_rating", f.rating);
  p.set("sort", f.sort); p.set("voter", voter());
  const d = await api("/api/assets?" + p);
  if (my !== ROUTE_SEQ) return;
  listContext(d.items.map((a) => a.id), "#/", "All assets");
  document.getElementById("count").textContent = `${d.total} assets`;
  const el = document.getElementById("list");
  el.style.setProperty("--card", f.size + "px");
  if (!d.items.length) { el.innerHTML = `<div class="empty">No assets match.</div>`; return; }
  const key = (a) => {
    switch (f.group) {
      case "category": return [a.category || "(none)"];
      case "entity": return [a.entity_name || a.entity || "(none)"];
      case "generator": return [a.generator || "(none)"];
      case "source": return [a.source || "(none)"];
      case "collection": return a.collections.length ? a.collections : ["(in no collection)"];
      default: return [""];
    }
  };
  const fbChip = (a) => a.feedback_count ? `&#128172; ${a.feedback_count}${a.feedback_open ? ` (${a.feedback_open} open)` : ""}` : "feedback";
  const row = (a) => `<div class="rowitem" data-id="${esc(a.id)}">
      <a href="#/asset/${enc(a.id)}" class="rpic">${a.concept_thumb ? `<img loading="lazy" src="${a.concept_thumb}" alt="">` : ""}</a>
      <a href="#/asset/${enc(a.id)}" class="rpic">${a.model_thumb ? `<img loading="lazy" src="${a.model_thumb}" alt="">` : ""}</a>
      <div class="rpic">${a.gif ? `<img loading="lazy" src="${a.gif}" alt="">` : ""}</div>
      <div class="rinfo"><a href="#/asset/${enc(a.id)}"><b class="mono">${esc(a.id)}</b></a> <span class="small">${esc([a.entity_name, a.generator, a.style].filter(Boolean).join(" / "))}</span>
        ${a.description ? `<div class="small">${esc(a.description)}</div>` : ""}
        ${a.excerpt ? `<div class="small excerpt" title="click to expand">${esc(a.excerpt)}</div>` : ""}
        <div class="chips">${a.collections.map((c) => `<a class="chip" href="#/collection/${enc(c)}">${esc(c)}</a>`).join("")}</div>${badges(a)}</div>
      <div class="rrate">${stars(0, true, a.mine, true)}<div class="avg">${a.rating.count ? "avg " + a.rating.avg.toFixed(1) + " (" + a.rating.count + ")" : "not rated"}</div><a class="avg" href="#/asset/${enc(a.id)}">${fbChip(a)}</a></div></div>`;
  const groups = new Map();
  d.items.forEach((a) => key(a).forEach((k) => { if (!groups.has(k)) groups.set(k, []); groups.get(k).push(a); }));
  const names = [...groups.keys()].sort(natural);
  const card = (a) => {
    const t = f.thumb === "model" ? (a.model_thumb || a.concept_thumb) : (a.concept_thumb || a.model_thumb);
    const sub = [a.entity_name, a.generator].filter(Boolean).join(" / ");
    return `<a class="card" href="#/asset/${enc(a.id)}"><div class="img">${t ? `<img loading="lazy" src="${t}" alt="${esc(a.id)}">` : `<span class="small">no picture</span>`}</div>
      <div class="meta"><span class="id">${esc(a.id)}</span><span class="sub" title="${esc(sub)}">${esc(sub)}</span>
      <span>${ratingLine(a.rating)}${a.feedback_count ? ` <span class="avg" title="feedback entries${a.feedback_open ? ", " + a.feedback_open + " open" : ""}">&#128172; ${a.feedback_count}</span>` : ""}</span>${badges(a)}</div></a>`;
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
  restoreScroll();
}
function restoreScroll() { if (RESTORE_Y !== null) { window.scrollTo(0, RESTORE_Y); RESTORE_Y = null; } }
let RESTORE_Y = null;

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
    <input type="search" id="fbq" placeholder="Search text, asset, entity" value="${esc(FBF.q)}" size="24">
    <span class="small">Newest first. Set "Worked in" once the point is in the asset (new prompt, new picture, ...).</span></div>
    <div id="fbItems">${d.items.map((x) => `<div class="fbrow${x.status !== "open" ? " done" : ""}" data-fbrow data-status="${x.status}">
      <a class="fbthumb" href="#/asset/${enc(x.asset_id)}">${x.thumb ? `<img loading="lazy" src="${x.thumb}?w=200" alt="">` : ""}</a>
      <div class="fbbody"><div><a href="#/asset/${enc(x.asset_id)}"><b class="mono">${esc(x.asset_id)}</b></a> <span class="small">${esc([x.entity_name, x.generator].filter(Boolean).join(" / "))}</span></div>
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

/* ---------- asset detail ---------- */
async function pageAsset(my, id) {
  setNav("assets");
  let a;
  try { a = await api("/api/assets/" + enc(id)); } catch (e) { if (my !== ROUTE_SEQ) return; $app.innerHTML = `<div class="empty">Asset not found: ${esc(id)}. <a href="#/">Back</a></div>`; return; }
  if (my !== ROUTE_SEQ) return;
  const ctx = getContext();
  const ix = ctx.ids.indexOf(id);
  const prev = ix > 0 ? ctx.ids[ix - 1] : null, next = ix >= 0 && ix < ctx.ids.length - 1 ? ctx.ids[ix + 1] : null;
  const origin = ix >= 0 ? ctx.origin : "#/", label = ix >= 0 ? ctx.label : "All assets";
  const F = (k) => a.files.filter((f) => f.kind === k);
  const concept = F("concept_image"), models = F("model_image"), glb = F("model_glb")[0], sheets = F("sprite_sheet"), gifs = F("gif");
  const mine = (a.ratings.find((r) => r.voter === voter()) || {}).stars || 0;
  const kv = [["Entity", a.entity ? { href: "#/entity/" + enc(a.entity), text: a.entity_name ? `${a.entity_name} (${a.entity})` : a.entity } : ""], ["Category", a.category], ["Generator", a.generator], ["Style / LoRA", a.style], ["Variant", a.variant], ["Seed", a.seed],
    ["Status", a.status], ["Source", a.source], ["Original code", a.original_code], ["Original entity", a.meta && a.meta.original_entity ? `${a.meta.original_entity.name} (${a.meta.original_entity.code})` : ""], ["Games", (a.games || []).join(", ")], ["Created", fmtDate(a.created_at)]]
    .filter(([, v]) => v);
  const copy = (txt) => `<button class="ghost" data-copy="${esc(txt)}">Copy</button>`;
  await loadMeta(); if (my !== ROUTE_SEQ) return;
  const inCols = new Set(a.collections.map((c) => c.slug));
  $app.innerHTML = `
  <div class="navrow"><a href="${esc(origin)}" data-back>&larr; ${esc(label)}</a><span>${ix >= 0 ? `<span class="small">${ix + 1} / ${ctx.ids.length}</span> &nbsp; ` : ""}${prev ? `<a href="#/asset/${enc(prev)}" data-step>&lsaquo; ${esc(prev)}</a>` : ""} ${next ? `&nbsp; <a href="#/asset/${enc(next)}" data-step>${esc(next)} &rsaquo;</a>` : ""}</span></div>
  <div class="layout">
  <section class="box"><div class="head"><div class="headtxt"><h1 class="mono" style="margin:0">${esc(a.id)}</h1><div style="font-size:17px">${esc(a.description || (a.name && !a.name.includes(a.id) ? a.name : ""))}</div></div>
    <div class="ratebox" id="rateBox">${stars(0, true, mine)}<div class="small rateinfo" id="rateInfo">${a.rating.count ? `average ${a.rating.avg.toFixed(1)} from ${a.rating.count} vote(s)` : "no votes yet"}</div><div class="small">click a star (again to clear)</div></div></div>
    <div class="row" style="margin-top:8px"><a class="btn" href="#/asset/${enc(a.id)}/edit">Edit</a><div class="chips">${(a.tags || []).map((t) => `<span class="chip">${esc(t)}</span>`).join("")}</div></div>
    <dl class="kv" style="margin-top:10px">${kv.map(([k, v]) => `<dt>${k}</dt><dd>${v && v.href ? `<a href="${v.href}">${esc(v.text)}</a>` : esc(v)}</dd>`).join("")}</dl>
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

  <section class="box"><h3>Collections</h3>${a.collections.length ? `<div class="chips">${a.collections.map((c) => `<span class="chip"><a href="#/collection/${enc(c.slug)}">${esc(c.title || c.slug)}</a> <a href="#" class="x" data-rmcol="${esc(c.slug)}" title="remove from this collection" onclick="return false">&times;</a></span>`).join("")}</div>` : `<div class="small">Not in a collection.</div>`}
    <div class="row" style="margin-top:8px"><select id="addCol"><option value="">Add to collection...</option>${META.collections.filter((c) => !inCols.has(c.slug)).map((c) => `<option value="${esc(c.slug)}">${esc(c.title || c.slug)}</option>`).join("")}</select><a class="small" href="#/new-collection?asset=${enc(a.id)}">or new collection with this asset</a></div>
    ${a.pictures.length ? `<div class="pictures" style="margin-top:12px">${a.pictures.map((p) => `<figure><img loading="lazy" src="${p.thumb}?w=600" data-zoom="${p.url}" alt=""><figcaption><a href="#/collection/${enc(p.slug)}">${esc(p.collection_title || p.slug)}</a>: ${esc(p.caption || "")}</figcaption></figure>`).join("")}</div>` : ""}</section>

  <section class="box"><h3>Feedback</h3><textarea id="fbText" placeholder="What should be changed? (e.g. more red, thicker barrel, helmet too round)"></textarea>
    <div class="row" style="margin-top:6px"><button class="primary" id="fbSend">Add feedback</button><span class="small" id="fbMsg"></span><a class="small" href="#/feedback" style="margin-left:auto">all feedback</a></div>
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
      document.getElementById("rateInfo").textContent = r.rating.count ? `saved: average ${r.rating.avg.toFixed(1)} from ${r.rating.count} vote(s)` : "rating cleared";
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
      l.insertAdjacentHTML("afterbegin", fbHtml(r)); document.getElementById("fbMsg").textContent = "saved"; refreshBadge();
    } catch (err) { document.getElementById("fbMsg").textContent = "error: " + err.message; }
  };
  $app.onclick = async (e) => {
    const d = e.target.closest("[data-delfb]");
    if (d && confirm("Delete this feedback?")) { await api("/api/feedback/" + d.dataset.delfb, { method: "DELETE" }); d.closest(".fb").remove(); refreshBadge(); return; }
    const rm = e.target.closest("[data-rmcol]");
    if (rm && confirm("Remove this asset from the collection?")) { await api(`/api/collections/${enc(rm.dataset.rmcol)}/assets/${enc(id)}`, { method: "DELETE" }); META = null; route(true); }
  };
  document.getElementById("addCol").onchange = async (e) => {
    if (!e.target.value) return;
    try { await api(`/api/collections/${enc(e.target.value)}/assets`, { method: "POST", json: { ids: [id] } }); META = null; toast("added to collection"); route(true); } catch (err) { toast(err.message, true); }
  };
  const lv = document.getElementById("loadViewer");
  if (lv) lv.onclick = () => loadViewer(glb, a.id);
  if (sheets.length) sheetPlayer(sheets);
  restoreScroll();
}
const fbHtml = (x) => `<div class="fb${(x.status || "open") !== "open" ? " done" : ""}" data-fbrow><div class="fbhead"><small>${esc(x.author || "me")} &middot; ${fmtDate(x.ts)} <a href="#" data-delfb="${x.id}" onclick="return false" title="delete">&times;</a></small>${fbSelect(x)}</div><div>${esc(x.text).replace(/\n/g, "<br>")}</div>${x.note ? `<div class="small">Note: ${esc(x.note)}</div>` : ""}</div>`;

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

/* ---------- create / edit asset ---------- */
const deriveCode = (name, taken) => {
  const w = (name.match(/[A-Za-z0-9]+/g) || []);
  let b = (w.length > 1 ? w.map((x) => x[0]).join("") : (w[0] || "").slice(0, 4)).toUpperCase();
  if (!b) return "";
  let c = b, n = 2; while (taken.has(c.toLowerCase())) c = b + n++;
  return c;
};
async function pageAssetForm(my, id) {
  setNav("assets");
  const m = await loadMeta(true); if (my !== ROUTE_SEQ) return;
  let a = { entity: "", entity_name: "", category: "", description: "", concept_prompt: "", negative_prompt: "", generator: "", style: "", model_prompt: "", model_method: "", notes: "" };
  if (id) { try { a = await api("/api/assets/" + enc(id)); } catch (e) { $app.innerHTML = `<div class="empty">Asset not found: ${esc(id)}</div>`; return; } if (my !== ROUTE_SEQ) return; }
  const preset = new URLSearchParams((location.hash.split("?")[1] || ""));
  const byName = new Map(m.entities.map((e) => [e.name.toLowerCase(), e])), codes = new Set(m.entities.map((e) => e.code.toLowerCase()));
  $app.innerHTML = `<div class="navrow"><a href="${id ? "#/asset/" + enc(id) : "#/"}" data-back>&larr; ${id ? esc(id) : "All assets"}</a></div>
  <form class="box form" id="aform"><h1 style="margin:0 0 10px">${id ? "Edit " + esc(id) : "New asset"}</h1>
    <label>Description<textarea id="fDesc" rows="2" placeholder="What is it? (short)">${esc(a.description)}</textarea></label>
    <div class="cols">
      <label><span>Entity <span class="small">(pick an existing one or type a new name)</span></span><input type="text" id="fEnt" list="dlEnt" autocomplete="off" required value="${esc(a.entity_name || a.entity || preset.get("entity") || "")}"></label>
      <label><span>Entity code <span class="small" id="codeHint"></span></span><input type="text" id="fCode" value="${esc(a.entity || "")}" pattern="[A-Za-z0-9][A-Za-z0-9._~\\-]{0,30}"></label>
      <label><span>Category <span class="small">(pick or type a new one)</span></span><input type="text" id="fCat" list="dlCat" autocomplete="off" value="${esc(a.category || "")}"></label>
    </div>
    <datalist id="dlEnt">${m.entities.map((e) => `<option value="${esc(e.name)}">${esc(e.code)} / ${esc(e.category || "")}</option>`).join("")}</datalist>
    <datalist id="dlCat">${m.categories.map((c) => `<option value="${esc(c)}">`).join("")}</datalist>
    <datalist id="dlGen">${m.generators.map((c) => `<option value="${esc(c)}">`).join("")}</datalist>
    <label>Concept prompt<textarea id="fPrompt" rows="6">${esc(a.concept_prompt)}</textarea></label>
    ${id ? `<label>Negative prompt<textarea id="fNeg" rows="2">${esc(a.negative_prompt)}</textarea></label>
    <label>3D model prompt<textarea id="fMPrompt" rows="3">${esc(a.model_prompt)}</textarea></label>
    <label>3D model method<input type="text" id="fMMethod" value="${esc(a.model_method)}"></label>
    <label>Notes<textarea id="fNotes" rows="2">${esc(a.notes)}</textarea></label>` : ""}
    <div class="cols"><label><span>Generator <span class="small">(optional)</span></span><input type="text" id="fGen" list="dlGen" value="${esc(a.generator)}"></label>
      <label><span>Style / LoRA <span class="small">(optional)</span></span><input type="text" id="fStyle" value="${esc(a.style)}"></label></div>
    ${id ? "" : `<div class="cols"><label><span>Concept picture <span class="small">(optional)</span></span><input type="file" id="fFile" accept="image/*"></label>
      <label><span>Add to collection <span class="small">(optional)</span></span><select id="fCol"><option value="">none</option>${m.collections.map((c) => `<option value="${esc(c.slug)}">${esc(c.title || c.slug)}</option>`).join("")}</select></label></div>`}
    <div class="row"><button class="primary" type="submit">${id ? "Save" : "Create asset"}</button><a class="btn" href="${id ? "#/asset/" + enc(id) : "#/"}" data-back>Cancel</a><span class="small" id="fMsg">${id ? "" : "The id is generated: ENTITY CODE and the next free number."}</span></div>
  </form>`;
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
    const body = { description: val("fDesc"), entity_name: val("fEnt"), entity: val("fCode"), category: val("fCat") || "Other", concept_prompt: val("fPrompt"), generator: val("fGen"), style: val("fStyle") };
    if (id) Object.assign(body, { negative_prompt: val("fNeg"), model_prompt: val("fMPrompt"), model_method: val("fMMethod"), notes: val("fNotes") });
    const msg = document.getElementById("fMsg"); msg.textContent = "saving...";
    try {
      let aid = id;
      if (id) await api("/api/assets/" + enc(id), { method: "PATCH", json: body });
      else {
        const r = await api("/api/assets", { method: "POST", json: body }); aid = r.id;
        const file = document.getElementById("fFile").files[0];
        if (file) await api(`/api/assets/${enc(aid)}/files/concept_image/${enc(file.name)}`, { method: "PUT", body: file, headers: { "Content-Type": file.type || "image/png" } });
        const col = document.getElementById("fCol").value;
        if (col) await api(`/api/collections/${enc(col)}/assets`, { method: "POST", json: { ids: [aid] } });
      }
      META = null; toast(id ? "saved" : `created ${aid}`); go("#/asset/" + enc(aid), true);
    } catch (err) { msg.textContent = "error: " + err.message; msg.style.color = "var(--bad)"; }
  };
}

/* ---------- collections ---------- */
const CF = LS.get("collgroup", "none");
let COLLGROUP = CF;
async function pageCollections(my) {
  setNav("collections");
  const d = await api("/api/collections"); if (my !== ROUTE_SEQ) return;
  const groups = new Map();
  d.items.forEach((c) => { const k = COLLGROUP === "generator" ? (c.generator || "Mixed / by game") : ""; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(c); });
  // inside a group newest first (the API already sorts that way); groups ordered by their newest collection
  const names = [...groups.keys()].sort((a, b) => (groups.get(b)[0].date || 0) - (groups.get(a)[0].date || 0));
  const cardC = (c) => `<a class="card" href="#/collection/${enc(c.slug)}"><div class="img">${c.cover ? `<img loading="lazy" src="${c.cover}" alt="">` : ""}</div><div class="meta"><span class="id" style="font-family:inherit">${esc(c.title || c.slug)}</span>
    <span class="sub">${esc(fmtDay(c.date))}</span><span class="sub">${c.asset_count} assets &middot; ${c.picture_count} pictures${c.game ? " &middot; " + esc(c.game) : ""}</span></div></a>`;
  $app.innerHTML = `<div class="bar"><b>Collections</b><a class="btn primary" href="#/new-collection">+ New collection</a>
    <div class="seg" id="cgSeg"><button data-c="none" class="${COLLGROUP === "none" ? "on" : ""}">Newest first</button><button data-c="generator" class="${COLLGROUP === "generator" ? "on" : ""}">By generator</button></div>
    <span class="small">A collection is a set of assets and pictures belonging together: a generation run, a demo page, an in-game context screenshot.</span></div>` +
    (names.map((k) => `${k ? `<h2 class="group">${esc(k)} <small>${groups.get(k).length}</small></h2>` : ""}<div class="grid" style="--card:240px">${groups.get(k).map(cardC).join("")}</div>`).join("") || `<div class="empty">No collections yet.</div>`);
  document.getElementById("cgSeg").onclick = (e) => { const c = e.target.dataset.c; if (!c) return; COLLGROUP = c; LS.set("collgroup", c); pageCollections(++ROUTE_SEQ); };
  restoreScroll();
}

async function pageEntities(my) {
  setNav("entities");
  const d = await api("/api/entities"); if (my !== ROUTE_SEQ) return;
  const groups = new Map();
  d.items.forEach((e) => { const k = e.category || "(no category)"; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(e); });
  const card = (e) => `<a class="card" href="#/entity/${enc(e.code)}"><div class="img">${e.cover ? `<img loading="lazy" src="${e.cover}" alt="">` : `<span class="small">no picture</span>`}</div>
    <div class="meta"><span class="id" style="font-family:inherit">${esc(e.name)}</span><span class="sub">${esc(e.code)}</span><span class="sub">${e.count} asset${e.count === 1 ? "" : "s"}</span></div></a>`;
  $app.innerHTML = `<div class="bar"><b>Entities</b><span class="small">${d.items.length} game objects (Barracks, Tank, ...). Open one to see all its assets.</span></div>` +
    ([...groups.keys()].sort(natural).map((k) => `<h2 class="group">${esc(k)} <small>${groups.get(k).length}</small></h2><div class="grid" style="--card:200px">${groups.get(k).map(card).join("")}</div>`).join("") || `<div class="empty">No entities yet.</div>`);
  restoreScroll();
}

async function pageEntity(my, code) {
  setNav("entities");
  let e, d;
  try { [e, d] = await Promise.all([api("/api/entities"), api("/api/assets?" + new URLSearchParams({ entity: code, sort: "id", voter: voter() }))]); }
  catch (err) { if (my !== ROUTE_SEQ) return; $app.innerHTML = `<div class="empty">Error: ${esc(err.message)}. <a href="#/entities">Back</a></div>`; return; }
  if (my !== ROUTE_SEQ) return;
  const ent = e.items.find((x) => x.code === code);
  if (!ent) { $app.innerHTML = `<div class="empty">Entity not found. <a href="#/entities">Back</a></div>`; return; }
  listContext(d.items.map((a) => a.id), "#/entity/" + enc(code), ent.name);
  const card = (a) => {
    const t = a.concept_thumb || a.model_thumb, sub = [a.generator, a.style].filter(Boolean).join(" / ");
    return `<a class="card" href="#/asset/${enc(a.id)}"><div class="img">${t ? `<img loading="lazy" src="${t}" alt="${esc(a.id)}">` : `<span class="small">no picture</span>`}</div>
      <div class="meta"><span class="id">${esc(a.id)}</span><span class="sub" title="${esc(sub)}">${esc(sub)}</span><span>${ratingLine(a.rating)}${a.feedback_count ? ` <span class="avg">&#128172; ${a.feedback_count}</span>` : ""}</span>${badges(a)}</div></a>`;
  };
  // group by source so the generations of one entity stay readable; a single source shows no heading
  const groups = new Map();
  d.items.forEach((a) => { const k = a.source || ""; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(a); });
  const names = [...groups.keys()].sort(natural);
  $app.innerHTML = `<div class="navrow"><a href="#/entities" data-back>&larr; Entities</a></div>
  <section class="box"><h1 style="margin:0 0 6px">${esc(ent.name)}</h1>
    <div class="chips"><span class="chip">${esc(ent.code)}</span>${ent.category ? `<span class="chip">${esc(ent.category)}</span>` : ""}<span class="chip">${d.total} asset${d.total === 1 ? "" : "s"}</span>
    <a class="chip" href="#/new-asset?entity=${enc(ent.name)}">+ New asset</a></div></section>
  ${names.map((n) => `${names.length > 1 ? `<h2 class="group">${esc(n || "(no source)")} <small>${groups.get(n).length}</small></h2>` : ""}<div class="grid" style="--card:170px">${groups.get(n).map(card).join("")}</div>`).join("") || `<div class="empty">No assets for this entity.</div>`}`;
  restoreScroll();
}

async function pageCollection(my, slug) {
  setNav("collections");
  let c; try { c = await api("/api/collections/" + enc(slug)); } catch (e) { if (my !== ROUTE_SEQ) return; $app.innerHTML = `<div class="empty">Collection not found. <a href="#/collections">Back</a></div>`; return; }
  if (my !== ROUTE_SEQ) return;
  listContext(c.assets.map((a) => a.id), "#/collection/" + enc(slug), c.title || slug);
  const dl = c.pictures.filter((p) => p.kind === "download"), pics = c.pictures.filter((p) => p.kind !== "download");
  $app.innerHTML = `<div class="navrow"><a href="#/collections" data-back>&larr; Collections</a></div>
  <section class="box"><div class="head"><div class="headtxt"><h1 style="margin:0 0 6px">${esc(c.title || c.slug)}</h1><div class="small">${esc(fmtDay(c.date))}</div></div>
    <div class="row"><a class="btn" href="#/collection/${enc(slug)}/edit">Edit</a><button class="ghost" id="delCol">Delete</button></div></div>
    <div class="chips" style="margin-top:6px">${c.generator ? `<span class="chip">${esc(c.generator)}</span>` : ""}${c.game ? `<span class="chip">${esc(c.game)}</span>` : ""}${c.source ? `<span class="chip">${esc(c.source)}</span>` : ""}</div>
    <p>${esc(c.description || "")}</p>
    <div class="row">${c.site_url ? `<a class="chip" href="${c.site_url}" target="_blank" rel="noopener"><b>Open demo page</b></a>` : ""}${dl.map((p) => `<a class="chip" href="${p.url}" target="_blank" rel="noopener">${esc(p.caption || p.path)}</a>`).join("")}</div></section>
  ${pics.length ? `<h2 class="group">Pictures <small>${pics.length}</small></h2><div class="pictures">${pics.map((p) => `<figure><img loading="lazy" src="${p.thumb}?w=700" data-zoom="${p.url}" alt=""><figcaption>${esc(p.caption || p.path)}${p.assets.length ? `<br>${p.assets.map((x) => `<a href="#/asset/${enc(x)}">${esc(x)}</a>`).join(" ")}` : ""} <a href="#" class="x" data-delpic="${p.id}" title="delete picture" onclick="return false">&times;</a></figcaption></figure>`).join("")}</div>` : ""}
  <div class="row" style="margin-top:12px"><label class="btn">Upload pictures<input type="file" id="picUp" accept="image/*" multiple hidden></label><span class="small" id="picMsg"></span></div>
  <h2 class="group">Assets <small>${c.assets.length}</small> <button id="addToggle" style="margin-left:auto">+ Add assets</button></h2>
  <div id="addPanel" class="box" hidden><div class="row"><input type="search" id="addQ" placeholder="Search id, entity, description, prompt" size="30"><button class="primary" id="addGo">Add selected</button><span class="small" id="addMsg"></span></div><div class="grid" id="addRes" style="--card:110px;margin-top:10px"></div></div>
  <div class="grid" id="colAssets" style="--card:170px">${c.assets.map((a) => { const t = a.concept_thumb || a.model_thumb; return `<a class="card" href="#/asset/${enc(a.id)}"><div class="img">${t ? `<img loading="lazy" src="${t}" alt="">` : ""}</div><div class="meta"><span class="id">${esc(a.id)}</span><span>${ratingLine(a.rating)}</span></div></a>`; }).join("")}</div>`;
  document.getElementById("delCol").onclick = async () => { if (confirm(`Delete the collection "${c.title}" (its ${c.assets.length} assets stay)?`)) { await api("/api/collections/" + enc(slug), { method: "DELETE" }); META = null; go("#/collections", true); } };
  document.getElementById("picUp").onchange = async (e) => {
    const msg = document.getElementById("picMsg"); let n = 0;
    for (const f of e.target.files) { msg.textContent = `uploading ${++n}/${e.target.files.length}...`; await api(`/api/collections/${enc(slug)}/files/${enc(f.name)}?kind=picture&caption=${enc(f.name.replace(/\.[^.]+$/, ""))}`, { method: "PUT", body: f, headers: { "Content-Type": f.type || "image/png" } }); }
    route(true);
  };
  $app.onclick = async (e) => {
    const dp = e.target.closest("[data-delpic]");
    if (dp && confirm("Delete this picture from the collection?")) { await api("/api/pictures/" + dp.dataset.delpic, { method: "DELETE" }); route(true); }
  };
  const have = new Set(c.assets.map((a) => a.id)), sel = new Set();
  const panel = document.getElementById("addPanel");
  document.getElementById("addToggle").onclick = () => { panel.hidden = !panel.hidden; if (!panel.hidden) { search(); document.getElementById("addQ").focus(); } };
  let tm; document.getElementById("addQ").oninput = () => { clearTimeout(tm); tm = setTimeout(search, 250); };
  async function search() {
    const q = document.getElementById("addQ").value.trim();
    const d = await api("/api/assets?" + new URLSearchParams({ q, sort: q ? "id" : "newest" }));
    const items = d.items.filter((a) => !have.has(a.id)).slice(0, 80);
    document.getElementById("addRes").innerHTML = items.map((a) => { const t = a.concept_thumb || a.model_thumb; return `<label class="pick card${sel.has(a.id) ? " sel" : ""}" data-id="${esc(a.id)}" title="${esc([a.entity_name, a.description].filter(Boolean).join(" - "))}"><input type="checkbox" ${sel.has(a.id) ? "checked" : ""}><div class="img">${t ? `<img loading="lazy" src="${t}?w=160" alt="">` : ""}</div><div class="meta"><span class="id" style="font-size:12px">${esc(a.id)}</span></div></label>`; }).join("") || `<div class="small">No more matches.</div>`;
    document.getElementById("addMsg").textContent = `${sel.size} selected` + (d.items.length > 80 ? " (first 80 matches shown, refine the search)" : "");
  }
  document.getElementById("addRes").onchange = (e) => { const l = e.target.closest(".pick"); if (e.target.checked) sel.add(l.dataset.id); else sel.delete(l.dataset.id); l.classList.toggle("sel", e.target.checked); document.getElementById("addMsg").textContent = `${sel.size} selected`; };
  document.getElementById("addGo").onclick = async () => { if (!sel.size) return; await api(`/api/collections/${enc(slug)}/assets`, { method: "POST", json: { ids: [...sel] } }); META = null; route(true); };
  restoreScroll();
}

async function pageCollectionForm(my, slug) {
  setNav("collections");
  const m = await loadMeta(); if (my !== ROUTE_SEQ) return;
  const preset = new URLSearchParams((location.hash.split("?")[1] || ""));
  let c = { title: "", description: "", generator: "", game: "", source: "", date: Date.now() / 1000 };
  if (slug) { try { c = await api("/api/collections/" + enc(slug)); } catch (e) { $app.innerHTML = `<div class="empty">Collection not found.</div>`; return; } if (my !== ROUTE_SEQ) return; }
  const games = [...new Set((await api("/api/collections")).items.map((x) => x.game).filter(Boolean))];
  $app.innerHTML = `<div class="navrow"><a href="${slug ? "#/collection/" + enc(slug) : "#/collections"}" data-back>&larr; ${slug ? esc(c.title) : "Collections"}</a></div>
  <form class="box form" id="cform"><h1 style="margin:0 0 10px">${slug ? "Edit collection" : "New collection"}</h1>
    <label>Title<input type="text" id="cTitle" required value="${esc(c.title)}" placeholder="e.g. FLUX.2 klein round 3"></label>
    <div class="cols"><label>Date and time<input type="datetime-local" id="cDate" value="${toLocalInput(c.date)}"></label>
      <label><span>Generator <span class="small">(optional, groups the list)</span></span><input type="text" id="cGen" list="dlGen" value="${esc(c.generator || "")}"></label>
      <label><span>Game <span class="small">(optional)</span></span><input type="text" id="cGame" list="dlGame" value="${esc(c.game || "")}"></label></div>
    <datalist id="dlGen">${m.generators.map((x) => `<option value="${esc(x)}">`).join("")}</datalist><datalist id="dlGame">${games.map((x) => `<option value="${esc(x)}">`).join("")}</datalist>
    <label>Description<textarea id="cDesc" rows="3">${esc(c.description || "")}</textarea></label>
    <div class="row"><button class="primary" type="submit">${slug ? "Save" : "Create collection"}</button><a class="btn" href="${slug ? "#/collection/" + enc(slug) : "#/collections"}" data-back>Cancel</a><span class="small" id="cMsg">${slug ? "" : "Add assets on the next page (or from an asset page)."}</span></div></form>`;
  document.getElementById("cform").onsubmit = async (ev) => {
    ev.preventDefault();
    const v = (i) => document.getElementById(i).value.trim();
    const body = { title: v("cTitle"), description: v("cDesc"), generator: v("cGen") || null, game: v("cGame") || null, date: v("cDate") ? new Date(v("cDate")).getTime() / 1000 : null };
    try {
      let s = slug;
      if (slug) await api("/api/collections/" + enc(slug), { method: "PATCH", json: body });
      else { if (preset.get("asset")) body.assets = [preset.get("asset")]; s = (await api("/api/collections", { method: "POST", json: body })).slug; }
      META = null; toast(slug ? "saved" : "collection created"); go("#/collection/" + enc(s), true);
    } catch (err) { const m_ = document.getElementById("cMsg"); m_.textContent = "error: " + err.message; m_.style.color = "var(--bad)"; }
  };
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
      <text class="pl-s2" x="12" y="55">${esc(short([x.status && x.status !== "live" ? x.status : "", x.runs_on].filter(Boolean).join(" · "), 38))}</text></g>`;
  });
  return `<svg class="pl-svg" viewBox="${-LM} 0 ${W + RM + LM} ${H}" style="min-width:${Math.min(W + RM + LM, 560)}px" role="img" aria-label="Pipeline diagram">
    <defs><marker id="pl-arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" class="pl-arrow"/></marker></defs>${paths}${nodes}</svg>`;
}

async function pagePipeline(my) {
  setNav("pipeline");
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
      ${(x.produces || []).length ? `<dt>Ends up in the manager as</dt><dd>${chips(x.produces)}</dd>` : ""}</dl>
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
  const m = hash.replace(/^#/, "").split("?")[0].split("/").filter(Boolean).map(decodeURIComponent);
  try {
    if (!m.length) await pageAssets(my);
    else if (m[0] === "asset" && m[1] && m[2] === "edit") await pageAssetForm(my, m[1]);
    else if (m[0] === "asset" && m[1]) await pageAsset(my, m[1]);
    else if (m[0] === "new-asset") await pageAssetForm(my, null);
    else if (m[0] === "collections") await pageCollections(my);
    else if (m[0] === "collection" && m[1] && m[2] === "edit") await pageCollectionForm(my, m[1]);
    else if (m[0] === "collection" && m[1]) await pageCollection(my, m[1]);
    else if (m[0] === "new-collection") await pageCollectionForm(my, null);
    else if (m[0] === "entities") await pageEntities(my);
    else if (m[0] === "entity" && m[1]) await pageEntity(my, m[1]);
    else if (m[0] === "feedback") await pageFeedback(my);
    else if (m[0] === "pipeline") await pagePipeline(my);
    else await pageAssets(my);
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
