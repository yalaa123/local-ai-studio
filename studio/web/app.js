/* The window's page. It draws and asks; studio/window.py does everything real. */
const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)], root = document.documentElement, body = document.body;
const make = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
const svg = d => { const t = document.createElement("template"); t.innerHTML = `<svg viewBox="0 0 24 24">${d}</svg>`; return t.content.firstChild; };
const ICON = {
  image: '<rect x="4" y="5" width="16" height="14" rx="3"/><path d="M5 17l5-5 4 4 2-2 3 3"/>', edit: '<path d="M4 20l1-4L16 5l3 3L8 19z"/>',
  cube: '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9zM4 7.5l8 4.5 8-4.5M12 12v9"/>', video: '<rect x="3" y="6" width="13" height="12" rx="3"/><path d="M16 11l5-3v8l-5-3"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>', tick: '<path d="M5 12l5 5 9-10"/>', open: '<path d="M14 4h6v6M20 4l-9 9M10 5H6a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-4"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>', bin: '<path d="M5 7h14M10 7V4h4v3M7 7l1 13h8l1-13"/>',
};
/* key: what the engine calls it; keep: whose saved prompt and settings it uses */
const MODES = [
  { key: "zimage", keep: "zimage", icon: "image", name: "Image", hint: "Describe a picture" },
  { key: "flux3", keep: "flux3", icon: "edit", name: "Edit", hint: "Add a photo, then say what to change", photo: true, improve: true },
  { key: "3d", keep: "text3d", icon: "cube", name: "3D", hint: "Describe one object, or just add a photo of it", photo: true, fixed: true },
  { key: "wan", keep: "wan", icon: "video", name: "Video", hint: "One subject, one simple movement. A starting photo is optional", photo: true, video: true },
];
let S = null, studio = null, mode = MODES[0], photo = "", seconds = 5, items = [], now = "", job = null, lastJob = null, picked = new Set(), picking = false, chatId = "", replying = null, page = "create";
const currentPage = () => page;   // window.py asks where a dropped picture belongs

/* ---------- talking to the engine ---------- */
function call(name, args = {}) {
  return new Promise(done => studio.call(name, JSON.stringify(args), text => {
    const r = JSON.parse(text); if (r.error) toast(r.error); done(r);
  }));
}
const remember = (key, value) => call("remember", { key, value });
let waiting = {};
function rememberSoon(key, value) { clearTimeout(waiting[key]); waiting[key] = setTimeout(() => remember(key, value), 400); }

/* ---------- small helpers ---------- */
function toast(text) {
  if ([...$("#toasts").children].some(t => t.textContent === text)) return;
  const t = make("div", { className: "toast", textContent: text }); $("#toasts").append(t);
  setTimeout(() => { t.classList.add("bye"); setTimeout(() => t.remove(), 300); }, 3500 + text.length * 45);
}
function ask(title, text, yes) {
  const d = $("#ask"); d.querySelector("h2").textContent = title; d.querySelector("p").textContent = text; $("#yes").textContent = yes;
  hide3d();
  return new Promise(done => {
    d.returnValue = ""; d.showModal();
    $("#yes").onclick = () => d.close("yes"); $("#no").onclick = () => d.close("");
    d.onclick = e => { if (e.target === d) d.close(""); };
    d.onclose = () => { place3d(); done(d.returnValue === "yes"); };
  });
}
function roll(el, n) {
  const d = String(n);
  while (el.children.length < d.length) { const s = make("span"); for (let i = 0; i < 10; i++) s.append(make("i", { textContent: i })); el.prepend(s); }
  while (el.children.length > d.length) el.firstChild.remove();
  [...el.children].forEach((s, i) => s.style.transform = `translateY(${-1.4 * d[i]}em)`);
}
const flip = (b, on) => b.setAttribute("aria-checked", on), isOn = b => b.getAttribute("aria-checked") === "true";
function toggle(el, changed) { el.onclick = e => { e.preventDefault(); flip(el, !isOn(el)); changed(isOn(el)); }; }

