/* ReelCopy — interface */
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
let P = null;          // projet ouvert
let tab = "ref";
let selShot = -1;

// ------------------------------------------------------------------ utilitaires
async function api(method, url, body) {
  const opt = { method, headers: {} };
  if (body instanceof FormData) opt.body = body;
  else if (body !== undefined) { opt.body = JSON.stringify(body); opt.headers["Content-Type"] = "application/json"; }
  const r = await fetch(url, opt);
  let data = null;
  try { data = await r.json(); } catch (e) { /* vide */ }
  if (!r.ok) throw new Error((data && data.error) || `Erreur ${r.status}`);
  return data;
}
function upload(url, form, onProgress) {
  return new Promise((res, rej) => {
    const x = new XMLHttpRequest();
    x.open("POST", url);
    x.upload.onprogress = e => e.lengthComputable && onProgress && onProgress(e.loaded / e.total);
    x.onload = () => {
      let d = null; try { d = JSON.parse(x.responseText); } catch (e) { }
      x.status < 300 ? res(d) : rej(new Error((d && d.error) || "Envoi impossible"));
    };
    x.onerror = () => rej(new Error("Envoi impossible (serveur arrêté ?)"));
    x.send(form);
  });
}
let toastTimer;
function toast(msg, err = false) {
  const t = $("#toast");
  t.textContent = msg; t.className = "toast" + (err ? " err" : "");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.add("hidden"), err ? 7000 : 3200);
}
function setProg(el, p, msg) {
  el.classList.remove("hidden");
  $(".bar", el).style.width = Math.round(p * 100) + "%";
  $("span", el).textContent = msg || Math.round(p * 100) + " %";
}
async function pollJob(jid, onProg) {
  for (;;) {
    const j = await api("GET", `/api/jobs/${jid}`);
    onProg && onProg(j.progress, j.message);
    if (j.status === "done") return j;
    if (j.status === "error") throw new Error(j.error || "Erreur");
    await new Promise(r => setTimeout(r, 600));
  }
}
const busy = {
  show(title) { $("#busyTitle").textContent = title; $("#busyModal").classList.remove("hidden"); setProg($("#busyProg"), 0, ""); },
  prog(p, m) { setProg($("#busyProg"), p, m ? `${m} ${Math.round(p * 100)} %` : null); },
  hide() { $("#busyModal").classList.add("hidden"); },
};
const f2 = x => (Math.round(x * 100) / 100).toFixed(2);
const file = rel => `/files/${P.id}/${rel}`;
const clipSrc = c => file(c.web || c.file);   // copie lisible par le navigateur (vidéos iPhone HEVC)
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
function dropZone(el, onFiles) {
  el.addEventListener("dragover", e => { e.preventDefault(); el.classList.add("over"); });
  el.addEventListener("dragleave", () => el.classList.remove("over"));
  el.addEventListener("drop", e => {
    e.preventDefault(); el.classList.remove("over");
    if (e.dataTransfer.files.length) onFiles([...e.dataTransfer.files]);
  });
}

// ------------------------------------------------------------------ accueil
async function goHome() {
  P = null; location.hash = "";
  $("#undoBtn").classList.add("hidden");
  $("#editor").classList.add("hidden"); $("#home").classList.remove("hidden");
  $("#projTitle").classList.add("hidden"); $("#topActions").innerHTML = "";
  $("#player").pause();
  const list = await api("GET", "/api/projects");
  const g = $("#projectList");
  if (!list.length) { g.innerHTML = `<p class="muted">Aucun modèle pour l'instant. Dépose une vidéo au-dessus pour commencer.</p>`; return; }
  g.innerHTML = list.map(p => `
    <div class="pcard" data-id="${p.id}">
      <div class="cover" style="background-image:url('${p.thumb ? `/files/${p.id}/${p.thumb}` : ""}')"></div>
      <div class="body">
        <div class="name">${esc(p.name)}</div>
        <div class="muted small">${p.status === "pret" ? `${p.shots} plans · ${f2(p.duration || 0)} s · ${p.filled} remplis` : (p.status === "analyse" ? "Analyse…" : "Erreur d'analyse")}</div>
        <div class="acts"><button class="btn small" data-act="open">Ouvrir</button>
          <button class="btn small ghost" data-act="dup" title="Garder ce modèle et faire une nouvelle vidéo">Réutiliser</button>
          <button class="btn small ghost danger" data-act="del">Supprimer</button></div>
      </div></div>`).join("");
  $$(".pcard", g).forEach(c => c.addEventListener("click", async e => {
    const id = c.dataset.id, act = e.target.dataset.act;
    if (act === "del") {
      if (!confirm("Supprimer ce modèle et ses fichiers ?")) return;
      await api("DELETE", `/api/projects/${id}`); return goHome();
    }
    if (act === "dup") { const np = await api("POST", `/api/projects/${id}/duplicate`); toast("Copie créée, sans tes clips : prête pour une nouvelle vidéo"); return openProject(np.id); }
    openProject(id);
  }));
}

async function createProject(f) {
  if (!f) return;
  const fd = new FormData(); fd.append("video", f);
  busy.show("Envoi de la vidéo…");
  try {
    const r = await upload("/api/projects", fd, p => busy.prog(p * 0.99, "Envoi"));
    $("#busyTitle").textContent = "Analyse de la vidéo…";
    await pollJob(r.job, (p, m) => busy.prog(p, m));
    busy.hide(); openProject(r.id);
  } catch (e) { busy.hide(); toast(e.message, true); goHome(); }
}

// ------------------------------------------------------------------ éditeur
async function openProject(id) {
  P = await api("GET", `/api/projects/${id}`);
  location.hash = "p=" + id;
  $("#home").classList.add("hidden"); $("#editor").classList.remove("hidden");
  $("#projTitle").classList.remove("hidden");
  $("#projName").value = P.name;
  $("#topActions").innerHTML = `<button class="btn ghost small" onclick="goHome()">← Mes modèles</button>`;
  if (P.status === "analyse") {
    busy.show("Analyse en cours…");
    for (;;) { await new Promise(r => setTimeout(r, 800)); P = await api("GET", `/api/projects/${id}`); if (P.status !== "analyse") break; }
    busy.hide();
  }
  $("#sens").value = P.sensitivity || 1; $("#sensVal").textContent = (+$("#sens").value).toFixed(1);
  setTab(P.render ? "render" : "ref", false);
  renderAll();
}

function setProject(np) { P = np; renderAll(); }

function renderAll() {
  renderTimeline(); renderClips(); renderShots(); renderOptions(); updateStale();
  const u = $("#undoBtn");
  u.classList.remove("hidden"); u.disabled = !P.undo_count;
  u.title = P.undo_count ? `Annuler la dernière modification (encore ${P.undo_count} possible${P.undo_count > 1 ? "s" : ""}) — Ctrl+Z` : "Rien à annuler";
}

// ↩ retour en arrière : remet le projet comme avant la dernière modification
let undoBusy = false;
async function undoLast() {
  if (!P || undoBusy || !P.undo_count) return;
  undoBusy = true;
  try {
    const y = window.scrollY;
    setProject(await api("POST", `/api/projects/${P.id}/undo`));
    window.scrollTo(0, y);
    toast("↩ Dernière modification annulée");
  } catch (e) { toast(e.message, true); }
  undoBusy = false;
}

function activeVideo() { return tab === "compare" ? $("#cmpMine") : $("#player"); }
function setTab(t, play = false) {
  tab = t;
  $$("#playerTabs button").forEach(b => b.classList.toggle("active", b.dataset.tab === t));
  const cmp = t === "compare";
  $("#compareWrap").classList.toggle("hidden", !cmp || !P.render);
  $("#playerWrap").classList.toggle("hidden", cmp && !!P.render);
  if (cmp) {
    $("#player").pause();
    if (!P.render) { $("#playerEmpty").classList.remove("hidden"); $("#playerEmpty").innerHTML = "Crée d'abord ta vidéo (« Créer ma vidéo ») pour pouvoir la comparer à l'original."; return; }
    const a = $("#cmpRef"), b = $("#cmpMine"), srcB = file(P.render.file) + "?v=" + P.render.at;
    if (!a.src.endsWith(P.reference)) a.src = file(P.reference);
    if (!b.src.endsWith(srcB)) b.src = srcB;
    if (play) { a.currentTime = 0; b.currentTime = 0; b.play(); }
    return;
  }
  $("#cmpMine").pause(); $("#cmpRef").pause();
  updateStale();
  const v = $("#player"), empty = $("#playerEmpty");
  let src = null;
  if (t === "ref") src = file(P.reference);
  if (t === "render" && P.render) src = file(P.render.file) + "?v=" + P.render.at;
  if (t === "guide" && P.guide) src = file(P.guide.file) + "?v=" + P.guide.at;
  empty.classList.toggle("hidden", !!src);
  if (!src) {
    empty.innerHTML = t === "render" ? "Pas encore de rendu.<br>Place tes vidéos puis clique sur « Créer ma vidéo »."
      : "Clique sur « Générer la vidéo modèle » : l'original avec le numéro, la durée et les effets de chaque plan.";
    v.removeAttribute("src"); v.load(); return;
  }
  const keep = v.currentTime || 0;
  if (!v.src.endsWith(src)) { v.src = src; v.addEventListener("loadedmetadata", () => { v.currentTime = Math.min(keep, v.duration - 0.05); }, { once: true }); }
  if (play) v.play();
}

function shotState(sh) {
  if (sh.kind !== "clip" && !(sh.slot || {}).clip_id) return sh.kind;
  const r = sh.resolved || {};
  if (r.clip_id && r.auto) return "auto";
  return r.clip_id ? "filled" : "empty";
}

function renderTimeline() {
  const tl = $("#timeline"), D = P.meta.duration;
  tl.innerHTML = `<div class="playhead" id="playhead"></div>` + P.shots.map((s, i) =>
    `<div class="seg ${shotState(s)} ${i === selShot ? "sel" : ""}" data-i="${i}" style="width:${(s.duration / D) * 100}%" title="Plan ${i + 1} · ${f2(s.duration)} s">${s.duration / D > 0.035 ? i + 1 : ""}</div>`).join("");
  updatePlayhead();
}
function updatePlayhead() {
  const v = activeVideo(), ph = $("#playhead");
  if (!ph || !P) return;
  ph.style.left = (Math.min(v.currentTime || 0, P.meta.duration) / P.meta.duration * 100) + "%";
}

function clipUsage() {
  const u = {};
  P.shots.forEach(s => { const c = (s.slot || {}).clip_id; if (c) u[c] = (u[c] || 0) + 1; });
  return u;
}
function renderClips() {
  const clips = Object.values(P.clips);
  $("#clipCount").textContent = clips.length ? `(${clips.length})` : "";
  const u = clipUsage();
  $("#clipList").innerHTML = clips.map(c => `
    <div class="clip" draggable="true" data-cid="${c.id}" title="${esc(c.name)}">
      ${c.zone ? `<span class="zone-badge">ZONE</span>` : ""}
      ${u[c.id] ? `<span class="used">×${u[c.id]}</span>` : ""}
      <img src="${c.thumb ? file(c.thumb) : ""}" alt="">
      <div class="cname">${esc(c.name)}</div>
      <div class="cmeta"><span>${f2(c.duration)} s</span><span>${c.width}×${c.height}</span></div>
      <div class="cacts"><button data-act="zone" title="Définir une zone où incruster une autre vidéo (masque, écran…)">◎ Zone</button>
        <button data-act="del" title="Retirer cette vidéo">✕</button></div>
    </div>`).join("");
  $$(".clip").forEach(el => {
    el.addEventListener("dragstart", e => e.dataTransfer.setData("text/clip", el.dataset.cid));
    el.addEventListener("click", async e => {
      const act = e.target.dataset.act, cid = el.dataset.cid;
      if (!act) return pickClip(cid);
      if (act === "del") {
        if (!confirm("Retirer cette vidéo du projet ?")) return;
        setProject(await api("DELETE", `/api/projects/${P.id}/clips/${cid}`));
      } else if (act === "zone") openZone(cid);
    });
  });
}

