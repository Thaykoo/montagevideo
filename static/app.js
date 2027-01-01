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
      ${u[c.id] ? `<span class="used">×${u[c.id]}</span>` : ""}
      <img src="${c.thumb ? file(c.thumb) : ""}" alt="">
      <div class="cname">${esc(c.name)}</div>
      <div class="cmeta"><span>${f2(c.duration)} s</span><span>${c.width}×${c.height}</span></div>
      <div class="cacts"><button data-act="del" title="Retirer cette vidéo">✕</button></div>
    </div>`).join("");
  $$(".clip").forEach(el => {
    el.addEventListener("dragstart", e => e.dataTransfer.setData("text/clip", el.dataset.cid));
    el.addEventListener("click", async e => {
      const act = e.target.dataset.act, cid = el.dataset.cid;
      if (!act) return pickClip(cid);
      if (act === "del") {
        if (!confirm("Retirer cette vidéo du projet ?")) return;
        setProject(await api("DELETE", `/api/projects/${P.id}/clips/${cid}`));
      }
    });
  });
}

function clipOptions(selected, emptyLabel = "— choisir une vidéo —") {
  return `<option value="">${emptyLabel}</option>` + Object.values(P.clips).map(c =>
    `<option value="${c.id}" ${c.id === selected ? "selected" : ""}>${esc(c.name)} (${f2(c.duration)} s)</option>`).join("");
}
const TRANS = { cut: "Coupe franche", dissolve: "Fondu enchaîné", flash: "Flash blanc", dip_black: "Flash noir", zoom: "Zoom qui traverse (liaison)" };
const FILTERS = { none: "Aucun filtre", bw: "Noir & blanc", negative: "Négatif", negative_bw: "Négatif N&B" };

// vitesse la plus rapide (au centième) pour que toute la vidéo couvre la durée du plan
const fitSpeed = (clip, sh) => Math.max(0.25, Math.floor((clip.duration / sh.duration) * 100) / 100);

// seuls les effets choisis à la main comptent (rien n'est copié tout seul de la vidéo modèle)
const chosenFx = sh => Object.fromEntries(Object.entries(sh.user_effects || {}).filter(([, v]) => v != null));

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
          <button class="btn small primary" data-pass="${i}">⛶ Agrandir : moment, zoom, position</button></div>
          ${short ? `<div class="warn">⚠ Ta vidéo est trop courte (${f2(clip.duration)} s pour ${f2(need)} s) : la dernière image sera figée.
            <button class="btn small" data-fitspeed="${i}">🐢 Ralentir pour qu'elle suffise (×${fitSpeed(clip, sh)})</button></div>` : ""}
        </div></div>`;
    } else if (r.clip_id && r.auto) {
      slotHtml = `<div class="slot-auto">↪ <b>Suite automatique</b> : ta vidéo du plan ${i} continue ici (de ${f2(r.offset)} s à ${f2(r.offset + need)} s de « ${esc(clip.name)} »).
        ${clip.duration + 0.05 < r.offset + need ? `<div class="warn">⚠ La vidéo est trop courte pour aller jusque-là : prends un clip plus long au plan ${i}.</div>` : ""}
        <div class="mt"><select data-k="clip_id" data-i="${i}">${clipOptions("", "Mettre une autre vidéo à la place…")}</select></div></div>`;
    } else if (sh.kind !== "clip") {
      slotHtml = `<div class="slot-auto">${sh.kind === "black" ? "Écran noir" : "Écran blanc"} : rien à mettre.
        <div class="mt"><select data-k="clip_id" data-i="${i}">${clipOptions("", "Mettre une vidéo quand même…")}</select></div></div>`;
    } else {
      const stb = chosenFx(sh).strobe;
      slotHtml = `<div class="slot-empty">${stb && stb.cutout ? `Glisse ici une vidéo ou photo de <b>toi, de face</b> (buste) : tu seras détouré automatiquement` : `Glisse une vidéo ici`} (${f2(sh.duration)} s)
        <div class="mt"><select data-k="clip_id" data-i="${i}">${clipOptions("")}</select>
        <label class="btn small ghost">Importer…<input type="file" accept="video/*,image/*" hidden data-up="${i}"></label></div></div>`;
    }
    let ovHtml = "";
    const eff = chosenFx(sh);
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
          <div class="field"><label>Filtre</label><select data-k="filter" data-i="${i}">${Object.entries(FILTERS).map(([k, v]) => `<option value="${k}" ${((slot.filter || "auto") === "auto" ? "none" : slot.filter) === k ? "selected" : ""}>${v}</option>`).join("")}</select></div>
          <div class="field"><label>Vitesse</label><select data-k="speed" data-i="${i}">${[...new Set([0.25, 0.5, 0.75, 1, 1.25, 1.5, 2, 3, 4, +(slot.speed || 1)])].sort((a, b) => a - b).map(v => `<option value="${v}" ${(+(slot.speed || 1)) === v ? "selected" : ""}>${v === 1 ? "Normale" : "×" + v}${v < 1 ? " (ralenti)" : ""}</option>`).join("")}</select></div>
          <div class="field"><label>Cadrage</label><select data-k="fit" data-i="${i}"><option value="cover">Remplir l'écran</option><option value="contain" ${slot.fit === "contain" ? "selected" : ""}>Vidéo entière (bandes noires)</option></select></div>
          <div class="field"><label>Transition d'entrée</label><select data-k="transition" data-i="${i}" ${i === 0 ? "disabled" : ""}>${Object.entries(TRANS).map(([k, v]) => `<option value="${k}" ${(sh.user_transition ? sh.transition.type : "cut") === k ? "selected" : ""}>${v}</option>`).join("")}</select></div>
        </div>
        <div class="row gap small">Recadrage <input type="range" data-k="crop_zoom" data-i="${i}" min="1" max="3" step="0.05" value="${slot.crop_zoom || 1}" title="Zoome dans ta vidéo (grossir le sujet, sortir un logo du cadre)">
          ↔ <input type="range" data-k="crop_x" data-i="${i}" min="0" max="1" step="0.05" value="${slot.crop_x ?? 0.5}" title="Gauche / droite">
          ↕ <input type="range" data-k="crop_y" data-i="${i}" min="0" max="1" step="0.05" value="${slot.crop_y ?? 0.5}" title="Haut / bas"></div>
        <div class="row gap wrap small">
          ${sh.kind === "clip" ? `<label class="check" title="La personne du plan est détourée et le décor derrière change en rafale (pour les rafales de son)"><input type="checkbox" data-strobefx data-i="${i}" ${eff.strobe ? "checked" : ""}> ⚡ Fond qui défile en rafale</label>` : ""}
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
  toast("→ placé dans le plan " + (i + 1));
  return patchShot(i, { clip_id: cid, offset: 0 });
}

function bindShots() {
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
      if (cid) return patchShot(i, { clip_id: cid, offset: 0 });
      if (e.dataTransfer.files.length) uploadClips([...e.dataTransfer.files], i);
    });
  });
  $$("[data-seek]").forEach(el => el.addEventListener("click", () => selectShot(+el.dataset.seek, true)));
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
  $$("[data-strobeup]").forEach(inp => inp.addEventListener("change", () => uploadClips([...inp.files], null, +inp.dataset.strobeup)));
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

async function uploadClips(files, shot = null, strobeShot = null) {
  if (!files.length) return;
  const fd = new FormData();
  files.forEach(f => fd.append("clips", f));
  if (strobeShot !== null) fd.append("strobe_shot", strobeShot);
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
  $("#plansBtn").href = `/api/projects/${P.id}/plans.txt`;
  $("#renderResult").classList.toggle("hidden", !P.render);
  if (P.render) $("#dlRender").href = file(P.render.file) + `?dl=${encodeURIComponent((P.name || "video").replace(/[^\w\- ]+/g, "") + ".mp4")}&v=${P.render.at}`;
}
const patchProject = async data => { try { setProject(await api("PATCH", `/api/projects/${P.id}`, data)); } catch (e) { toast(e.message, true); } };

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

// ------------------------------------------------------------------ ta vidéo en grand : moment, zoom, position
// L'aperçu a la forme de la vidéo finale et montre exactement l'image du rendu
// (même calcul que renderer.crop_filter) : on fait glisser pour déplacer, on zoome, on choisit le moment.
const PM = { i: -1, off: 0, need: 1, total: 1, speed: 1, dur: 1, z: 1, x: 0.5, y: 0.5, fit: "cover", vw: 0, vh: 0, drag: null, pts: new Map(), pinch: null, playing: false };
const PM_SPEEDS = [0.25, 0.5, 0.75, 1, 1.25, 1.5, 2, 3, 4];
function outAspect() {
  const f = (P.options || {}).format || "original";
  const m = f.match(/^(\d+):(\d+)$/);
  return m ? +m[1] / +m[2] : P.meta.width / P.meta.height;
}
function openPass(i) {
  const sh = P.shots[i], slot = sh.slot || {}, c = P.clips[slot.clip_id];
  if (!c) return;
  Object.assign(PM, {
    i, off: +slot.offset || 0, speed: +(slot.speed || 1), dur: sh.duration, total: Math.max(0.1, +c.duration || 0.1),
    z: Math.min(4, Math.max(1, +slot.crop_zoom || 1)), x: slot.crop_x ?? 0.5, y: slot.crop_y ?? 0.5,
    fit: slot.fit === "contain" ? "contain" : "cover", vw: 0, vh: 0, playing: false,
  });
  $("#pmShot").textContent = i + 1;
  $("#pmTotal").textContent = f2(PM.total) + " s";
  $("#pmSegLabel").textContent = `Plan ${i + 1}`;
  $("#pmStrip").src = `/api/projects/${P.id}/clips/${c.id}/strip`;
  $("#pmSpeed").innerHTML = [...new Set([...PM_SPEEDS, PM.speed])].sort((a, b) => a - b)
    .map(v => `<option value="${v}" ${v === PM.speed ? "selected" : ""}>${v === 1 ? "Normale" : "×" + v}${v < 1 ? " (ralenti)" : ""}</option>`).join("");
  $("#pmFit").value = PM.fit;
  pmNeed();
  const v = $("#pmVid");
  v.pause(); v.src = clipSrc(c);
  v.addEventListener("loadedmetadata", () => { PM.vw = v.videoWidth; PM.vh = v.videoHeight; v.currentTime = PM.off; pmLayout(); }, { once: true });
  $("#passModal").classList.remove("hidden");
  pmLayout(); pmPlace(); pmZoomUi();
}
function pmNeed() {
  PM.need = Math.min(PM.total, PM.dur * PM.speed);
  PM.off = Math.min(Math.max(0, PM.total - PM.need), Math.max(0, PM.off));
}
function pmLayout() {
  const st = $("#pmStage"), v = $("#pmVid"), a = outAspect();
  const box = st.closest(".modal-box"), pad = box ? parseFloat(getComputedStyle(box).paddingLeft) * 2 : 24;
  const maxW = Math.min((box ? box.clientWidth : window.innerWidth) - pad, window.innerWidth - 40, 520);
  const maxH = Math.max(220, window.innerHeight * 0.5);
  const CW = Math.round(Math.min(maxW, maxH * a)), CH = Math.round(CW / a);
  st.style.width = CW + "px"; st.style.height = CH + "px";
  if (!PM.vw) return;
  const { vw, vh, z, x, y } = PM;
  let w, h, s, ox = 0, oy = 0;
  if (PM.fit === "cover") {
    w = Math.min(vw, vh * a) / z; h = Math.min(vh, vw / a) / z; s = CW / w;
  } else {
    w = vw / z; h = vh / z; s = Math.min(CW / w, CH / h); ox = (CW - w * s) / 2; oy = (CH - h * s) / 2;
  }
  PM.scale = s; PM.win = { w, h };
  // fenêtre visible (bandes noires autour en mode « vidéo entière »)
  st.style.setProperty("--wx", ox + "px"); st.style.setProperty("--wy", oy + "px");
  st.style.setProperty("--ww", w * s + "px"); st.style.setProperty("--wh", h * s + "px");
  v.style.width = vw * s + "px"; v.style.height = vh * s + "px";
  v.style.left = -(vw - w) * x * s + "px"; v.style.top = -(vh - h) * y * s + "px";
}
function pmZoomUi() {
  $("#pmZoom").value = PM.z;
  $("#pmZoomV").textContent = "×" + PM.z.toFixed(1);
}
function pmSetZoom(z) { PM.z = Math.min(4, Math.max(1, z)); pmZoomUi(); pmLayout(); }
function pmPlace() {
  const s = $("#pmSeg");
  s.style.left = (PM.off / PM.total * 100) + "%";
  s.style.width = (Math.min(PM.need, PM.total - PM.off) / PM.total * 100) + "%";
  $("#pmInfo").textContent = `de ${f2(PM.off)} s à ${f2(PM.off + PM.need)} s`;
}
function pmSeek(t) { const v = $("#pmVid"); if (v.readyState >= 1) v.currentTime = t; }
function pmClose() { const v = $("#pmVid"); v.pause(); PM.playing = false; $("#passModal").classList.add("hidden"); }
function passEvents() {
  const bar = $("#pmBar"), v = $("#pmVid"), head = $("#pmHead"), st = $("#pmStage");
  const clamp = t => Math.min(Math.max(0, PM.total - PM.need), Math.max(0, t));
  const tAt = e => { const r = bar.getBoundingClientRect(); return Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * PM.total; };
  const stop = () => { v.pause(); PM.playing = false; };
  // --- moment : le cadre bleu sur la bande d'images
  bar.style.touchAction = "none";
  bar.addEventListener("pointerdown", e => {
    e.preventDefault(); bar.setPointerCapture(e.pointerId); stop();
    const t = tAt(e);
    PM.drag = t >= PM.off && t <= PM.off + PM.need ? t - PM.off : 0;
    PM.off = clamp(t - PM.drag); pmPlace(); pmSeek(PM.off);
  });
  bar.addEventListener("pointermove", e => { if (PM.drag !== null) { PM.off = clamp(tAt(e) - PM.drag); pmPlace(); pmSeek(PM.off); } });
  const end = () => { PM.drag = null; };
  bar.addEventListener("pointerup", end);
  bar.addEventListener("pointercancel", end);
  $$("[data-pmstep]").forEach(b => b.addEventListener("click", () => { stop(); PM.off = clamp(PM.off + +b.dataset.pmstep); pmPlace(); pmSeek(PM.off); }));
  // --- position : faire glisser l'image ; zoom : deux doigts ou molette
  st.addEventListener("pointerdown", e => {
    e.preventDefault(); st.setPointerCapture(e.pointerId);
    PM.pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (PM.pts.size === 2) {
      const [a, b] = [...PM.pts.values()];
      PM.pinch = { d: Math.hypot(a.x - b.x, a.y - b.y) || 1, z: PM.z };
    }
  });
  st.addEventListener("pointermove", e => {
    const p = PM.pts.get(e.pointerId);
    if (!p || !PM.vw) return;
    const dx = e.clientX - p.x, dy = e.clientY - p.y;
    PM.pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (PM.pts.size >= 2 && PM.pinch) {
      const [a, b] = [...PM.pts.values()];
      return pmSetZoom(PM.pinch.z * Math.hypot(a.x - b.x, a.y - b.y) / PM.pinch.d);
    }
    const s = PM.scale, mx = (PM.vw - PM.win.w) * s, my = (PM.vh - PM.win.h) * s;
    if (mx > 0.5) PM.x = Math.min(1, Math.max(0, PM.x - dx / mx));
    if (my > 0.5) PM.y = Math.min(1, Math.max(0, PM.y - dy / my));
    pmLayout();
  });
  const up = e => { PM.pts.delete(e.pointerId); if (PM.pts.size < 2) PM.pinch = null; };
  st.addEventListener("pointerup", up);
  st.addEventListener("pointercancel", up);
  st.addEventListener("wheel", e => { e.preventDefault(); pmSetZoom(PM.z * Math.exp(-e.deltaY * 0.0015)); }, { passive: false });
  $("#pmZoom").addEventListener("input", e => pmSetZoom(+e.target.value));
  $("#pmZoomIn").addEventListener("click", () => pmSetZoom(PM.z + 0.25));
  $("#pmZoomOut").addEventListener("click", () => pmSetZoom(PM.z - 0.25));
  $("#pmCenter").addEventListener("click", () => { PM.x = 0.5; PM.y = 0.5; pmSetZoom(1); });
  $("#pmFit").addEventListener("change", e => { PM.fit = e.target.value; pmLayout(); });
  $("#pmSpeed").addEventListener("change", e => { stop(); PM.speed = +e.target.value; pmNeed(); pmPlace(); pmSeek(PM.off); });
  window.addEventListener("resize", () => { if (!$("#passModal").classList.contains("hidden")) pmLayout(); });
  // --- lecture du passage
  const play = () => {
    if (PM.playing) return stop();
    v.currentTime = PM.off; v.playbackRate = PM.speed; v.play(); PM.playing = true;
  };
  $("#pmPlay").addEventListener("click", play);
  v.addEventListener("timeupdate", () => {
    head.style.left = (v.currentTime / PM.total * 100) + "%";
    if (PM.playing && v.currentTime >= PM.off + PM.need) stop();
  });
  $("#pmClose").addEventListener("click", pmClose);
  $("#pmSave").addEventListener("click", () => {
    const i = PM.i;
    const data = {
      offset: +PM.off.toFixed(2), speed: PM.speed, fit: PM.fit,
      crop_zoom: +PM.z.toFixed(3), crop_x: +PM.x.toFixed(4), crop_y: +PM.y.toFixed(4),
    };
    pmClose(); patchShot(i, data, true);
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
  passEvents();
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
  // raccourci d'URL : #p=ID&tab=compare
  const t = startHash.match(/tab=(\w+)/);
  if (t) setTab(t[1]);
}).catch(goHome) : goHome();