/* one smooth change of the whole window, spreading from the click */
function sweep(e, change) {
  root.style.setProperty("--x", (e?.clientX || innerWidth / 2) + "px"); root.style.setProperty("--y", (e?.clientY || 0) + "px");
  if (!e || !document.startViewTransition || matchMedia("(prefers-reduced-motion: reduce)").matches) return change();
  const t = document.startViewTransition(change); t.ready.catch(() => {}); t.finished.catch(() => {});
}

/* menus above a button */
function popup(button, pop) {
  button.onclick = e => { e.stopPropagation(); const open = !pop.classList.contains("on"); closePops(); pop.classList.toggle("on", open); };
  pop.addEventListener("click", e => e.stopPropagation());
}
const closePops = () => $$(".pop.on").forEach(p => p.classList.remove("on"));
document.addEventListener("click", closePops);
function choices(pop, list, current, choose) {
  pop.replaceChildren(...list.map(([value, label]) => { const b = make("button", { textContent: label, onclick: () => { choose(value); closePops(); } }); b.setAttribute("aria-pressed", value === current); return b; }));
}
popup($("#size"), $("#sizes")); popup($("#length"), $("#lengths")); popup($("#more"), $("#moreBox .pop")); popup($("#model"), $("#models"));

/* the cursor glides to where you type */
$$(".write").forEach(w => {
  const [ta, ghost, caret] = w.children;
  const place = () => {
    ta.style.height = "58px"; ta.style.height = Math.min(ta.scrollHeight, 150) + "px";
    const m = make("span", { textContent: "\u200b" }); ghost.replaceChildren(ta.value.slice(0, ta.selectionEnd), m);
    caret.style.transform = `translate(${m.offsetLeft}px, ${m.offsetTop - ta.scrollTop + 1}px)`;
  };
  ["input", "keydown", "keyup", "click", "focus", "scroll"].forEach(v => ta.addEventListener(v, () => requestAnimationFrame(place)));
  ta.place = place;
});

/* ---------- pages ---------- */
const order = ["create", "chat", "settings"];
function go(to) {
  if (to === page) return;
  const dir = order.indexOf(to) > order.indexOf(page) ? 1 : -1;
  $$(".page").forEach(p => p.style.setProperty("--from", (p.id === to ? dir : -dir) * 46 + "px")); void body.offsetWidth;
  $$(".page").forEach(p => p.classList.toggle("on", p.id === to));
  $$("nav button").forEach(b => b.dataset.page === to ? b.setAttribute("aria-current", "page") : b.removeAttribute("aria-current"));
  page = to; to === "create" ? setTimeout(place3d, 450) : hide3d();
  if (to === "chat") { call("chat_models"); setTimeout(() => $("#say").focus(), 200); }
}
$$("nav button").forEach(b => b.onclick = () => go(b.dataset.page));

/* ---------- modes and settings of a job ---------- */
$("#modes").append(...MODES.map(m => { const b = make("button", { onclick: () => setMode(m) }, svg(ICON[m.icon]), make("span", { textContent: m.name })); b.ariaLabel = m.name; return b; }));
function setMode(m) {
  mode = m; const saved = S.modes[m.keep];
  $$("#modes button").forEach((b, i) => b.setAttribute("aria-pressed", MODES[i] === m));
  $("#prompt").value = saved.prompt; $("#prompt").placeholder = m.hint; $("#prompt").place();
  const sizes = [...(m.video ? [["match", "Match the photo"]] : []), ...(m.fixed ? [] : saved.sizes.map(s => [s, s]))];
  if (!sizes.some(s => s[0] === saved.size)) saved.size = sizes[0]?.[0] || "";
  const size = v => { saved.size = v; remember(m.keep + "/size", v); drawSize(); };
  const drawSize = () => { $("#size").textContent = (sizes.find(s => s[0] === saved.size) || ["", ""])[1].replace(/\s{2,}.*/, ""); choices($("#sizes"), sizes, saved.size, size); };
  $("#sizeBox").hidden = !sizes.length; if (sizes.length) drawSize();
  $("#lengthBox").hidden = $("#cfgRow").hidden = $("#negRow").hidden = !m.video;
  $("#improveRow").hidden = !m.improve; $("#stepsRow").hidden = !!m.fixed; $("#nSteps").value = saved.savedSteps;
  drawPhoto(); remember("mode", m.key === "3d" ? "text3d" : m.key);
}
const drawLength = () => { $("#length").textContent = seconds + " s"; choices($("#lengths"), [1, 2, 3, 4, 5].map(n => [n, n + (n > 1 ? " seconds" : " second")]), seconds, n => { seconds = n; drawLength(); }); };
drawLength();
$("#prompt").addEventListener("input", () => { S.modes[mode.keep].prompt = $("#prompt").value; rememberSoon(mode.keep + "/prompt", $("#prompt").value); });
$("#nSteps").onchange = e => { const n = Math.max(1, Math.min(100, Math.round(+e.target.value) || S.modes[mode.keep].steps)); e.target.value = S.modes[mode.keep].savedSteps = n; remember(mode.keep + "/steps", n); };
$("#cfg").onchange = e => { e.target.value = Math.max(1, Math.min(12, +e.target.value || 5)); remember("cfg", +e.target.value); };
$("#negative").onchange = e => remember("negative", e.target.value);
toggle($("#improve"), on => remember("improve", on));