function clipOptions(selected, emptyLabel = "— choisir une vidéo —") {
  return `<option value="">${emptyLabel}</option>` + Object.values(P.clips).map(c =>
    `<option value="${c.id}" ${c.id === selected ? "selected" : ""}>${esc(c.name)} (${f2(c.duration)} s)</option>`).join("");
}
const TRANS = { cut: "Coupe franche", dissolve: "Fondu enchaîné", flash: "Flash blanc", dip_black: "Flash noir", zoom: "Zoom qui traverse (liaison)" };
const FILTERS = { auto: "Copier le look de l'original", none: "Aucun filtre", bw: "Noir & blanc", negative: "Négatif", negative_bw: "Négatif N&B" };

// vitesse la plus rapide (au centième) pour que toute la vidéo couvre la durée du plan
const fitSpeed = (clip, sh) => Math.max(0.25, Math.floor((clip.duration / sh.duration) * 100) / 100);

// ------------------------------------------------------------------ timeline de la vidéo du masque
// Toute la vidéo du masque en bande d'images : le passage vu dans le verre et la suite en plein écran
// (plans suivants) sont surlignés. On touche / fait glisser pour choisir le moment.
function maskTimeline(i, sh, ov) {
  const c = P.clips[ov.clip_id], total = Math.max(0.1, +c.duration || 0.1);
  const d = ov.delay === "auto" ? 0 : (+ov.delay || 0), off = +ov.offset || 0;
  const len = Math.max(0.1, sh.duration - Math.min(d, sh.duration - 0.1));
  const segs = [{ a: off, b: off + len, cls: "mask", label: `👓 Masque (plan ${i + 1})` }];
  for (let j = i + 1; j < P.shots.length; j++) {
    const rj = P.shots[j].resolved || {};
    if (rj.clip_id !== ov.clip_id || !rj.auto) break;
    const a = +rj.offset || 0;
    segs.push({ a, b: a + P.shots[j].duration * (+rj.speed || 1), cls: "next", label: `Plan ${j + 1} plein écran` });
  }
  const pct = v => (Math.min(total, Math.max(0, v)) / total * 100).toFixed(2);
  return `<div class="mtl-wrap mt" data-mtl="${i}" data-total="${total}" data-off="${off}" data-len="${len}">
    <div class="small"><b>🎞 Moment de la vidéo du masque</b> <span class="muted">— touche ou fais glisser le cadre bleu</span></div>
    <div class="mtl">
      <img src="/api/projects/${P.id}/clips/${c.id}/strip" alt="" draggable="false">
      ${segs.map(s => `<div class="mtl-seg ${s.cls}" data-a="${s.a}" data-b="${s.b}" style="left:${pct(s.a)}%;width:${(pct(s.b) - pct(s.a)).toFixed(2)}%"><span>${s.label}</span></div>`).join("")}
    </div>
    <div class="row between small muted"><span>0 s</span><span class="mtl-info"></span><span>${f2(total)} s</span></div>
    <div class="row gap wrap mt">
      <button class="btn small ghost" data-mtlstep="-0.1">◀ 0,1 s</button>
      <button class="btn small ghost" data-mtlstep="0.1">0,1 s ▶</button>
      <button class="btn small" data-mtlplay>▶ Voir ce passage</button>
    </div>
    <img class="mtl-prev hidden" alt="">
    <video class="mtl-vid hidden" muted playsinline preload="none" src="${clipSrc(c)}"></video>
  </div>`;
}

// ------------------------------------------------------------------ cadrage de la vidéo du masque (dans le plan)
// L'image de la vidéo du masque avec un cadre = ce qu'on voit dans le verre. On fait glisser l'image
// pour recadrer, on zoome avec la réglette, les boutons ou deux doigts. Même calcul que le rendu.
function lensAspect(main) {
  const z = main.zone || {}, r = z.rect || [0, 0, 1, 1], mb = z.shape === "auto" && z.mask_box ? z.mask_box : [0, 0, 1, 1];
  return Math.max(0.2, (r[2] * (main.width || 1) * mb[2]) / Math.max(1e-6, r[3] * (main.height || 1) * mb[3]));
}
function maskCrop(i, ov, main) {
  const z = fmClampZoom(+ov.zoom || 1);
  return `<div class="mcrop-wrap mt" data-mcrop="${i}" data-aspect="${lensAspect(main)}">
    <div class="small"><b>✂️ Cadrage dans le masque</b> <span class="muted">— fais glisser l'image, zoome avec la réglette ou deux doigts</span></div>
    <div class="mcrop-row">
      <div class="mcrop"><img src="/api/projects/${P.id}/clips/${ov.clip_id}/frame?t=${(+ov.offset || 0).toFixed(2)}&w=640" alt="" draggable="false"><div class="mcrop-box"></div></div>
      <div class="mcrop-side"><div class="small muted">Dans le verre :</div><canvas class="mcrop-lens" width="240" height="120"></canvas></div>
    </div>
    <div class="row gap mt"><button class="btn small ghost" data-mczoom="-1" aria-label="Dézoomer">−</button>
      <input type="range" class="mcrop-zoom" min="0.4" max="4" step="0.05" value="${z}" style="flex:1">
      <button class="btn small ghost" data-mczoom="1" aria-label="Zoomer">+</button><b class="mcrop-zv small">×${z.toFixed(1)}</b>
      <button class="btn small ghost" data-mcreset>Recentrer</button></div>
  </div>`;
}

function bindMaskCrops() {
  $$("[data-mcrop]").forEach(w => {
    const i = +w.dataset.mcrop, A = +w.dataset.aspect;
    const box = $(".mcrop-box", w), img = $(".mcrop img", w), area = $(".mcrop", w), lens = $(".mcrop-lens", w);
    const zIn = $(".mcrop-zoom", w), zv = $(".mcrop-zv", w);
    const ov0 = (P.shots[i].slot || {}).overlay || {};
    const st = { x: ov0.x ?? 0.5, y: ov0.y ?? 0.5, zoom: fmClampZoom(+ov0.zoom || 1) };
    lens.height = Math.round(lens.width / A);
    const geo = () => { // même calcul que le rendu (_crop_box)
      const IW = img.naturalWidth, IH = img.naturalHeight;
      if (!IW) return null;
      let cw, ch;
      if (IW / IH > A) { ch = IH; cw = IH * A; } else { cw = IW; ch = IW / A; }
      cw /= st.zoom; ch /= st.zoom;
      const cl = (v, s, f) => Math.min(Math.max(v, Math.min(s / 2, f - s / 2)), Math.max(s / 2, f - s / 2));
      return { IW, IH, cw, ch, cx: cl(st.x * IW, cw, IW), cy: cl(st.y * IH, ch, IH) };
    };
    const draw = () => {
      const g = geo(); if (!g) return;
      box.style.left = ((g.cx - g.cw / 2) / g.IW * 100) + "%"; box.style.top = ((g.cy - g.ch / 2) / g.IH * 100) + "%";
      box.style.width = (g.cw / g.IW * 100) + "%"; box.style.height = (g.ch / g.IH * 100) + "%";
      const c = lens.getContext("2d");
      c.fillStyle = "#000"; c.fillRect(0, 0, lens.width, lens.height);
      if (st.zoom < 1) { // bords : la même image floutée, comme dans le rendu
        c.filter = "blur(4px) brightness(0.65)";
        const s = Math.max(lens.width / g.IW, lens.height / g.IH);
        c.drawImage(img, (lens.width - g.IW * s) / 2, (lens.height - g.IH * s) / 2, g.IW * s, g.IH * s);
        c.filter = "none";
      }
      const k = lens.width / g.cw;
      c.drawImage(img, (0 - (g.cx - g.cw / 2)) * k, (0 - (g.cy - g.ch / 2)) * k, g.IW * k, g.IH * k);
      zIn.value = st.zoom; zv.textContent = "×" + st.zoom.toFixed(1);
    };
    let saveTimer = 0;
    const save = () => {
      clearTimeout(saveTimer);
      saveTimer = setTimeout(() => {
        const ov = { ...((P.shots[i].slot || {}).overlay || {}), x: +st.x.toFixed(4), y: +st.y.toFixed(4), zoom: +st.zoom.toFixed(3) };
        patchShot(i, { overlay: ov }, true);
      }, 400);
    };
    const setZoom = z => { st.zoom = fmClampZoom(z); draw(); };
    img.addEventListener("load", draw);
    if (img.complete) draw();
    area.style.touchAction = "none";
    const touches = new Map();
    let drag = null, pinch = null;
    const spread = () => { const [a, b] = [...touches.values()]; return Math.hypot(a.x - b.x, a.y - b.y); };
    area.addEventListener("pointerdown", e => {
      e.preventDefault(); area.setPointerCapture(e.pointerId);
      touches.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (touches.size === 2) { drag = null; pinch = { d: spread(), z: st.zoom }; return; }
      drag = { x: e.clientX, y: e.clientY, sx: st.x, sy: st.y };
    });
    area.addEventListener("pointermove", e => {
      if (!touches.has(e.pointerId)) return;
      touches.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (pinch && touches.size === 2) { setZoom(pinch.z * spread() / Math.max(1, pinch.d)); return; }
      if (!drag) return;
      const r = area.getBoundingClientRect(); // on fait glisser le cadre sur l'image
      st.x = Math.min(1, Math.max(0, drag.sx + (e.clientX - drag.x) / r.width));
      st.y = Math.min(1, Math.max(0, drag.sy + (e.clientY - drag.y) / r.height));
      draw();
    });
    const up = e => {
      touches.delete(e.pointerId);
      if (touches.size < 2) pinch = null;
      if (!touches.size) { drag = null; save(); }
    };
    area.addEventListener("pointerup", up);
    area.addEventListener("pointercancel", up);
    area.addEventListener("wheel", e => { e.preventDefault(); setZoom(st.zoom * (e.deltaY < 0 ? 1.08 : 1 / 1.08)); save(); }, { passive: false });
    zIn.addEventListener("input", () => setZoom(+zIn.value));
    zIn.addEventListener("change", save);
    $$("[data-mczoom]", w).forEach(b => b.addEventListener("click", () => { setZoom(st.zoom * (+b.dataset.mczoom > 0 ? 1.15 : 1 / 1.15)); save(); }));
    $("[data-mcreset]", w).addEventListener("click", () => { st.x = 0.5; st.y = 0.5; st.zoom = 1; draw(); save(); });
  });
}

function bindMaskTimelines() {
  $$("[data-mtl]").forEach(w => {
    const i = +w.dataset.mtl, total = +w.dataset.total, base = +w.dataset.off, len = +w.dataset.len;
    const bar = $(".mtl", w), segs = $$(".mtl-seg", w), info = $(".mtl-info", w);
    const prev = $(".mtl-prev", w), vid = $(".mtl-vid", w);
    const cid = ((P.shots[i].slot || {}).overlay || {}).clip_id;
    const clamp = v => Math.min(Math.max(0, total - len), Math.max(0, v));
    let off = base, grab = 0, drag = false, prevTimer = 0;
    const place = () => {
      const dl = off - base;
      segs.forEach(s => {
        const a = Math.min(total, Math.max(0, +s.dataset.a + dl)), b = Math.min(total, Math.max(0, +s.dataset.b + dl));
        s.style.left = (a / total * 100) + "%"; s.style.width = (Math.max(0, b - a) / total * 100) + "%";
      });
      const last = segs[segs.length - 1];
      info.textContent = `masque ${f2(off)} → ${f2(off + len)} s` + (segs.length > 1 ? ` · puis jusqu'à ${f2(+last.dataset.b + off - base)} s` : "");
    };
    const showPrev = () => {
      clearTimeout(prevTimer);
      prevTimer = setTimeout(() => { prev.src = `/api/projects/${P.id}/clips/${cid}/frame?t=${off.toFixed(2)}&w=480`; prev.classList.remove("hidden"); }, 120);
    };
    const save = v => {
      const ov = { ...((P.shots[i].slot || {}).overlay || {}), offset: +clamp(v).toFixed(2) };
      patchShot(i, { overlay: ov }, true);
    };
    const tAt = e => { const r = bar.getBoundingClientRect(); return Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * total; };
    bar.style.touchAction = "none"; // le doigt déplace le cadre au lieu de faire défiler la page
    bar.addEventListener("pointerdown", e => {
      e.preventDefault(); bar.setPointerCapture(e.pointerId);
      const t = tAt(e);
      grab = t >= off && t <= off + len ? t - off : 0; // dans le cadre : on le fait glisser ; ailleurs : il commence là
      off = clamp(t - grab); drag = true; place(); showPrev();
    });
    bar.addEventListener("pointermove", e => { if (drag) { off = clamp(tAt(e) - grab); place(); showPrev(); } });
    const end = () => { if (!drag) return; drag = false; if (Math.abs(off - base) > 0.01) save(off); };
    bar.addEventListener("pointerup", end);
    bar.addEventListener("pointercancel", end);
    $$("[data-mtlstep]", w).forEach(b => b.addEventListener("click", () => save(base + +b.dataset.mtlstep)));
    $("[data-mtlplay]", w).addEventListener("click", () => {
      const stop = +segs[segs.length - 1].dataset.b;
      vid.classList.remove("hidden"); prev.classList.add("hidden");
      const go = () => { vid.currentTime = base; vid.play(); };
      vid.ontimeupdate = () => { if (vid.currentTime >= stop) vid.pause(); };
      if (vid.readyState >= 1) go(); else { vid.preload = "auto"; vid.addEventListener("loadedmetadata", go, { once: true }); vid.load(); }
    });
    place();
  });
}