function drawPhoto() {
  $("#photo").hidden = !mode.photo || !!photo; $("#pic").hidden = !mode.photo || !photo;
  if (photo) $("#pic").replaceChildren(make("img", { src: photo, alt: "Your photo" }), Object.assign(make("button", { onclick: () => call("clear_photo") }, svg(ICON.x)), { ariaLabel: "Remove photo" }));
}
$("#photo").onclick = () => call("choose_photo");

/* ---------- making things ---------- */
async function generate(force = false) {
  if (job) return;
  if (mode.key === "flux3" && !photo) { toast("Add the photo you want to change first."); return; }
  const saved = S.modes[mode.keep];
  $("#go").disabled = true;
  const r = await call("generate", { mode: mode.key, prompt: $("#prompt").value, size: saved.size || "", seconds, steps: +$("#nSteps").value || null, cfg: +$("#cfg").value || 5,
    negative: $("#negative").value, improve: isOn($("#improve")), seed: $("#seed").value.trim(), force });
  if (r.confirm) { $("#go").disabled = false; if (await ask(r.confirm, r.text, "Start anyway")) generate(true); }
  else if (r.error) $("#go").disabled = !!job;
}
$("#go").onclick = () => generate();
$("#prompt").addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); generate(); } });
$("#stop").onclick = () => call("cancel");

const island = $("#island");
let islandTimer = 0;
function drawClock() {
  if (!job) return;
  const t = Math.floor((Date.now() - job.start) / 1000), m = Math.floor(t / 60);
  $("#minPart").style.display = m ? "flex" : "none"; roll($("#min"), m); roll($("#secs"), t % 60);
}
function onJob(e) {
  if (e.state === "running") {
    if (!job) {
      job = { start: Date.now() - e.elapsed * 1000 }; job.timer = setInterval(drawClock, 1000); clearTimeout(islandTimer);
      body.classList.add("working"); body.classList.toggle("heavy", e.heavy); $("#stage").classList.add("wait"); $("#go").disabled = true; island.dataset.s = "busy"; hide3d(); live();
      $("#stage video")?.pause();
    }
    $("#stageName").textContent = (e.from_phone ? "Phone: " : "") + e.stage;
    $("#stepsPart").style.display = e.max ? "flex" : "none";
    if (e.max) { roll($("#step"), e.value); $("#of").textContent = e.max; }
    $(".ring").style.setProperty("--p", e.max ? e.value / e.max * 100 : 8);
    drawClock(); return;
  }
  if (!job) return;
  clearInterval(job.timer); job = null; body.classList.remove("working", "heavy"); $("#stage").classList.remove("wait"); $("#go").disabled = false; island.dataset.s = "ready"; live();
  $("#stage video")?.play();
  if (e.state === "failed") toast(e.error); if (e.state !== "done") place3d();
}
function onMade(e) {
  items = [...e.items, ...items].slice(0, 60); drawRecent(e.items.map(i => i.name)); show(e.items[0].name);
  const thumb = e.items.find(i => i.thumb)?.thumb, m = Math.floor(e.took / 60);
  $("#doneImg").hidden = !thumb; if (thumb) $("#doneImg").src = thumb;
  $("#doneTime").textContent = "in " + (m ? `${m} min ` : "") + `${e.took % 60} s`; island.dataset.s = "done";
  clearTimeout(islandTimer); islandTimer = setTimeout(() => { if (!job) island.dataset.s = "ready"; }, 4500);
}
$("#island .done").onclick = () => go("create");