function renderShots() {
  $("#shotCount").textContent = `(${P.shots.length})`;
  const html = P.shots.map((sh, i) => {
    const slot = sh.slot || {}, r = sh.resolved || {};
    const own = slot.clip_id && P.clips[slot.clip_id];
    const clip = P.clips[r.clip_id];
    const speed = +(r.speed || 1);
    const need = sh.duration * speed;
    const chips = [
      ...(sh.music ? [`<span class="chip fx">${sh.music === "fort" ? "🔊 Musique forte" : "🎵 Passage calme"}</span>`] : []),
      ...(sh.continues ? [`<span class="chip suite">↪ Suite du plan ${i}</span>`] : []),
      ...sh.look_tags.map(t => `<span class="chip">${esc(t)}</span>`),
      ...sh.effect_labels.map(t => `<span class="chip fx">${esc(t)}</span>`),
    ].join("");
    let slotHtml;
    if (own) {
      const maxOff = Math.max(0, clip.duration - need);
      const short = clip.duration + 0.05 < need;
      slotHtml = `<div class="slot">
        <video class="prev" src="${clipSrc(clip)}#t=${(+slot.offset || 0).toFixed(2)}" preload="metadata" muted playsinline data-i="${i}"></video>
        <div class="sfields">
          <select data-k="clip_id" data-i="${i}" class="wide">${clipOptions(slot.clip_id, "— vider la case —")}</select>
          <div class="field"><label>Début dans ta vidéo : <b class="offv">${f2(+slot.offset || 0)} s</b> → ${f2((+slot.offset || 0) + need)} s</label>
            <input type="range" data-k="offset" data-i="${i}" min="0" max="${maxOff.toFixed(2)}" step="0.04" value="${(+slot.offset || 0).toFixed(2)}" ${maxOff <= 0 ? "disabled" : ""}></div>
          <div class="row gap wrap"><button class="btn small ghost" data-play="${i}">▶ Voir ce passage</button>
          <button class="btn small primary" data-pass="${i}">⛶ Agrandir pour choisir le passage</button></div>
          ${short ? `<div class="warn">⚠ Ta vidéo est trop courte (${f2(clip.duration)} s pour ${f2(need)} s) : la dernière image sera figée.
            <button class="btn small" data-fitspeed="${i}">🐢 Ralentir pour qu'elle suffise (×${fitSpeed(clip, sh)})</button></div>` : ""}
        </div></div>`;
    } else if (r.clip_id && r.auto === "overlay") {
      slotHtml = `<div class="slot-auto">👓↪ <b>Plongée dans le masque</b> : la vidéo qui était dans les lunettes au plan ${i} continue ici en plein écran
        (de ${f2(r.offset)} s à ${f2(r.offset + need)} s de « ${esc(clip.name)} »).
        ${clip.duration + 0.05 < r.offset + need ? `<div class="warn">⚠ Cette vidéo se termine avant la fin du plan (elle dure ${f2(clip.duration)} s) : l'image sera figée. Dans le plan ${i}, choisis un moment plus tôt (✥ Déplacer / zoomer → « Moment ») ou une vidéo plus longue.</div>` : ""}
        <div class="mt"><button class="btn small ghost" data-k2="follow_mode" data-v="" data-i="${i}">Annuler (plan normal)</button></div></div>`;
    } else if (r.clip_id && r.auto) {
      slotHtml = `<div class="slot-auto">↪ <b>Suite automatique</b> : ta vidéo du plan ${i} continue ici (de ${f2(r.offset)} s à ${f2(r.offset + need)} s de « ${esc(clip.name)} »).
        ${clip.duration + 0.05 < r.offset + need ? `<div class="warn">⚠ La vidéo est trop courte pour aller jusque-là : prends un clip plus long au plan ${i}.</div>` : ""}
        <div class="mt"><select data-k="clip_id" data-i="${i}">${clipOptions("", "Mettre une autre vidéo à la place…")}</select></div></div>`;
    } else if (sh.kind !== "clip") {
      slotHtml = `<div class="slot-auto">${sh.kind === "black" ? "Écran noir" : "Écran blanc"} : rien à mettre.
        <div class="mt"><select data-k="clip_id" data-i="${i}">${clipOptions("", "Mettre une vidéo quand même…")}</select></div></div>`;
    } else {
      const stb = (sh.effects || {}).strobe;
      slotHtml = `<div class="slot-empty">${stb && stb.cutout ? `Glisse ici une vidéo ou photo de <b>toi, de face</b> (buste) : tu seras détouré automatiquement` : `Glisse une vidéo ici`} (${f2(sh.duration)} s)
        <div class="mt"><select data-k="clip_id" data-i="${i}">${clipOptions("")}</select>
        <label class="btn small ghost">Importer…<input type="file" accept="video/*,image/*" hidden data-up="${i}"></label></div></div>`;
    }
    const prevOv = i > 0 && ((P.shots[i - 1].resolved || {}).overlay || {}).clip_id;
    if (prevOv && r.auto !== "overlay" && !own && sh.kind === "clip") {
      slotHtml += `<div class="mt"><button class="btn small zone-cta" data-k2="follow_mode" data-v="overlay" data-i="${i}">👓↪ Ce plan = la suite de la vidéo du masque (plan ${i}) en plein écran</button></div>`;
    }
    // incrustation
    let ovHtml = "";
    if (!clip && sh.kind === "clip" && !r.clip_id && Object.values(P.clips).some(c => c.zone)) {
      ovHtml = `<div class="small muted mt">👓 Pour mettre une vidéo dans les lunettes : choisis d'abord ci-dessus la vidéo où l'on voit les lunettes.</div>`;
    }
    if (clip && !clip.zone && sh.kind === "clip") {
      ovHtml = `<div class="mt"><button class="btn ghost small zone-cta" data-zone="${clip.id}">👓 Mettre des vidéos dans les lunettes (ou une autre zone) de cette vidéo</button></div>`;
    }
    if (clip && clip.zone) {
      const ov = slot.overlay || {}, rov = r.overlay || {};
      ovHtml = `<div class="ovbox"><b>👓 Vidéo dans la zone</b> <span class="muted small">— glisse une vidéo ici</span> <span class="muted small">(${esc(clip.name)} a une zone d'incrustation)</span>
        ${rov.auto && !ov.clip_id ? `<div class="small" style="color:#9cc0ff">↪ Suite de la vidéo incrustée du plan ${i} (« ${esc((P.clips[rov.clip_id] || {}).name)} » à ${f2(rov.offset)} s)</div>` : ""}
        <div class="row gap wrap mt"><select data-ov="clip_id" data-i="${i}">${clipOptions(ov.clip_id, rov.auto ? "↪ suite automatique" : "— rien dans la zone —")}</select>
        ${ov.clip_id ? `<label class="small">début à <input type="number" class="numin" min="0" step="0.1" value="${(+ov.offset || 0).toFixed(1)}" data-ov="offset" data-i="${i}"> s</label>` : ""}
        <select data-k="overlay_look" data-i="${i}" title="Couleurs de la vidéo dans la zone">
          <option value="original">🎨 Garder ses couleurs d'origine</option>
          <option value="match" ${slot.overlay_look === "match" ? "selected" : ""}>Même filtre que le plan (ex. N&B)</option></select>
        <label class="btn small primary">⬆ Importer des vidéos pour la zone<input type="file" accept="video/*,image/*" multiple hidden data-ovup="${i}"></label>
        ${(ov.clip_id || rov.clip_id) ? `<button class="btn primary frame-big" data-frame="${i}">✥ Déplacer / zoomer l'image dans le masque</button>` : ""}
        <button class="btn small ghost" data-zone="${clip.id}">Modifier la zone</button></div>
        ${ov.clip_id || (ov.burst || []).length ? `<div class="row gap wrap small mt">
          <label>▶ La vidéo démarre <select data-ovx="delay" data-i="${i}">
            <option value="">dès le début du plan</option>
            <option value="auto" ${ov.delay === "auto" ? "selected" : ""}>quand le verre est bien visible (tête relevée…)</option>
            ${[...new Set([0.3, 0.5, 0.8, 0.9, 1, 1.2, 1.5, 2, ...(ov.delay && ov.delay !== "auto" ? [+ov.delay] : [])])].sort((a, b) => a - b).map(v => `<option value="${v}" ${+ov.delay === v ? "selected" : ""}>après ${v} s</option>`).join("")}</select></label>
          <label class="check" title="Pendant la fin du plan, la personne de la vidéo est détourée et dépasse du masque"><input type="checkbox" data-ovx="popout" data-i="${i}" ${ov.popout ? "checked" : ""}> 🏂 La personne sort du masque à la fin</label>
          ${ov.popout ? `<select data-ovx="popout_len" data-i="${i}">${[0.3, 0.5, 0.6, 0.8, 1.2].map(v => `<option value="${v}" ${+ov.popout === v ? "selected" : ""}>${v} s</option>`).join("")}</select>
          <select data-ovx="popout_big" data-i="${i}"><option value="">en restant près du masque</option><option value="1" ${ov.popout_big ? "selected" : ""}>en grand et en entier devant</option></select>` : ""}
        </div>` : ""}
        ${ov.clip_id && P.clips[ov.clip_id] ? maskTimeline(i, sh, ov) + maskCrop(i, ov, clip) : ""}
        <div class="muted small mt">Astuce : sélectionne plusieurs vidéos d'un coup, elles se placent une par plan (plan ${i + 1}, ${i + 2}…).</div>
        <details class="mt" ${(ov.burst || []).length ? "open" : ""}><summary><b>⚡ Rafale dans le masque</b> <span class="muted small">— plein de photos/vidéos qui défilent très vite dans les verres</span></summary>
          <div class="row gap wrap small mt">
            <label class="btn small primary">⬆ Importer les photos de la rafale<input type="file" accept="video/*,image/*" multiple hidden data-burstup="${i}"></label>
            Vitesse <select data-burstint="${i}">${[[0.034, "1 image (très rapide)"], [0.067, "2 images"], [0.1, "3 images"], [0.167, "5 images"]].map(([v, l]) => `<option value="${v}" ${Math.abs((+ov.burst_interval || 0.067) - v) < 0.01 ? "selected" : ""}>${l}</option>`).join("")}</select>
            ${(ov.burst || []).length ? `<button class="btn small ghost" data-burstclear="${i}">Vider la rafale</button>` : ""}</div>
          <div class="row gap wrap small mt">${Object.values(P.clips).filter(c => c.id !== clip.id).map(c => `<label class="check"><input type="checkbox" data-burst="${c.id}" data-i="${i}" ${(ov.burst || []).includes(c.id) ? "checked" : ""}> ${esc(c.name)}</label>`).join("") || `<span class="muted">Importe d'abord tes photos.</span>`}</div>
          ${(ov.burst || []).length ? `<div class="small mt" style="color:#9cc0ff">${ov.burst.length} photo(s)/vidéo(s) dans la rafale, dans cet ordre.</div>` : ""}
        </details></div>`;
    }
    const eff = sh.effects || {};
    if (eff.strobe && sh.kind === "clip") {
      const st = eff.strobe, chosen = slot.strobe_clips || [];
      const on = slot.strobe !== false, cut = slot.strobe_cutout !== undefined ? slot.strobe_cutout : st.cutout;
      const sf = slot.subject_filter || (st.subject_bw ? "bw" : "none");
      const others = Object.values(P.clips).filter(c => c.id !== r.clip_id);
      ovHtml += `<div class="ovbox"><b>⚡ ${st.cutout ? "Détourage + fond qui défile" : "Montage éclair"}</b>
        <span class="muted small">— le décor change toutes les ${f2(st.interval)} s (${st.count} fois dans l'original)</span>
        <div class="row gap wrap mt">
          <label class="check"><input type="checkbox" data-k="strobe" data-i="${i}" ${on ? "checked" : ""}> Effet activé</label>
          <select data-k="strobe_cutout" data-i="${i}"><option value="">Seulement les photos, à la suite</option><option value="1" ${cut ? "selected" : ""}>La personne détourée devant les photos</option></select>
          ${cut ? `<select data-k="subject_filter" data-i="${i}"><option value="bw">Personne en noir & blanc</option><option value="none" ${sf === "none" ? "selected" : ""}>Personne en couleur</option></select>` : ""}
        </div>
        <div class="row gap wrap mt">
          <label class="btn small primary">⬆ Importer les photos de la rafale<input type="file" accept="video/*,image/*" multiple hidden data-strobeup="${i}"></label>
          ${chosen.length ? `<button class="btn small ghost" data-k2="strobe_clips" data-i="${i}">Vider la rafale</button>` : ""}
        </div>
        <div class="small mt"><b>${cut ? "Décors qui défilent" : "Photos qui défilent"}</b> ${chosen.length ? `<span style="color:#9cc0ff">— ${chosen.length} dans cet ordre : ${chosen.map(c => P.clips[c] ? esc(P.clips[c].name) : "").join(", ")}</span>` : `<span class="muted">— automatique : les vidéos/photos des autres plans. Importe ou coche pour choisir toi-même :</span>`}</div>
        <div class="row gap wrap small">${others.map(c => `<label class="check"><input type="checkbox" data-sbg="${c.id}" data-i="${i}" ${chosen.includes(c.id) ? "checked" : ""}> ${esc(c.name)}</label>`).join("") || `<span class="muted">Importe d'abord tes vidéos/photos.</span>`}</div></div>`;
    }
    const settings = (own || (r.clip_id && r.auto)) || sh.kind === "clip" ? `
      <details ${slot._open ? "open" : ""}><summary>Réglages du plan (filtre, vitesse, texte, transition…)</summary>
        <div class="grid2">
          <div class="field"><label>Filtre</label><select data-k="filter" data-i="${i}">${Object.entries(FILTERS).map(([k, v]) => `<option value="${k}" ${(slot.filter || "auto") === k ? "selected" : ""}>${v}</option>`).join("")}</select></div>
          <div class="field"><label>Vitesse</label><select data-k="speed" data-i="${i}">${[...new Set([0.25, 0.5, 0.75, 1, 1.25, 1.5, 2, 3, 4, +(slot.speed || 1)])].sort((a, b) => a - b).map(v => `<option value="${v}" ${(+(slot.speed || 1)) === v ? "selected" : ""}>${v === 1 ? "Normale" : "×" + v}${v < 1 ? " (ralenti)" : ""}</option>`).join("")}</select></div>
          <div class="field"><label>Cadrage</label><select data-k="fit" data-i="${i}"><option value="cover">Remplir l'écran</option><option value="contain" ${slot.fit === "contain" ? "selected" : ""}>Vidéo entière (bandes noires)</option></select></div>
          <div class="field"><label>Transition d'entrée</label><select data-k="transition" data-i="${i}" ${i === 0 ? "disabled" : ""}>${Object.entries(TRANS).map(([k, v]) => `<option value="${k}" ${sh.transition.type === k ? "selected" : ""}>${v}</option>`).join("")}</select></div>
        </div>
        <div class="row gap small">Recadrage <input type="range" data-k="crop_zoom" data-i="${i}" min="1" max="3" step="0.05" value="${slot.crop_zoom || 1}" title="Zoome dans ta vidéo (grossir le sujet, sortir un logo du cadre)">
          ↔ <input type="range" data-k="crop_x" data-i="${i}" min="0" max="1" step="0.05" value="${slot.crop_x ?? 0.5}" title="Gauche / droite">
          ↕ <input type="range" data-k="crop_y" data-i="${i}" min="0" max="1" step="0.05" value="${slot.crop_y ?? 0.5}" title="Haut / bas"></div>
        <div class="row gap wrap small">
          ${eff.zoom ? `<label class="check"><input type="checkbox" data-k="apply_zoom" data-i="${i}" ${slot.apply_zoom !== false ? "checked" : ""}> Zoom de l'original</label>` : ""}
          ${eff.shake ? `<label class="check"><input type="checkbox" data-k="apply_shake" data-i="${i}" ${slot.apply_shake !== false ? "checked" : ""}> Tremblement</label>` : ""}
          ${sh.kind === "clip" ? `<label class="check" title="La personne du plan est détourée et le décor derrière change en rafale (pour les rafales de son)"><input type="checkbox" data-strobefx data-i="${i}" ${eff.strobe ? "checked" : ""}> ⚡ Fond qui défile en rafale</label>` : ""}
          ${clip && clip.zone ? `<label class="check" title="Flash blanc uniquement dans les verres au début du plan"><input type="checkbox" data-fx="zone_flash" data-i="${i}" ${eff.zone_flash ? "checked" : ""}> ⚡ Flash dans le masque</label>` : ""}
          ${i > 0 ? `<label class="check" title="La vidéo du plan précédent continue dans ce plan si tu ne mets rien"><input type="checkbox" data-k="continues" data-i="${i}" ${sh.continues ? "checked" : ""}> Suite du plan précédent</label>` : ""}
        </div>
        <div class="field"><label>Texte à l'écran (optionnel)</label><textarea data-k="text" data-i="${i}" rows="1" placeholder="Ex : POV : premier jour de ski">${esc(slot.text || "")}</textarea></div>
        <div class="row gap small">Position <select data-k="text_pos" data-i="${i}">${[["top", "Haut"], ["upper", "Haut-milieu (dans le ciel)"], ["center", "Milieu"], ["bottom", "Bas"]].map(([k, v]) => `<option value="${k}" ${(slot.text_pos || "center") === k ? "selected" : ""}>${v}</option>`).join("")}</select>
          Taille <input type="range" data-k="text_size" data-i="${i}" min="0.025" max="0.14" step="0.005" value="${slot.text_size || 0.045}"></div>
        <div class="row gap small mt">Style <select data-k="text_style" data-i="${i}">${[["classic", "Classique (blanc)"], ["impact", "Affiche (gros, orange)"], ["cine", "Titre posé (gros, clair)"]].map(([k, v]) => `<option value="${k}" ${(slot.text_style || "classic") === k ? "selected" : ""}>${v}</option>`).join("")}</select>
          Apparition <select data-k="text_anim" data-i="${i}">${[["none", "Tout d'un coup"], ["words", "Mot par mot (s'ajoutent)"], ["word", "Un mot à la fois"]].map(([k, v]) => `<option value="${k}" ${(slot.text_anim || "none") === k ? "selected" : ""}>${v}</option>`).join("")}</select>
          Couleur <input type="color" data-k="text_color" data-i="${i}" value="${slot.text_color || (slot.text_style === "impact" ? "#f39a4a" : slot.text_style === "cine" ? "#e8ecef" : "#ffffff")}"></div>
        ${i < P.shots.length - 1 ? `<div class="mt"><button class="btn small ghost" data-merge="${i}" title="Si la détection a coupé un plan en deux par erreur">Fusionner avec le plan suivant</button></div>` : ""}
      </details>` : "";
    return `<div class="shot ${i === selShot ? "sel" : ""}" id="shot${i}" data-i="${i}">
      <div class="ref" data-seek="${i}"><img src="${sh.thumb ? file(sh.thumb) : ""}" alt=""><span class="num">${i + 1}</span><span class="dur">${f2(sh.duration)} s</span></div>
      <div>
        <div class="row between"><b>Plan ${i + 1}</b><span class="muted small">${f2(sh.start)} s → ${f2(sh.end)} s</span></div>
        <div class="chips">${chips || `<span class="muted small">Pas d'effet particulier</span>`}</div>
        ${slotHtml}${ovHtml}${settings}
      </div></div>`;
  }).join("");
  $("#shotList").innerHTML = html;
  bindShots();
}

// Sur téléphone : toucher une vidéo de la liste, puis toucher le plan (ou sa zone) où la mettre.
let picked = null;
function pickClip(cid) {
  picked = picked === cid ? null : cid;
  $$(".clip").forEach(el => el.classList.toggle("picked", el.dataset.cid === picked));
  document.body.classList.toggle("picking", !!picked);
  if (picked) toast("Touche maintenant le plan où la placer");
}
function placePicked(i, e) {
  const cid = picked; pickClip(cid);
  const sh = P.shots[i], main = P.clips[(sh.resolved || {}).clip_id];
  if (e.target.closest(".ovbox") && main && main.zone) {
    toast("→ placé dans la zone (lunettes) du plan " + (i + 1));
    return patchShot(i, { overlay: { clip_id: cid, offset: 0 } });
  }
  toast("→ placé dans le plan " + (i + 1));
  return patchShot(i, { clip_id: cid, offset: 0 });
}

function bindShots() {
  bindMaskTimelines();
  bindMaskCrops();
  $$(".shot").forEach(el => {
    const i = +el.dataset.i;
    el.addEventListener("click", e => {
      if (!picked || e.target.closest("button, input, select, label, video")) return;
      e.preventDefault(); e.stopPropagation(); placePicked(i, e);
    }, true);
    el.addEventListener("dragover", e => { e.preventDefault(); el.classList.add("over"); });
    el.addEventListener("dragleave", () => el.classList.remove("over"));
    el.addEventListener("drop", async e => {
      e.preventDefault(); el.classList.remove("over");
      const cid = e.dataTransfer.getData("text/clip");
      const sh = P.shots[i], main = P.clips[(sh.resolved || {}).clip_id];
      const toZone = e.target.closest(".ovbox") || (main && main.zone && !(sh.slot || {}).clip_id && sh.continues);
      if (toZone && main && main.zone) {
        toast("→ placé dans la zone (lunettes) du plan " + (i + 1));
        if (cid) return patchShot(i, { overlay: { clip_id: cid, offset: 0 } });
        if (e.dataTransfer.files.length) return uploadClips([...e.dataTransfer.files], null, i);
        return;
      }
      if (cid) return patchShot(i, { clip_id: cid, offset: 0 });
      if (e.dataTransfer.files.length) uploadClips([...e.dataTransfer.files], i);
    });
  });
  $$("[data-seek]").forEach(el => el.addEventListener("click", () => selectShot(+el.dataset.seek, true)));
  $$("[data-zone]").forEach(b => b.addEventListener("click", () => openZone(b.dataset.zone)));
  $$("[data-k2]").forEach(b => b.addEventListener("click", () => patchShot(+b.dataset.i, { [b.dataset.k2]: b.dataset.v || null })));
  $$("[data-fitspeed]").forEach(b => b.addEventListener("click", () => {
    const i = +b.dataset.fitspeed, sh = P.shots[i], clip = P.clips[(sh.slot || {}).clip_id];
    if (clip) patchShot(i, { speed: fitSpeed(clip, sh), offset: 0 }, true);
  }));
  $$("[data-strobefx]").forEach(c => c.addEventListener("change", () => {
    const sh = P.shots[+c.dataset.i], n = Math.max(2, Math.round(sh.duration / 0.07));
    patchShot(+c.dataset.i, { effects: { strobe: c.checked ? { interval: 0.07, count: n, cutout: true, subject_bw: false } : null } }, true);
  }));
  $$("[data-fx]").forEach(c => c.addEventListener("change", () =>
    patchShot(+c.dataset.i, { effects: { [c.dataset.fx]: c.checked ? { duration: 0.12 } : null } }, true)));
  $$("[data-frame]").forEach(b => b.addEventListener("click", () => openFrame(+b.dataset.frame)));
  $$("[data-ovup]").forEach(inp => inp.addEventListener("change", () => uploadClips([...inp.files], null, +inp.dataset.ovup)));
  $$("[data-burstup]").forEach(inp => inp.addEventListener("change", () => uploadClips([...inp.files], null, null, +inp.dataset.burstup)));
  $$("[data-strobeup]").forEach(inp => inp.addEventListener("change", () => uploadClips([...inp.files], null, null, null, +inp.dataset.strobeup)));
  const burstOv = i => ({ ...((P.shots[i].slot || {}).overlay || {}) });
  $$("[data-burst]").forEach(c => c.addEventListener("change", () => {
    const i = +c.dataset.i, ov = burstOv(i), cur = (ov.burst || []).filter(x => x !== c.dataset.burst);
    if (c.checked) cur.push(c.dataset.burst);
    ov.burst = cur; ov.clip_id = cur.length ? null : ov.clip_id;
    patchShot(i, { overlay: cur.length || ov.clip_id ? ov : null }, true);
  }));
  $$("[data-burstint]").forEach(sel => sel.addEventListener("change", () => {
    const i = +sel.dataset.burstint, ov = burstOv(i); ov.burst_interval = +sel.value; patchShot(i, { overlay: ov }, true);
  }));
  $$("[data-burstclear]").forEach(b => b.addEventListener("click", () => patchShot(+b.dataset.burstclear, { overlay: null }, true)));
  $$("[data-up]").forEach(inp => inp.addEventListener("change", () => uploadClips([...inp.files], +inp.dataset.up)));
  $$("[data-merge]").forEach(b => b.addEventListener("click", async () => {
    try { setProject(await api("POST", `/api/projects/${P.id}/shots/${b.dataset.merge}/merge`)); toast("Plans fusionnés"); } catch (e) { toast(e.message, true); }
  }));
  $$("[data-k]").forEach(inp => {
    const i = +inp.dataset.i, k = inp.dataset.k;
    const ev = (inp.type === "range" || inp.tagName === "TEXTAREA") ? "change" : (inp.type === "checkbox" ? "change" : "change");
    if (k === "offset") inp.addEventListener("input", () => {
      $(".offv", inp.closest(".slot")).textContent = f2(+inp.value) + " s";
      const v = $("video.prev", inp.closest(".slot")); if (v) v.currentTime = +inp.value;
    });
    inp.addEventListener(ev, () => {
      let val = inp.type === "checkbox" ? inp.checked : inp.value;
      const data = {};
      if (k === "offset" || k === "text_size" || k.startsWith("crop_")) val = +val;
      if (k === "speed") val = +val;
      if (k === "clip_id") { data.offset = 0; if (!val) val = null; }
      if (k === "transition") { data.transition = val; return patchShot(i, data, true); }
      data[k] = val;
      patchShot(i, data, true);
    });
  });
  $$("[data-sbg]").forEach(c => c.addEventListener("change", () => {
    const i = +c.dataset.i, cur = new Set(((P.shots[i].slot || {}).strobe_clips) || []);
    c.checked ? cur.add(c.dataset.sbg) : cur.delete(c.dataset.sbg);
    patchShot(i, { strobe_clips: [...cur] }, true);
  }));
  $$("[data-ovx]").forEach(inp => inp.addEventListener("change", () => {
    const i = +inp.dataset.i, ov = { ...(P.shots[i].slot || {}).overlay }, k = inp.dataset.ovx;
    if (k === "delay") ov.delay = inp.value ? (inp.value === "auto" ? "auto" : +inp.value) : null;
    if (k === "popout") ov.popout = inp.checked ? 0.5 : null;
    if (k === "popout_len") ov.popout = +inp.value;
    if (k === "popout_big") ov.popout_big = inp.value ? 1 : null;
    patchShot(i, { overlay: ov }, true);
  }));
  $$("[data-ov]").forEach(inp => inp.addEventListener("change", () => {
    const i = +inp.dataset.i, sh = P.shots[i], ov = { ...(sh.slot || {}).overlay };
    if (inp.dataset.ov === "clip_id") { ov.clip_id = inp.value || null; ov.offset = 0; }
    else ov.offset = +inp.value;
    patchShot(i, { overlay: ov.clip_id ? ov : null }, true);
  }));
  $$("[data-play]").forEach(b => b.addEventListener("click", () => {
    const i = +b.dataset.play, sh = P.shots[i], slot = sh.slot || {};
    const v = $("video.prev", b.closest(".slot"));
    const start = +slot.offset || 0, end = start + sh.duration * (+(slot.speed || 1));
    v.currentTime = start; v.playbackRate = +(slot.speed || 1); v.play();
    const stop = () => { if (v.currentTime >= end) { v.pause(); v.removeEventListener("timeupdate", stop); } };
    v.addEventListener("timeupdate", stop);
  }));
  $$("[data-pass]").forEach(b => b.addEventListener("click", () => openPass(+b.dataset.pass)));
  $$("video.prev").forEach(v => v.addEventListener("loadedmetadata", () => {
    const sh = P.shots[+v.dataset.i]; v.currentTime = +((sh.slot || {}).offset || 0);
  }, { once: true }));
}

async function patchShot(i, data, keepOpen = false) {
  const openDetails = keepOpen && $(`#shot${i} details`)?.open;
  try {
    const np = await api("PATCH", `/api/projects/${P.id}/shots/${i}`, data);
    const y = window.scrollY;
    setProject(np);
    if (openDetails) { const d = $(`#shot${i} details`); if (d) d.open = true; }
    window.scrollTo(0, y);
  } catch (e) { toast(e.message, true); }
}

function selectShot(i, seek) {
  selShot = i;
  $$(".shot").forEach(el => el.classList.toggle("sel", +el.dataset.i === i));
  $$(".seg").forEach(el => el.classList.toggle("sel", +el.dataset.i === i));
  if (seek) {
    const v = $("#player");
    if (!v.src) setTab("ref");
    v.currentTime = P.shots[i].start + 0.01;
  }
}

async function uploadClips(files, shot = null, overlayShot = null, burstShot = null, strobeShot = null) {
  if (!files.length) return;
  const fd = new FormData();
  files.forEach(f => fd.append("clips", f));
  if (strobeShot !== null) fd.append("strobe_shot", strobeShot);
  else if (burstShot !== null) fd.append("burst_shot", burstShot);
  else if (overlayShot !== null) fd.append("overlay_shot", overlayShot);
  else if (shot !== null) fd.append("shot", shot);
  else fd.append("autofill", $("#autoFill").checked ? "1" : "0");
  busy.show(files.length > 1 ? `Import de ${files.length} vidéos…` : "Import de la vidéo…");
  try {
    const np = await upload(`/api/projects/${P.id}/clips`, fd, p => busy.prog(p * 0.95, "Envoi"));
    busy.hide(); setProject(np); toast(files.length > 1 ? `${files.length} vidéos ajoutées` : "Vidéo ajoutée");
  } catch (e) { busy.hide(); toast(e.message, true); }
}

function renderOptions() {
  const o = P.options || {};
  $("#audioSel").value = o.audio || "original";
  $("#formatSel").value = o.format || "original";
  if ($("#musicEvery")) $("#musicEvery").value = P.music_cut || "auto";
  $("#customAudioRow").classList.toggle("hidden", o.audio !== "custom");
  $("#audioName").textContent = P.custom_audio ? "✓ " + P.custom_audio : "aucun fichier";
  $("#audioOffset").value = o.audio_offset || 0;
  $("#lookStrength").value = o.look_strength ?? 0.85;
  $("#lookVal").textContent = Math.round((o.look_strength ?? 0.85) * 100) + "%";
  $("#plansBtn").href = `/api/projects/${P.id}/plans.txt`;
  $("#renderResult").classList.toggle("hidden", !P.render);
  if (P.render) $("#dlRender").href = file(P.render.file) + `?dl=${encodeURIComponent((P.name || "video").replace(/[^\w\- ]+/g, "") + ".mp4")}&v=${P.render.at}`;
}
const patchProject = async data => { try { setProject(await api("PATCH", `/api/projects/${P.id}`, data)); } catch (e) { toast(e.message, true); } };

// ------------------------------------------------------------------ zone d'incrustation
const Z = { cid: null, rect: null, drag: null, track: null, raf: 0 };
function openZone(cid) {
  const c = P.clips[cid];
  Z.cid = cid; Z.rect = c.zone ? [...c.zone.rect] : null; Z.track = null;
  $("#zoneClipName").textContent = c.name;
  $("#zoneModal").classList.remove("hidden");
  $("#zoneShape").value = c.zone?.shape || "auto";
  $("#zoneShrink").value = c.zone?.shrink ?? 0;
  Z.maskImg = null;
  if (c.zone?.mask) { Z.maskImg = new Image(); Z.maskImg.onload = () => drawZone(); Z.maskImg.src = file(c.zone.mask) + "?v=" + Date.now(); }
  $("#zoneBlend").value = c.zone?.blend || "normal";
  $("#zoneFeather").value = c.zone?.feather ?? 0.02;
  $("#zoneOpacity").value = c.zone?.opacity ?? 1;
  $("#zonePreview").disabled = !c.zone;
  $("#zoneDelete").classList.toggle("hidden", !c.zone);
  $("#zoneProg").classList.add("hidden");
  const v = $("#zoneVideo");
  v.src = clipSrc(c);
  v.onloadedmetadata = () => {
    $("#zoneScrub").max = v.duration.toFixed(2);
    v.currentTime = c.zone ? c.zone.t : Math.min(1, v.duration / 2);
    $("#zoneScrub").value = v.currentTime;
    fitCanvas();
  };
  if (c.zone) api("GET", `/api/projects/${P.id}/clips/${cid}/zone`).then(t => Z.track = t);
}
function closeZone() { cancelAnimationFrame(Z.raf); $("#zoneVideo").pause(); $("#zoneModal").classList.add("hidden"); }
function fitCanvas() {
  const v = $("#zoneVideo"), c = $("#zoneCanvas");
  c.width = v.clientWidth; c.height = v.clientHeight;
  c.style.left = v.offsetLeft + "px"; c.style.top = v.offsetTop + "px";
  drawZone();
}
function drawZone(box) {
  const c = $("#zoneCanvas"), g = c.getContext("2d");
  g.clearRect(0, 0, c.width, c.height);
  const r = box || Z.rect;
  if (!r) return;
  const [x, y, w, h] = [r[0] * c.width, r[1] * c.height, r[2] * c.width, r[3] * c.height];
  g.fillStyle = "rgba(255,61,110,.25)"; g.strokeStyle = "#ff3d6e"; g.lineWidth = 2;
  const shape = $("#zoneShape").value;
  const zc = P.clips[Z.cid]?.zone;
  if (shape === "auto" && Z.maskImg && Z.maskImg.complete && zc?.mask_box && !Z.drag) {
    // contour détecté, teinté en rose
    const [mx, my, mw, mh] = zc.mask_box;
    const off = document.createElement("canvas"); off.width = Math.max(1, mw * w); off.height = Math.max(1, mh * h);
    const og = off.getContext("2d");
    og.drawImage(Z.maskImg, 0, 0, off.width, off.height);
    og.globalCompositeOperation = "source-in"; og.fillStyle = "rgba(255,61,110,.55)"; og.fillRect(0, 0, off.width, off.height);
    g.drawImage(off, x + mx * w, y + my * h);
    g.setLineDash([5, 4]); g.strokeStyle = "#fff8"; g.lineWidth = 1; g.strokeRect(x, y, w, h); g.setLineDash([]);
    return;
  }
  g.beginPath();
  if (shape === "ellipse") g.ellipse(x + w / 2, y + h / 2, w / 2, h / 2, 0, 0, Math.PI * 2);
  else if (shape === "rounded" && g.roundRect) g.roundRect(x, y, w, h, Math.min(w, h) * 0.28);
  else g.rect(x, y, w, h);
  g.fill(); g.stroke();
}
function zoneEvents() {
  const c = $("#zoneCanvas");
  const pos = e => { const b = c.getBoundingClientRect(); return [(e.clientX - b.left) / b.width, (e.clientY - b.top) / b.height]; };
  c.addEventListener("pointerdown", e => { e.preventDefault(); cancelAnimationFrame(Z.raf); $("#zoneVideo").pause(); Z.drag = pos(e); });
  window.addEventListener("pointermove", e => {
    if (!Z.drag) return;
    const [x, y] = pos(e), [x0, y0] = Z.drag;
    Z.rect = [Math.max(0, Math.min(x, x0)), Math.max(0, Math.min(y, y0)), Math.min(1, Math.abs(x - x0)), Math.min(1, Math.abs(y - y0))];
    drawZone();
  });
  window.addEventListener("pointerup", () => { Z.drag = null; });
  $("#zoneScrub").addEventListener("input", e => { $("#zoneVideo").currentTime = +e.target.value; });
  $("#zoneShape").addEventListener("change", () => drawZone());
  window.addEventListener("resize", () => !$("#zoneModal").classList.contains("hidden") && fitCanvas());
  $("#zoneSave").addEventListener("click", async () => {
    if (!Z.rect || Z.rect[2] < 0.01) return toast("Dessine d'abord un rectangle sur la vidéo", true);
    const v = $("#zoneVideo");
    try {
      const r = await api("POST", `/api/projects/${P.id}/clips/${Z.cid}/zone`, {
        t: v.currentTime, rect: Z.rect, shape: $("#zoneShape").value, blend: $("#zoneBlend").value,
        feather: +$("#zoneFeather").value, opacity: +$("#zoneOpacity").value, shrink: +$("#zoneShrink").value,
      });
      const done = await pollJob(r.job, (p, m) => setProg($("#zoneProg"), p, m || "Suivi…"));
      if (done.result && done.result.auto_failed) toast("Contour non détecté : forme arrondie utilisée. Essaie un rectangle un peu plus serré autour du verre.", true);
      setProg($("#zoneProg"), 1, "Zone suivie ✓");
      Z.track = await api("GET", `/api/projects/${P.id}/clips/${Z.cid}/zone`);
      $("#zonePreview").disabled = false; $("#zoneDelete").classList.remove("hidden");
      setProject(await api("GET", `/api/projects/${P.id}`));
      closeZone();
      const first = P.shots.findIndex(sh => (sh.resolved || {}).clip_id === Z.cid);
      if (first >= 0) { selectShot(first, false); $(`#shot${first}`)?.scrollIntoView({ behavior: "smooth", block: "center" }); }
      toast("Zone enregistrée ✓ Clique maintenant sur « Importer des vidéos pour la zone » dans le plan.");
    } catch (e) { toast(e.message, true); }
  });
  $("#zonePreview").addEventListener("click", previewZone);
  $("#zoneDelete").addEventListener("click", async () => {
    setProject(await api("DELETE", `/api/projects/${P.id}/clips/${Z.cid}/zone`)); Z.rect = null; Z.track = null; drawZone(); closeZone();
  });
}
function previewZone() {
  if (!Z.track) return;
  const v = $("#zoneVideo");
  v.currentTime = 0; v.play();
  const loop = () => {
    const t = Z.track, i = Math.min(t.boxes.length - 1, Math.round(v.currentTime * t.fps));
    const [cx, cy, w, h] = t.boxes[i];
    drawZone([cx - w / 2, cy - h / 2, w, h]);
    $("#zoneScrub").value = v.currentTime;
    if (!v.paused) Z.raf = requestAnimationFrame(loop);
  };
  Z.raf = requestAnimationFrame(loop);
}

let rendering = false;
async function doRender(quiet, showTab = "compare") {
  if (rendering) return;
  const empty = P.shots.filter(s => shotState(s) === "empty").length;
  if (!quiet && empty && !confirm(`${empty} plan(s) sont encore vides : ils apparaîtront comme des cases grises numérotées. Continuer ?`)) return;
  rendering = true;
  const b = $("#renderBtn"); b.disabled = true;
  $("#staleBanner").classList.add("hidden");
  busy.show("Création de ta vidéo…");
  try {
    const r = await api("POST", `/api/projects/${P.id}/render`);
    await pollJob(r.job, (p, m) => { busy.prog(p, m); setProg($("#renderProg"), p, `${m || ""} ${Math.round(p * 100)} %`); });
    P = await api("GET", `/api/projects/${P.id}`); renderAll();
    setProg($("#renderProg"), 1, "Vidéo prête ✓");
    busy.hide();
    setTab(showTab, true);
    toast("Ta vidéo est à jour ✓");
  } catch (e) { busy.hide(); toast(e.message, true); $("#renderProg").classList.add("hidden"); }
  b.disabled = false; rendering = false;
}
function updateStale() {
  const stale = P && P.render && (P.render.rev ?? -1) !== (P.rev ?? 0) && !rendering;
  $("#staleBanner").classList.toggle("hidden", !stale || !(tab === "render"));
  const cs = $("#cmpStale"); if (cs) cs.classList.toggle("hidden", !stale);
}

function updateFrameFloat(i) {
  const b = $("#frameFloat");
  const ok = i >= 0 && tab !== "guide" && ((P.shots[i].resolved || {}).overlay || {}).clip_id;
  b.classList.toggle("hidden", !ok);
  if (ok) { b.dataset.i = i; b.textContent = `✥ Déplacer / zoomer l'image dans le masque (plan ${i + 1})`; }
}

// ------------------------------------------------------------------ choisir le passage en grand
// Grande vidéo + bande d'images de toute la vidéo avec un cadre = le passage utilisé par le plan.
const PM = { i: -1, off: 0, need: 1, total: 1, speed: 1, drag: null, playing: false };
function openPass(i) {
  const sh = P.shots[i], slot = sh.slot || {}, c = P.clips[slot.clip_id];
  if (!c) return;
  Object.assign(PM, { i, off: +slot.offset || 0, speed: +(slot.speed || 1), total: Math.max(0.1, +c.duration || 0.1), playing: false });
  PM.need = Math.min(PM.total, sh.duration * PM.speed);
  $("#pmShot").textContent = i + 1;
  $("#pmTotal").textContent = f2(PM.total) + " s";
  $("#pmSegLabel").textContent = `Plan ${i + 1}`;
  $("#pmStrip").src = `/api/projects/${P.id}/clips/${c.id}/strip`;
  const v = $("#pmVid");
  v.pause(); v.src = clipSrc(c);
  v.addEventListener("loadedmetadata", () => { v.currentTime = PM.off; }, { once: true });
  $("#passModal").classList.remove("hidden");
  pmPlace();
}
function pmPlace() {
  const s = $("#pmSeg");
  s.style.left = (PM.off / PM.total * 100) + "%";
  s.style.width = (Math.min(PM.need, PM.total - PM.off) / PM.total * 100) + "%";
  $("#pmInfo").textContent = `début ${f2(PM.off)} s → ${f2(PM.off + PM.need)} s`;
}
function pmSeek(t) { const v = $("#pmVid"); if (v.readyState >= 1) v.currentTime = t; }
function pmClose() { const v = $("#pmVid"); v.pause(); PM.playing = false; $("#passModal").classList.add("hidden"); }
function passEvents() {
  const bar = $("#pmBar"), v = $("#pmVid"), head = $("#pmHead");
  const clamp = t => Math.min(Math.max(0, PM.total - PM.need), Math.max(0, t));
  const tAt = e => { const r = bar.getBoundingClientRect(); return Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * PM.total; };
  bar.style.touchAction = "none";
  bar.addEventListener("pointerdown", e => {
    e.preventDefault(); bar.setPointerCapture(e.pointerId);
    v.pause(); PM.playing = false;
    const t = tAt(e);
    PM.drag = t >= PM.off && t <= PM.off + PM.need ? t - PM.off : 0;
    PM.off = clamp(t - PM.drag); pmPlace(); pmSeek(PM.off);
  });
  bar.addEventListener("pointermove", e => { if (PM.drag !== null) { PM.off = clamp(tAt(e) - PM.drag); pmPlace(); pmSeek(PM.off); } });
  const end = () => { PM.drag = null; };
  bar.addEventListener("pointerup", end);
  bar.addEventListener("pointercancel", end);
  $$("[data-pmstep]").forEach(b => b.addEventListener("click", () => { PM.off = clamp(PM.off + +b.dataset.pmstep); pmPlace(); pmSeek(PM.off); }));
  const play = () => {
    if (PM.playing) { v.pause(); PM.playing = false; return; }
    v.currentTime = PM.off; v.playbackRate = PM.speed; v.play(); PM.playing = true;
  };
  $("#pmPlay").addEventListener("click", play);
  v.addEventListener("click", play);
  v.addEventListener("timeupdate", () => {
    head.style.left = (v.currentTime / PM.total * 100) + "%";
    if (PM.playing && v.currentTime >= PM.off + PM.need) { v.pause(); PM.playing = false; }
  });
  $("#pmClose").addEventListener("click", pmClose);
  $("#pmSave").addEventListener("click", () => { const i = PM.i, off = +PM.off.toFixed(2); pmClose(); patchShot(i, { offset: off }, true); });
}

// ------------------------------------------------------------------ cadrage de la vidéo dans la zone
const FM = { i: -1, ov: null, track: null, mask: null, zone: null, dur: 0, mainT: 0, playing: false, raf: 0, drag: null, view: null, lens: null, crop: null };

async function openFrame(i) {
  const sh = P.shots[i], r = sh.resolved || {}, main = P.clips[r.clip_id], rov = r.overlay || {};
  if (!main || !main.zone || !rov.clip_id) return toast("Choisis d'abord une vidéo pour la zone", true);
  const ins = P.clips[rov.clip_id];
  Object.assign(FM, {
    i, zone: main.zone, dur: sh.duration * (+(r.speed || 1)), mainT: +(r.offset || 0), playing: false,
    ov: { clip_id: rov.clip_id, offset: +(rov.offset || 0), x: rov.x ?? 0.5, y: rov.y ?? 0.5, zoom: rov.zoom ?? 1 },
  });
  $("#fmShot").textContent = i + 1;
  $("#fmZoom").value = FM.ov.zoom; $("#fmZoomV").textContent = "×" + (+FM.ov.zoom).toFixed(1);
  $("#fmOff").max = Math.max(0, ins.duration - FM.dur).toFixed(2); $("#fmOff").value = FM.ov.offset;
  $("#fmOffV").textContent = FM.ov.offset.toFixed(1) + " s";
  $("#frameModal").classList.remove("hidden");
  FM.track = await api("GET", `/api/projects/${P.id}/clips/${main.id}/zone`);
  FM.mask = null;
  if (main.zone.mask) { FM.mask = new Image(); FM.mask.onload = fmDraw; FM.mask.src = file(main.zone.mask) + "?v=" + Date.now(); }
  FM.mainId = main.id; FM.insId = ins.id;
  FM.imgMain = fmImage(main.id, FM.mainT, 1280);
  FM.imgIns = fmImage(ins.id, FM.ov.offset, 1280);
  // vidéos (copies lisibles par le navigateur) seulement pour « Voir le passage »
  const vm = $("#fmMain"), vi = $("#fmIns");
  vm.src = clipSrc(main); vi.src = clipSrc(ins);
}
function fmImage(cid, t, w) {
  const im = new Image();
  im.onload = fmDraw;
  im.src = `/api/projects/${P.id}/clips/${cid}/frame?t=${(+t).toFixed(2)}&w=${w}`;
  return im;
}
let fmOffTimer;
function fmClose() { FM.playing = false; cancelAnimationFrame(FM.raf); $("#fmMain").pause(); $("#fmIns").pause(); $("#frameModal").classList.add("hidden"); }

function fmDraw() {
  const c = $("#fmCanvas"), g = c.getContext("2d");
  const live = FM.playing && $("#fmMain").readyState >= 2 && $("#fmIns").readyState >= 2;
  const vm = live ? $("#fmMain") : FM.imgMain, vi = live ? $("#fmIns") : FM.imgIns;
  const dim = el => el.tagName === "VIDEO" ? [el.videoWidth, el.videoHeight] : [el.naturalWidth, el.naturalHeight];
  if (!FM.track || !vm || !vi || !dim(vm)[0] || !dim(vi)[0]) return;
  const [MW, MH] = dim(vm), t = FM.track;
  const tMain = live ? vm.currentTime : FM.mainT;
  const k = Math.max(0, Math.min(t.boxes.length - 1, Math.round(tMain * t.fps)));
  const [cx, cy, bw, bh] = t.boxes[k];
  // zone de la forme (verre) en pixels de la vidéo principale
  let lx = (cx - bw / 2) * MW, ly = (cy - bh / 2) * MH, lw = bw * MW, lh = bh * MH;
  const mb = FM.zone.shape === "auto" && FM.zone.mask_box;
  if (mb) { lx += mb[0] * lw; ly += mb[1] * lh; lw *= mb[2]; lh *= mb[3]; }
  // vue : autour des lunettes, en grand
  const vw = Math.min(MW, lw * 2.4), vh = Math.min(MH, Math.max(lh * 3, vw * c.height / c.width));
  const vx = Math.max(0, Math.min(MW - vw, lx + lw / 2 - vw / 2)), vy = Math.max(0, Math.min(MH - vh, ly + lh / 2 - vh / 2));
  const s = Math.min(c.width / vw, c.height / vh);
  const ox = (c.width - vw * s) / 2, oy = (c.height - vh * s) / 2;
  g.fillStyle = "#000"; g.fillRect(0, 0, c.width, c.height);
  g.drawImage(vm, vx, vy, vw, vh, ox, oy, vw * s, vh * s);
  const L = { x: ox + (lx - vx) * s, y: oy + (ly - vy) * s, w: lw * s, h: lh * s };
  // partie de la vidéo incrustée affichée (même calcul que le rendu)
  const [IW, IH] = dim(vi), a = L.w / L.h;
  let cw, ch;
  if (IW / IH > a) { ch = IH; cw = IH * a; } else { cw = IW; ch = IW / a; }
  const z = fmClampZoom(+FM.ov.zoom); cw /= z; ch /= z;
  // même calcul que le rendu : sous ×1, la vidéo entière est visible et se déplace dans le verre
  const clampC = (v, size, full) => { const lo = Math.min(size / 2, full - size / 2), hi = Math.max(size / 2, full - size / 2); return Math.min(Math.max(v, lo), hi); };
  const ccx = clampC(FM.ov.x * IW, cw, IW), ccy = clampC(FM.ov.y * IH, ch, IH);
  FM.lens = L; FM.crop = { cw, ch, IW, IH, ccx, ccy };
  const off = document.createElement("canvas"); off.width = Math.max(1, L.w); off.height = Math.max(1, L.h);
  const og = off.getContext("2d");
  if (z < 1) { // fond flou (comme le rendu), puis la vidéo entière par-dessus
    og.filter = "blur(6px) brightness(0.65)";
    const sc = Math.max(off.width / IW, off.height / IH);
    og.drawImage(vi, (off.width - IW * sc) / 2, (off.height - IH * sc) / 2, IW * sc, IH * sc);
    og.filter = "none";
  }
  og.drawImage(vi, ccx - cw / 2, ccy - ch / 2, cw, ch, 0, 0, off.width, off.height);
  og.globalCompositeOperation = "destination-in";
  if (mb && FM.mask && FM.mask.complete) og.drawImage(FM.mask, 0, 0, off.width, off.height);
  else { og.beginPath(); if (FM.zone.shape === "ellipse") og.ellipse(off.width / 2, off.height / 2, off.width / 2, off.height / 2, 0, 0, Math.PI * 2);
    else if (FM.zone.shape === "rounded" && og.roundRect) og.roundRect(0, 0, off.width, off.height, Math.min(off.width, off.height) * 0.28);
    else og.rect(0, 0, off.width, off.height); og.fill(); }
  if (FM.drag) { // pendant le déplacement : on voit toute la vidéo en transparence
    g.globalAlpha = 0.35;
    const sc = L.w / cw;
    g.drawImage(vi, L.x - (ccx - cw / 2) * sc, L.y - (ccy - ch / 2) * sc, IW * sc, IH * sc);
    g.globalAlpha = 1;
  }
  g.drawImage(off, L.x, L.y);
}

const fmClampZoom = z => Math.min(4, Math.max(0.4, z || 1));
function fmSetZoom(z) {
  FM.ov.zoom = fmClampZoom(z);
  $("#fmZoom").value = FM.ov.zoom; $("#fmZoomV").textContent = "×" + FM.ov.zoom.toFixed(1); fmDraw();
}

function frameEvents() {
  const c = $("#fmCanvas");
  c.style.touchAction = "none"; // les doigts déplacent / zooment l'image au lieu de faire défiler la page
  const touches = new Map(); // doigts posés, pour le zoom à deux doigts
  const spread = () => { const [a, b] = [...touches.values()]; return Math.hypot(a.x - b.x, a.y - b.y); };
  c.addEventListener("pointerdown", e => {
    e.preventDefault();
    touches.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (touches.size === 2) { FM.drag = null; FM.pinch = { d: spread(), z: FM.ov.zoom }; fmDraw(); return; }
    FM.drag = { x: e.clientX, y: e.clientY, ox: FM.ov.x, oy: FM.ov.y }; fmDraw();
  });
  window.addEventListener("pointermove", e => {
    if (touches.has(e.pointerId)) touches.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (FM.pinch && touches.size === 2) { fmSetZoom(FM.pinch.z * spread() / Math.max(1, FM.pinch.d)); return; }
    if (!FM.drag || !FM.crop || !FM.lens) return;
    const r = c.getBoundingClientRect(), ratio = c.width / r.width;
    const per = FM.crop.cw / FM.lens.w; // pixels de la vidéo incrustée par pixel d'écran
    FM.ov.x = Math.min(1, Math.max(0, FM.drag.ox - (e.clientX - FM.drag.x) * ratio * per / FM.crop.IW));
    FM.ov.y = Math.min(1, Math.max(0, FM.drag.oy - (e.clientY - FM.drag.y) * ratio * per / FM.crop.IH));
    fmDraw();
  });
  const up = e => {
    touches.delete(e.pointerId);
    if (touches.size < 2) FM.pinch = null;
    if (FM.drag) { FM.drag = null; fmDraw(); }
  };
  window.addEventListener("pointerup", up);
  window.addEventListener("pointercancel", up);
  $("#fmZoomIn").addEventListener("click", () => fmSetZoom(FM.ov.zoom * 1.15));
  $("#fmZoomOut").addEventListener("click", () => fmSetZoom(FM.ov.zoom / 1.15));
  c.addEventListener("wheel", e => {
    e.preventDefault();
    fmSetZoom(FM.ov.zoom * (e.deltaY < 0 ? 1.08 : 1 / 1.08));
  }, { passive: false });
  $("#fmZoom").addEventListener("input", e => fmSetZoom(+e.target.value));
  $("#fmOff").addEventListener("input", e => {
    FM.ov.offset = +e.target.value; $("#fmOffV").textContent = FM.ov.offset.toFixed(1) + " s";
    clearTimeout(fmOffTimer); fmOffTimer = setTimeout(() => { FM.imgIns = fmImage(FM.insId, FM.ov.offset, 1280); }, 120);
  });
  $("#fmCenter").addEventListener("click", () => { FM.ov.x = 0.5; FM.ov.y = 0.5; FM.ov.zoom = 1; $("#fmZoom").value = 1; $("#fmZoomV").textContent = "×1.0"; fmDraw(); });
  $("#fmClose").addEventListener("click", fmClose);
  $("#fmPlay").addEventListener("click", () => {
    const vm = $("#fmMain"), vi = $("#fmIns");
    if (FM.playing) { FM.playing = false; vm.pause(); vi.pause(); fmDraw(); return; }
    vm.currentTime = FM.mainT; vi.currentTime = FM.ov.offset;
    FM.playing = true; vm.play(); vi.play();
    const loop = () => {
      fmDraw();
      if (vi.currentTime >= FM.ov.offset + FM.dur || !FM.playing) {
        FM.playing = false; vm.pause(); vi.pause(); fmDraw(); return;
      }
      FM.raf = requestAnimationFrame(loop);
    };
    FM.raf = requestAnimationFrame(loop);
  });
  $("#fmSave").addEventListener("click", async () => {
    const i = FM.i, ov = { ...FM.ov };
    fmClose();
    await patchShot(i, { overlay: ov }, true);
    const t0 = P.shots[i].start;
    await doRender(true, "render");
    const v = $("#player"); v.addEventListener("loadedmetadata", () => { v.currentTime = t0 + 0.05; }, { once: true });
    if (v.readyState >= 1) v.currentTime = t0 + 0.05;
  });
}

// ------------------------------------------------------------------ actions globales
function bind() {
  $("#refInput").addEventListener("change", e => createProject(e.target.files[0]));
  dropZone($("#refDrop"), fs => createProject(fs[0]));
  $("#clipInput").addEventListener("change", e => { uploadClips([...e.target.files]); e.target.value = ""; });
  dropZone($("#clipDrop"), fs => uploadClips(fs));
  $$("#playerTabs button").forEach(b => b.addEventListener("click", () => setTab(b.dataset.tab)));
  const v = $("#player");
  v.addEventListener("timeupdate", () => {
    updatePlayhead();
    if (!P) return;
    const i = P.shots.findIndex(s => v.currentTime >= s.start && v.currentTime < s.end);
    updateFrameFloat(i);
    if (i >= 0 && i !== selShot) {
      selShot = i;
      $$(".seg").forEach(el => el.classList.toggle("sel", +el.dataset.i === i));
      $$(".shot").forEach(el => el.classList.toggle("sel", +el.dataset.i === i));
    }
  });
  $("#timeline").addEventListener("click", e => {
    const b = $("#timeline").getBoundingClientRect();
    const t = (e.clientX - b.left) / b.width * P.meta.duration;
    if (tab === "compare") { $("#cmpMine").currentTime = t; $("#cmpRef").currentTime = t; }
    else { if (!v.src) setTab("ref"); v.currentTime = t; }
    const i = P.shots.findIndex(s => t >= s.start && t < s.end);
    if (i >= 0) { selectShot(i, false); $(`#shot${i}`)?.scrollIntoView({ behavior: "smooth", block: "center" }); }
  });
  $("#projName").addEventListener("change", e => patchProject({ name: e.target.value }));
  $("#musicCutBtn").addEventListener("click", async () => {
    if (!confirm("Refaire toutes les coupes sur la musique ? (tes clips restent placés au même moment)")) return;
    try { setProject(await api("POST", `/api/projects/${P.id}/cut_music`, (v => v === "auto" ? { auto: true } : v[0] === "p" ? { per: +v.slice(1) } : { every: +v.slice(1) })($("#musicEvery").value))); toast(`Découpé sur la musique : ${P.shots.length} plans`); }
    catch (e) { toast(e.message, true); }
  });
  $("#splitBtn").addEventListener("click", async () => {
    if (tab !== "ref") setTab("ref");
    try { setProject(await api("POST", `/api/projects/${P.id}/split`, { time: v.currentTime })); toast(`Coupe ajoutée à ${f2(v.currentTime)} s`); }
    catch (e) { toast(e.message, true); }
  });
  $("#sens").addEventListener("input", e => $("#sensVal").textContent = (+e.target.value).toFixed(1));
  $("#reanalyzeBtn").addEventListener("click", async () => {
    busy.show("Nouvelle analyse…");
    try {
      const r = await api("POST", `/api/projects/${P.id}/reanalyze`, { sensitivity: +$("#sens").value });
      await pollJob(r.job, (p, m) => busy.prog(p, m)); busy.hide(); openProject(P.id);
    } catch (e) { busy.hide(); toast(e.message, true); }
  });
  $("#audioSel").addEventListener("change", e => patchProject({ audio: e.target.value }));
  $("#formatSel").addEventListener("change", e => patchProject({ format: e.target.value }));
  $("#audioOffset").addEventListener("change", e => patchProject({ audio_offset: +e.target.value }));
  $("#lookStrength").addEventListener("input", e => $("#lookVal").textContent = Math.round(e.target.value * 100) + "%");
  $("#lookStrength").addEventListener("change", e => patchProject({ look_strength: +e.target.value }));
  $("#audioInput").addEventListener("change", async e => {
    const fd = new FormData(); fd.append("audio", e.target.files[0]);
    try { setProject(await upload(`/api/projects/${P.id}/audio`, fd)); toast("Musique ajoutée"); } catch (er) { toast(er.message, true); }
  });
  $("#renderBtn").addEventListener("click", () => doRender(false));
  $("#staleBtn").addEventListener("click", () => doRender(true));
  $("#guideBtn").addEventListener("click", async () => {
    const b = $("#guideBtn"); b.disabled = true;
    try {
      const r = await api("POST", `/api/projects/${P.id}/guide`);
      await pollJob(r.job, (p, m) => setProg($("#renderProg"), p, `Vidéo modèle ${Math.round(p * 100)} %`));
      P = await api("GET", `/api/projects/${P.id}`); renderAll(); $("#renderProg").classList.add("hidden");
      setTab("guide", true);
    } catch (e) { toast(e.message, true); }
    b.disabled = false;
  });
  zoneEvents();
  frameEvents();
  passEvents();
  $("#frameFloat").addEventListener("click", () => { $("#player").pause(); openFrame(+$("#frameFloat").dataset.i); });
  // synchro de la comparaison : « Mon rendu » pilote l'original
  const ca = $("#cmpRef"), cb = $("#cmpMine");
  cb.addEventListener("play", () => { ca.currentTime = cb.currentTime; ca.play(); });
  cb.addEventListener("pause", () => ca.pause());
  cb.addEventListener("seeking", () => { ca.currentTime = cb.currentTime; });
  cb.addEventListener("ratechange", () => { ca.playbackRate = cb.playbackRate; });
  cb.addEventListener("timeupdate", () => {
    updatePlayhead();
    if (!cb.paused && Math.abs(ca.currentTime - cb.currentTime) > 0.12) ca.currentTime = cb.currentTime;
  });
  $("#phoneBtn").addEventListener("click", openPhone);
  $("#phoneClose").addEventListener("click", () => $("#phoneModal").classList.add("hidden"));
  $("#updateBtn").addEventListener("click", updateApp);
  $("#undoBtn").addEventListener("click", undoLast);
  document.addEventListener("keydown", e => {
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === "z" && !e.target.closest("input, textarea, select")) {
      e.preventDefault(); undoLast();
    }
  });
  $("#quitBtn").addEventListener("click", async () => {
    if (!confirm("Arrêter ReelCopy ? (tes projets sont enregistrés)")) return;
    try { await api("POST", "/api/shutdown"); } catch (e) { }
    document.body.innerHTML = `<div class="hero"><h1>ReelCopy est arrêté</h1><p>Tu peux fermer cet onglet. Pour le relancer : double-clic sur l'icône ReelCopy.</p></div>`;
  });
}

async function openPhone() {
  $("#phoneModal").classList.remove("hidden");
  $("#phoneBody").innerHTML = `<p class="muted">Chargement…</p>`;
  try {
    const r = await api("GET", "/api/phone");
    $("#phoneBody").innerHTML = r.lan
      ? `<div class="qr">${r.qr}</div>
         <p>1. Mets ton téléphone sur le <b>même Wi-Fi</b> que cet ordinateur.<br>
            2. Scanne ce code avec l'appareil photo (ou ouvre <code>${esc(r.url)}</code>).<br>
            3. Pour l'avoir comme une appli : menu du navigateur → <b>« Ajouter à l'écran d'accueil »</b>.</p>
         <p class="muted small">Le code d'accès est dans le lien : ne le partage pas. L'ordinateur doit rester allumé avec ReelCopy lancé.</p>`
      : `<p>L'accès depuis le téléphone est désactivé (lancé avec REELCOPY_LAN=0).</p>`;
  } catch (e) { $("#phoneBody").innerHTML = `<p>${esc(e.message)}</p>`; }
}
async function updateApp() {
  if (!confirm("Récupérer la dernière version de ReelCopy depuis GitHub et redémarrer ?")) return;
  try {
    const r = await api("POST", "/api/update");
    if (!r.changed) return toast("ReelCopy est déjà à jour");
    toast("Mise à jour installée, redémarrage…");
    for (let k = 0; k < 60; k++) {
      await new Promise(res => setTimeout(res, 1000));
      try { await api("GET", "/api/projects"); return location.reload(); } catch (e) { }
    }
  } catch (e) { toast(e.message, true); }
}

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => { });

bind();
const startHash = location.hash, m = startHash.match(/p=([\w-]+)/);
m ? openProject(m[1]).then(() => {
  // raccourcis d'URL : #p=ID&tab=compare  ou  #p=ID&frame=2
  const t = startHash.match(/tab=(\w+)/), f = startHash.match(/frame=(\d+)/);
  if (t) setTab(t[1]);
  if (f) openFrame(+f[1]);
}).catch(goHome) : goHome();