/* ---------- the stage ---------- */
let lamp = 0;
function light(url) {
  const l = $$("#light i"); l[lamp].classList.remove("on"); if (!url) return;
  lamp ^= 1; l[lamp].style.backgroundImage = `url("${url}")`; l[lamp].classList.add("on");
}
function clearStage() { $$("#stage > :is(img,video,.spin)").forEach(o => { if (o.pause) o.pause(); o.className = "out"; setTimeout(() => o.remove(), 380); }); }
function show(name) {
  const it = items.find(i => i.name === name); now = it ? name : ""; hide3d(); clearStage();
  body.classList.toggle("nothing", !it); body.classList.toggle("is3d", it?.kind === "model");
  $$(".it").forEach(b => b.classList.toggle("now", b.dataset.n === now));
  if (!it) { light(""); return; }
  $("#use").hidden = it.kind !== "image"; light(it.thumb);
  if (it.kind === "model") { place3d(); return; }
  if (!it.url) { $("#stage").append(make("div", { className: "spin" })); call("preview", { name }); return; }
  const el = it.kind === "video" ? make("video", { loop: true, muted: true, autoplay: true, controls: true, src: it.url }) : make("img", { alt: "", src: it.url });
  el[it.kind === "video" ? "onloadeddata" : "onload"] = () => { if (now !== name) return; el.className = "in"; $("#stage").append(el); if (it.kind === "video") el.play(); };
  el.onerror = () => { if (now === name) toast("This could not be shown here. Try Open."); };
}
/* The 3D viewer is a real 3D view that the app floats over this spot. */
function place3d() {
  const it = items.find(i => i.name === now);
  if (it?.kind !== "model" || page !== "create" || job || $("#ask").open) return;
  const r = $("#stage").getBoundingClientRect(); call("view3d", { name: now, x: r.x, y: r.y, w: r.width, h: r.height - 62 });
}
const hide3d = () => { if (studio) call("view3d"); };
let sizing; addEventListener("resize", () => { clearTimeout(sizing); sizing = setTimeout(place3d, 60); });

$("#acts").append(...[["use", "edit", "Use as photo"], ["openFile", "open", "Open"], ["folder", "folder", "Folder"], ["del", "bin", "Delete"]].map(([id, i, t]) => make("button", { id }, svg(ICON[i]), t)));
$("#use").onclick = () => call("use_photo", { name: now });
$("#openFile").onclick = () => call("open_file", { name: now });
$("#folder").onclick = () => call("open_folder");
$("#del").onclick = () => remove([now]);

/* ---------- recent ---------- */
function drawRecent(fresh = []) {
  $("#recent").replaceChildren(...items.map(it => {
    const b = make("div", { className: "it" + (it.name === now ? " now" : "") + (fresh.includes(it.name) ? " fresh" : "") + (picked.has(it.name) ? " sel" : ""), tabIndex: 0, title: it.name });
    b.dataset.n = it.name;
    if (it.thumb) b.append(make("img", { src: it.thumb, alt: "" })); else b.append(svg(ICON[it.kind === "model" ? "cube" : it.kind]));
    if (it.kind !== "image") b.append(make("em", { textContent: it.kind === "model" ? "3D" : "Video" }));
    const x = make("button", { className: "x", title: "Delete", tabIndex: -1 }, svg(ICON.x)); b.append(x, make("span", { className: "tick" }, svg(ICON.tick)));
    return b;
  }));
  $("#strip").style.visibility = items.length ? "" : "hidden"; $("#recent").classList.toggle("long", items.length > 8); drawPicking();
}
$("#recent").onclick = e => {
  const b = e.target.closest(".it"); if (!b) return; const n = b.dataset.n;
  if (e.target.closest(".x")) return remove([n]);
  if (picking || e.ctrlKey) { picking = true; picked.has(n) ? picked.delete(n) : picked.add(n); b.classList.toggle("sel"); return drawPicking(); }
  if (e.shiftKey && now) { picking = true; const a = items.findIndex(i => i.name === now), z = items.findIndex(i => i.name === n); items.slice(Math.min(a, z), Math.max(a, z) + 1).forEach(i => picked.add(i.name)); return drawRecent(); }
  if (!job && n !== now) show(n);
};
$("#recent").onkeydown = e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); e.target.click(); } };
$("#recent").onwheel = e => { $("#recent").scrollLeft += e.deltaY || e.deltaX; };
function drawPicking() {
  body.classList.toggle("picking", picking); $("#pick").textContent = picking ? "Done" : "Select"; $("#all").hidden = !picking;
  $("#delSel").hidden = !picked.size; $("#delSel").textContent = `Delete ${picked.size}`;
}
$("#pick").onclick = () => { picking = !picking; if (!picking) picked.clear(); drawRecent(); };
$("#all").onclick = () => { const every = picked.size === items.length; picked = new Set(every ? [] : items.map(i => i.name)); drawRecent(); };
$("#delSel").onclick = () => remove([...picked]);
async function remove(names) {
  if (!names.length || !names[0]) return;
  const d = await call("describe_delete", { names }); if (d.error || !await ask(d.title, d.text, "Delete")) return;
  // Let go of a playing video first: Windows will not delete an open file.
  if (names.includes(now)) $$("#stage video").forEach(v => { v.removeAttribute("src"); v.load(); });
  const { gone = [] } = await call("delete", { names }); if (!gone.length) return;
  $$(".it").forEach(b => gone.includes(b.dataset.n) && b.classList.add("bye")); gone.forEach(n => picked.delete(n));
  const at = items.findIndex(i => i.name === now), lost = gone.includes(now); items = items.filter(i => !gone.includes(i.name));
  if (lost) show(items[Math.min(Math.max(at, 0), items.length - 1)]?.name);
  if (!picked.size) picking = false; setTimeout(drawRecent, 420);
}
addEventListener("keydown", e => {
  if (e.key === "Escape") closePops();
  if (e.key === "Delete" && page === "create" && !e.target.matches("textarea,input") && !$("#ask").open) remove(picked.size ? [...picked] : [now]);
});

/* ---------- chat ---------- */
const picture = url => make("img", { src: url, alt: "" });
function bubble(m, old) {
  const b = make("div", { className: `msg ${m.role === "user" ? "me" : "ai panel"}${old ? " old" : ""}` });
  if (m.images?.length) b.append(make("div", { className: "imgs" }, ...m.images.map(picture)));
  if (m.role === "user") b.append(m.content); else { const t = document.createElement("template"); t.innerHTML = markdown(m.content); b.append(t.content); }
  return b;
}
const toEnd = smooth => $("#log").scrollTo({ top: 1e9, behavior: smooth ? "smooth" : "instant" });
function onChat(e) {
  const same = e.id === chatId && !replying; const shown = $$("#log .msg").length; chatId = e.id;
  const wasReplying = replying; replying = null;
  $("#log").replaceChildren(...e.messages.map((m, i) => bubble(m, wasReplying || !same || i < shown)));
  if (e.busy) { const b = make("div", { className: "msg ai panel" }, make("span", { className: "dots" }, make("i"), make("i"), make("i"))); $("#log").append(b); replying = { b, text: "", grew: [] }; }
  $("#chatList").replaceChildren(...e.chats.map(c => {
    const open = make("button", { textContent: c.title, title: c.title, onclick: () => call("chat_open", { id: c.id }).then(r => !r.error && onChat(r)) }); if (c.id === e.id) open.className = "now";
    const x = make("button", { className: "x", title: "Delete chat", onclick: async () => { if (await ask("Delete this chat?", `\u201c${c.title}\u201d will be gone for good.`, "Delete")) { const r = await call("chat_delete", { id: c.id }); if (!r.error) onChat(r); } } }, svg(ICON.x));
    return make("div", { className: "row" }, open, x);
  }));
  body.classList.toggle("thinking", e.busy); $("#sendMsg").hidden = e.busy; $("#stopMsg").hidden = !e.busy; toEnd(e.busy);
}
/* New words fade in; words already on screen stay put while the text is re-formatted. */
let drawing = 0;
function onPiece(text) {
  if (!replying) return; replying.text += text;
  drawing ||= setTimeout(() => {
    drawing = 0; if (!replying) return;
    const log = $("#log"), near = log.scrollHeight - log.scrollTop - log.clientHeight < 90, t = performance.now(), { b, grew } = replying;
    b.innerHTML = markdown(replying.text);
    const walk = document.createTreeWalker(b, NodeFilter.SHOW_TEXT), nodes = []; while (walk.nextNode()) nodes.push(walk.currentNode);
    grew.push([t, b.textContent.length]); while (grew.length > 1 && t - grew[1][0] > 500) grew.shift();
    let at = 0;
    for (const n of nodes) {
      const start = at; at += n.length; if (at <= grew[0][1] && grew.length > 1) continue;
      const bits = document.createDocumentFragment(); let p = start;
      for (const word of n.data.match(/\s+|\S+/g) || []) { const born = (grew.find(g => g[1] > p) || grew.at(-1))[0], w = make("w", { textContent: word }); w.style.animationDelay = `${born - t}ms`; bits.append(w); p += word.length; }
      n.replaceWith(bits);
    }
    if (near) log.scrollTop = 1e9;
  }, 70);
}
async function sendMessage() {
  const ta = $("#say"), text = ta.value.trim(); if (!text || replying) return;
  if (!S.model) { toast("There is no chat model yet. Is Ollama running?"); call("chat_models"); return; }
  const r = await call("chat_send", { text, model: S.model, think: $("#think").getAttribute("aria-pressed") === "true" });
  if (!r.error) { ta.value = ""; ta.place(); }
}
$("#sendMsg").onclick = sendMessage; $("#stopMsg").onclick = () => call("chat_stop");
$("#say").addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendMessage(); } });
$("#newChat").onclick = () => call("chat_open", { id: "" }).then(r => { if (!r.error) { onChat(r); $("#say").focus(); } });
$("#attach").onclick = () => call("chat_attach");
$("#think").onclick = () => { const on = $("#think").getAttribute("aria-pressed") !== "true"; $("#think").setAttribute("aria-pressed", on); remember("chat/think", on); };
$("#log").onclick = e => { const c = e.target.closest("[data-copy]"); if (c) { call("copy", { text: c.previousSibling.textContent }); c.textContent = "Copied"; setTimeout(() => c.textContent = "Copy", 1500); } };
function onModels(e) {
  S.model = e.model; $("#model").textContent = e.model || "No model"; $("#model").title = e.notice || "Runs on this PC, free and private.";
  if (e.notice && page === "chat") toast(e.notice);   // Ollama missing, or no model yet
  choices($("#models"), e.models.map(m => [m, m]), e.model, m => { remember("chat/model", m); onModels({ ...e, model: m }); });
}

/* ---------- settings ---------- */
function setLook(l) { root.dataset.look = l; $$("#looks button").forEach(b => b.setAttribute("aria-pressed", b.dataset.l === l)); }
$$("#looks button").forEach(b => b.onclick = e => { call("look", { name: b.dataset.l }); sweep(e, () => setLook(b.dataset.l)); });
function setTheme(name) {
  const t = S.themes.find(t => t.name === name) || S.themes[0]; S.theme = t.name;
  Object.entries(t.colors).forEach(([k, v]) => root.style.setProperty("--" + k, v)); root.dataset.light = t.light ? "yes" : "no";
  $$("#themes button").forEach(b => b.setAttribute("aria-pressed", b.dataset.t === t.name));
}
function live(url) {
  const v = $("#live"); if (url !== undefined) { S.live = url; body.classList.toggle("haslive", !!url); v.classList.toggle("on", !!url); if (url) v.src = url; else v.removeAttribute("src"); }
  S.live && !job && !body.classList.contains("asleep") ? v.play().catch(() => {}) : v.pause();
}
function drawThemes() {
  $("#themes").replaceChildren(...S.themes.map(t => {
    const i = make("i", {}, make("b"), make("b")); i.style.background = t.colors.bg; i.children[0].style.background = t.colors.field; i.children[1].style.background = t.colors.accent;
    if (t.live) i.append(make("em", { textContent: "LIVE" }));
    const b = make("button", { onclick: async e => { const r = await call("theme", { name: t.name }); if (!r.error) sweep(e, () => { setTheme(t.name); live(r.live); }); } }, i, make("span", { textContent: t.name.replace(/ \((live|light)\)/, "").replace("Current purple", "Purple") }));
    b.dataset.t = t.name; return b;
  }));
}
function drawPhone(p) { flip($("#phone"), p.on); $("#phoneOn").hidden = !p.on; $("#address").textContent = p.address; $("#pin").value = p.pin; }
toggle($("#phone"), async on => { const r = await call("phone", { on }); r.error ? flip($("#phone"), !on) : drawPhone(r); if (r.on) toast("If Windows asks, allow AI Studio on your network."); });
$("#savePin").onclick = async () => { const r = await call("phone_pin", { pin: $("#pin").value }); if (!r.error) { drawPhone(r); toast("PIN saved."); } };
$("#forget").onclick = async () => { await call("phone_forget"); toast("Every phone has to enter the PIN again."); };
toggle($("#autostart"), on => call("autostart", { on }));
$("#url").onchange = async e => { const r = await call("set_url", { url: e.target.value }); if (r.url) e.target.value = r.url; };
function onComfy(e) { root.dataset.comfy = e.state; $("#comfyText").textContent = e.text; }

/* ---------- events from the engine ---------- */
const EVENTS = {
  job: onJob, made: onMade, comfy: onComfy, chat: onChat, models: onModels, toast: e => toast(e.text), piece: e => onPiece(e.text),
  results: e => { items = e.items; drawRecent(); show(e.show); },
  photo: e => { photo = e.url; if (photo && !mode.photo) setMode(MODES[1]); else drawPhoto(); if (photo) { go("create"); $("#prompt").focus(); } },
  preview: e => { items = items.map(i => i.name === e.item.name ? e.item : i); drawRecent(); if (now === e.item.name && !job) show(now); },
  attached: e => { $("#attached").hidden = !e.images.length; $("#attached").replaceChildren(...e.images.map(picture), make("button", { onclick: () => call("chat_clear"), title: "Remove" }, svg(ICON.x))); },
  unsent: e => { $("#say").value = e.text; $("#say").place(); },
  live: e => { if (e.theme === S.theme) live(e.url); },
  asleep: e => { body.classList.toggle("asleep", e.on); live(); },
};
new QWebChannel(qt.webChannelTransport, async channel => {
  studio = channel.objects.studio;
  const early = []; let ready = false;
  studio.event.connect(text => { const e = JSON.parse(text); ready ? EVENTS[e.type]?.(e) : early.push(e); });
  S = await call("ready");
  drawThemes(); setTheme(S.theme); setLook(S.look); live(S.live); onComfy(S.comfy); drawPhone(S.phone);
  flip($("#autostart"), S.autostart); flip($("#improve"), S.improve); $("#url").value = S.url; $("#cfg").value = S.cfg; $("#negative").value = S.negative; $("#think").setAttribute("aria-pressed", S.think);
  setMode(MODES.find(m => m.key === S.mode || m.keep === S.mode || (m.key === "3d" && S.mode === "trellis")) || MODES[0]);
  onChat(S.chat); $("#strip").style.visibility = "hidden";
  ready = true; early.forEach(e => EVENTS[e.type]?.(e)); $("#prompt").focus();
});
