// Studio de rushes : montage par le texte. Les coupes (silences, tics, répétitions) sont proposées, l'IA donne son
// avis, tu tranches. La lecture « Montage » saute les coupes acceptées : tu entends le résultat avant de le créer.
const $ = (id) => document.getElementById(id);
const pid = decodeURIComponent(location.pathname.split('/')[2]);
const video = $('video');
const echap = (t) => String(t ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const fmt = (t) => { t = Math.max(0, t || 0); const m = Math.floor(t / 60); const s = t - m * 60; return `${m}:${s.toFixed(1).padStart(4, '0')}`; };
async function api(url, options = {}) {
  const r = await fetch(url, options);
  if (r.status === 401) { location.href = '/connexion'; throw new Error('Session expirée'); }
  const rep = r.headers.get('content-type')?.includes('json') ? await r.json() : {};
  if (!r.ok) throw new Error(rep.erreur || rep.detail || `Erreur ${r.status}`);
  return rep;
}
const ETATS_ANNULABLES = ['attente', 'telechargement', 'transcription', 'traduction', 'selection', 'musique', 'conversion', 'coupes', 'montage'];
document.getElementById('annuler-preparation').addEventListener('click', async (e) => {
  e.target.disabled = true;
  try { await api(`/api/projets/${pid}/annuler`, { method: 'POST' }); } catch (err) { alert(err.message); }
  e.target.disabled = false; montageLance = false; charger();
});
const json = (method, corps) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(corps) });
let minuterieToast = null;
function toast(texte, action = null, fn = null, duree = 7000) {
  $('toast-texte').textContent = texte;
  const b = $('toast-action'); b.hidden = !action; b.textContent = action || '';
  b.onclick = () => { $('toast').hidden = true; if (fn) fn(); };
  $('toast').hidden = false; clearTimeout(minuterieToast);
  minuterieToast = setTimeout(() => { $('toast').hidden = true; }, duree);
}

let S = null;          // état du studio (réponse de /api/projets/{pid}/studio)
let mots = [];
let ecoute = 'montage';
let filtre = 'tout';
let montageLance = false;

// ---------------------------------------------------------------- même calcul que studio.py
function decision(c) {
  if (c.choix === 'couper' || c.choix === 'garder') return c.choix;
  if (c.type === 'silence' && c.musique) return 'garder';
  if (c.ia === 'couper' || c.ia === 'garder') return c.ia;
  if (c.type === 'tic') return c.pur ? 'couper' : 'garder';
  return 'couper';
}
const profil = () => S.profils[S.studio.profil] || S.profils.dynamique;
const proposee = (c) => c.type !== 'silence' || c.duree >= profil().seuil || c.choix === 'couper';
function plage(c) {
  const m = profil().marge;
  let a, b;
  if (c.type === 'silence') {
    a = c.debut + (c.avant !== null && c.avant !== undefined ? m : 0);
    b = c.fin - (c.apres !== null && c.apres !== undefined ? m : 0);
  } else {
    a = mots[c.i].debut; b = mots[c.j].fin;
    if (c.i > 0) a = Math.min(a, Math.max(mots[c.i - 1].fin + m, a - 0.25));
    if (c.j + 1 < mots.length) b = Math.max(b, Math.min(mots[c.j + 1].debut - m, b + 0.25));
  }
  return b - a >= 0.05 ? [a, b] : null;
}
function retraits() {
  const r = [];
  for (const c of S.studio.coupes) if (proposee(c) && decision(c) === 'couper') { const x = plage(c); if (x) r.push(x); }
  r.sort((x, y) => x[0] - y[0]);
  const f = [];
  for (const [a, b] of r) { if (f.length && a <= f[f.length - 1][1] + 1e-3) f[f.length - 1][1] = Math.max(f[f.length - 1][1], b); else f.push([a, b]); }
  return f;
}
let cacheRetraits = [];
const recalculer = () => { cacheRetraits = retraits(); };
function versMontage(s) { let u = s; for (const [a, b] of cacheRetraits) { if (s >= b) u -= b - a; else if (s > a) { u -= s - a; break; } else break; } return u; }

// ---------------------------------------------------------------- chargement et attente
async function charger() {
  try { S = await api(`/api/projets/${pid}/studio`); } catch (e) { $('titre').textContent = e.message; return; }
  document.title = `${S.titre} - Studio`;
  $('titre').textContent = S.titre;
  if (S.montage) { $('lien-editeur').hidden = false; $('lien-editeur').href = `/projet/${pid}`; }
  if (S.depuis) {
    $('depuis').hidden = false; $('depuis').href = `/projet/${encodeURIComponent(S.depuis.projet)}#${S.depuis.clip}`;
    $('depuis').textContent = `extrait de « ${S.depuis.titreProjet || 'la vidéo YouTube'} »`;
  }
  if (!['studio', 'a_relire'].includes(S.etat)) {
    $('studio').hidden = true; $('attente').hidden = false;
    $('texte-attente').innerHTML = S.etat === 'erreur'
      ? `<span class="erreur-texte">Erreur : ${echap(S.erreur)}</span><br><a href="/">Retour aux projets pour relancer</a>`
      : S.etat === 'rushes_envoi' ? 'Les rushes n\'ont pas fini d\'être envoyés. Supprime ce projet depuis l\'accueil et recommence l\'envoi.'
      : `${echap(S.etape || S.etat)}${S.avancement ? ' · ' + echap(S.avancement) : ''}`;
    $('annuler-preparation').hidden = !ETATS_ANNULABLES.includes(S.etat);
    $('annuler-preparation').textContent = S.etat === 'montage' ? 'Annuler le montage' : 'Annuler la préparation';
    if (S.etat !== 'erreur' && S.etat !== 'rushes_envoi') setTimeout(charger, 3000);
    return;
  }
  if (montageLance && S.etat === 'a_relire') { location.href = `/projet/${pid}`; return; }
  $('attente').hidden = true; $('studio').hidden = false;
  mots = S.mots;
  if (!video.src) video.src = `/api/projets/${pid}/rushes.mp4`;
  $('cadre-video').classList.toggle('paysage', (S.largeur || 1080) >= (S.hauteur || 1920));
  recalculer();
  afficherTout();
}
function afficherTout() { afficherReglages(); afficherTexte(); afficherFrise(); afficherBilan(); }

// ---------------------------------------------------------------- réglages
function afficherReglages() {
  const st = S.studio;
  for (const [zone, val] of [['choix-profil', st.profil], ['choix-format', st.format]]) {
    for (const b of $(zone).querySelectorAll('button')) b.classList.toggle('actif', b.dataset.val === val);
  }
  const p = profil();
  $('aide-profil').textContent = `Pauses coupées à partir de ${String(p.seuil).replace('.', ',')} s, en gardant ${String(p.marge).replace('.', ',')} s autour des mots.`
    + (S.gemini ? '' : ' Sans clé Gemini, les avis viennent de règles simples.');
  $('zoom-alterne').checked = !!st.zoomAlterne;
  $('aide-monter').textContent = S.montage
    ? 'Refaire le montage recale les sous-titres, plans et stickers déjà réglés dans l\'éditeur.'
    : 'Le montage devient la vidéo du projet ; tu passes ensuite à l\'éditeur (sous-titres, ambiance, Postiz).';
}
function afficherBilan() {
  const coupees = S.studio.coupes.filter((c) => proposee(c) && decision(c) === 'couper');
  const enleve = cacheRetraits.reduce((s, [a, b]) => s + b - a, 0);
  const par = (t) => coupees.filter((c) => c.type === t).length;
  $('bilan').innerHTML = `<b>${fmt(S.duree)} → ${fmt(S.duree - enleve)}</b> (${Math.round(enleve)} s en moins)<br>
    <span class="meta">${coupees.length} coupe${coupees.length > 1 ? 's' : ''} : ${par('silence')} silence${par('silence') > 1 ? 's' : ''},
    ${par('tic')} tic${par('tic') > 1 ? 's' : ''}, ${par('repetition')} répétition${par('repetition') > 1 ? 's' : ''}, ${par('manuel')} à la main</span>`;
}
let minuterieSauver = null, choixEnAttente = {}, autresEnAttente = {};
function sauver(modifs = {}, choix = {}) {
  Object.assign(autresEnAttente, modifs); Object.assign(choixEnAttente, choix);
  $('sauvegarde').textContent = 'Modifications...';
  clearTimeout(minuterieSauver);
  minuterieSauver = setTimeout(envoyer, 500);
}
async function envoyer() {
  clearTimeout(minuterieSauver);
  const corps = { ...autresEnAttente, choix: choixEnAttente };
  autresEnAttente = {}; choixEnAttente = {};
  try {
    const rep = await api(`/api/projets/${pid}/studio`, json('PUT', corps));
    if (corps.manuelles || corps.retirer) { S.studio = rep.studio; recalculer(); afficherTout(); }
    $('sauvegarde').textContent = 'Enregistré';
  } catch (e) { $('sauvegarde').textContent = 'Échec de l\'enregistrement : ' + e.message; }
}
function brancherChoix(zone, action) {
  $(zone).addEventListener('click', (e) => { const b = e.target.closest('button'); if (b) action(b.dataset.val); });
}
brancherChoix('choix-profil', (v) => { S.studio.profil = v; sauver({ profil: v }); recalculer(); afficherTout(); });
brancherChoix('choix-format', (v) => { S.studio.format = v; sauver({ format: v }); afficherReglages(); });
brancherChoix('choix-ecoute', (v) => {
  ecoute = v;
  for (const b of $('choix-ecoute').querySelectorAll('button')) b.classList.toggle('actif', b.dataset.val === v);
});
$('zoom-alterne').addEventListener('change', (e) => { S.studio.zoomAlterne = e.target.checked; sauver({ zoomAlterne: e.target.checked }); });
$('tout-ia').addEventListener('click', () => {
  const avant = {};
  for (const c of S.studio.coupes) if (c.type !== 'manuel' && c.choix) { avant[c.id] = c.choix; c.choix = null; }
  const ids = Object.keys(avant);
  if (!ids.length) { toast('Toutes les coupes suivent déjà l\'avis de l\'IA.'); return; }
  sauver({}, Object.fromEntries(ids.map((id) => [id, null])));
  recalculer(); afficherTout();
  toast(`${ids.length} choix remis à l'avis de l'IA.`, 'Annuler', () => {
    for (const c of S.studio.coupes) if (avant[c.id]) c.choix = avant[c.id];
    sauver({}, avant); recalculer(); afficherTout();
  });
});
$('monter').addEventListener('click', async () => {
  $('erreur').hidden = true; $('monter').disabled = true;
  await envoyer();
  try {
    await api(`/api/projets/${pid}/studio/monter`, { method: 'POST' });
    montageLance = true;
    video.pause();
    charger();
  } catch (e) { $('erreur').textContent = e.message; $('erreur').hidden = false; }
  $('monter').disabled = false;
});

// ---------------------------------------------------------------- le texte, avec ses marques
const LIBELLES = { silence: 'Silences', tic: 'Tics', repetition: 'Répétitions', manuel: 'À la main' };
function afficherFiltres() {
  const vis = S.studio.coupes.filter(proposee);
  const nb = (t) => vis.filter((c) => c.type === t).length;
  $('filtres').innerHTML = [['tout', `Tout le texte`], ['coupes', `Seulement autour des coupes (${vis.length})`]]
    .map(([v, t]) => `<button class="${filtre === v ? 'actif' : ''}" data-filtre="${v}">${t}</button>`).join('')
    + `<span class="meta">${Object.keys(LIBELLES).map((t) => `${LIBELLES[t]} ${nb(t)}`).join(' · ')}</span>`;
}
$('filtres').addEventListener('click', (e) => { const b = e.target.closest('[data-filtre]'); if (b) { filtre = b.dataset.filtre; afficherTexte(); } });
function classe(c) {
  const d = decision(c);
  return `${d === 'couper' ? 'coupe' : 'garde'}${c.musique ? ' musique' : ''}${c.choix ? ' choisi' : ''}`;
}
function infobulle(c) {
  const qui = c.choix ? 'ton choix' : c.type === 'silence' && c.musique ? 'musique dessous : gardé par défaut' : c.ia ? 'avis de l\'IA' : 'règle automatique';
  return `${decision(c) === 'couper' ? 'Coupé' : 'Gardé'} (${qui})${c.raison ? ' : ' + c.raison : ''} · clic pour changer`;
}
function afficherTexte() {
  afficherFiltres();
  const coupes = S.studio.coupes.filter(proposee);
  const silApres = {}, silAvant = {}, surMots = {};
  for (const c of coupes) {
    if (c.type === 'silence') { if (c.avant === null || c.avant === undefined) (silAvant[c.apres] ||= []).push(c); else (silApres[c.avant] ||= []).push(c); }
    else for (let k = c.i; k <= c.j; k++) surMots[k] = c;
  }
  const proches = new Set();
  if (filtre === 'coupes') {
    for (const c of coupes) {
      const centre = c.type === 'silence' ? (c.avant ?? c.apres) : c.i;
      for (let k = centre - 6; k <= (c.j ?? centre) + 6; k++) proches.add(k);
    }
  }
  const bornes = S.studio.rushes || [];
  let rush = -1, html = '', dernier = -2;
  const chip = (c) => `<span class="marque ${classe(c)}" data-coupe="${c.id}" title="${echap(infobulle(c))}">⏸ ${String(c.duree.toFixed(1)).replace('.', ',')} s${c.musique ? ' ♪' : ''}</span> `;
  for (let i = 0; i < mots.length; i++) {
    const m = mots[i];
    const r = bornes.findIndex((x) => (m.debut + m.fin) / 2 < x.fin);
    if (r !== rush) { rush = r; html += `<div class="sep-rush">Rush ${r + 1} · ${echap(bornes[r] ? bornes[r].nom : '')}</div>`; dernier = -2; }
    if (filtre === 'coupes' && !proches.has(i)) continue;
    if (filtre === 'coupes' && dernier !== i - 1) html += '<span class="ellipse">…</span> ';
    dernier = i;
    for (const c of silAvant[i] || []) html += chip(c);
    const c = surMots[i];
    if (c && c.i === i) {
      html += `<span class="marque mots ${c.type} ${classe(c)}" data-coupe="${c.id}" title="${echap(infobulle(c))}">`
        + mots.slice(c.i, c.j + 1).map((x, k) => `<span class="mot" data-mot="${c.i + k}">${echap(x.mot)}</span>`).join(' ')
        + (c.type === 'manuel' ? '<span class="retirer" data-retirer="' + c.id + '" title="Annuler cette coupe">✕</span>' : '') + '</span> ';
      i = c.j;
      for (const x of silApres[i] || []) html += chip(x);
      continue;
    }
    html += `<span class="mot" data-mot="${i}">${echap(m.mot)}</span> `;
    for (const x of silApres[i] || []) html += chip(x);
  }
  $('texte').innerHTML = html || '<p class="vide">Aucun mot reconnu.</p>';
  motCourant = -1;
}
$('texte').addEventListener('click', (e) => {
  if (!getSelection().isCollapsed) return;
  const ret = e.target.closest('[data-retirer]');
  if (ret) { e.stopPropagation(); sauver({ retirer: [ret.dataset.retirer] }); return; }
  const marque = e.target.closest('[data-coupe]');
  if (marque) {
    const c = S.studio.coupes.find((x) => x.id === marque.dataset.coupe); if (!c) return;
    if (c.type === 'manuel') { allerA(mots[c.i].debut); return; }
    const avant = c.choix;
    c.choix = decision(c) === 'couper' ? 'garder' : 'couper';
    sauver({}, { [c.id]: c.choix });
    recalculer();
    marque.className = marque.className.replace(/\b(coupe|garde|choisi)\b/g, '').trim() + ' ' + classe(c);
    marque.title = infobulle(c);
    afficherFrise(); afficherBilan();
    const t = c.type === 'silence' ? c.debut : mots[c.i].debut;
    if (video.paused) allerA(Math.max(0, t - 1.5));
    void avant;
    return;
  }
  const mot = e.target.closest('[data-mot]');
  if (mot) allerA(mots[Number(mot.dataset.mot)].debut);
});
// Sélection de mots à la souris : « Couper ces mots »
let selectionMots = null;
document.addEventListener('selectionchange', () => {
  const sel = getSelection();
  if (sel.isCollapsed || !$('texte').contains(sel.anchorNode)) { $('couper-selection').hidden = true; selectionMots = null; return; }
  const idx = [...$('texte').querySelectorAll('[data-mot]')].filter((el) => sel.containsNode(el, true)).map((el) => Number(el.dataset.mot));
  if (!idx.length) { $('couper-selection').hidden = true; return; }
  selectionMots = { i: Math.min(...idx), j: Math.max(...idx) };
  const r = sel.getRangeAt(0).getBoundingClientRect();
  const b = $('couper-selection');
  b.hidden = false;
  b.textContent = selectionMots.i === selectionMots.j ? 'Couper ce mot' : `Couper ces ${selectionMots.j - selectionMots.i + 1} mots`;
  b.style.left = `${Math.min(innerWidth - 180, Math.max(8, r.left + r.width / 2 - 70))}px`;
  b.style.top = `${Math.max(8, r.top - 44)}px`;
});
$('couper-selection').addEventListener('mousedown', (e) => e.preventDefault());
$('couper-selection').addEventListener('click', () => {
  if (!selectionMots) return;
  sauver({ manuelles: [selectionMots] });
  getSelection().removeAllRanges(); $('couper-selection').hidden = true;
  toast('Mots coupés. Clique sur ✕ à côté pour annuler.');
});

// ---------------------------------------------------------------- frise des rushes et lecture
function afficherFrise() {
  const d = S.duree || 1;
  const pc = (t) => `${(t / d) * 100}%`;
  $('frise').innerHTML = cacheRetraits.map(([a, b]) => `<div class="retrait" style="left:${pc(a)};width:${pc(b - a)}"></div>`).join('')
    + (S.studio.rushes || []).slice(1).map((r) => `<div class="borne-rush" style="left:${pc(r.debut)}"></div>`).join('')
    + '<div class="tete" id="tete"></div>';
}
$('frise').addEventListener('click', (e) => { const r = $('frise').getBoundingClientRect(); allerA((S.duree || 0) * (e.clientX - r.left) / r.width); });
function allerA(t) { video.currentTime = Math.max(0, Math.min((S.duree || 0) - 0.05, t)); }
$('lire').addEventListener('click', () => { if (video.paused) video.play(); else video.pause(); });
video.addEventListener('play', () => { $('lire').textContent = 'Pause'; });
video.addEventListener('pause', () => { $('lire').textContent = 'Lire'; });
let motCourant = -1;
function boucle() {
  try {
    if (S && mots.length) {
      const t = video.currentTime;
      if (!video.paused && ecoute === 'montage') {
        const r = cacheRetraits.find(([a, b]) => t >= a && t < b - 0.02);
        if (r) video.currentTime = r[1];
      }
      $('temps').textContent = ecoute === 'montage' ? `${fmt(versMontage(t))} / ${fmt(S.duree - cacheRetraits.reduce((s, [a, b]) => s + b - a, 0))}` : `${fmt(t)} / ${fmt(S.duree)}`;
      const tete = $('tete'); if (tete) tete.style.left = `${(t / (S.duree || 1)) * 100}%`;
      let k = motCourant;
      if (k < 0 || !(mots[k] && t >= mots[k].debut && t < (mots[k + 1] ? mots[k + 1].debut : Infinity))) {
        k = mots.findIndex((m, i) => t >= m.debut && t < (mots[i + 1] ? mots[i + 1].debut : Infinity));
      }
      if (k !== motCourant) {
        const ancien = $('texte').querySelector('.mot.courant'); if (ancien) ancien.classList.remove('courant');
        const el = $('texte').querySelector(`[data-mot="${k}"]`);
        if (el) {
          el.classList.add('courant');
          if (!video.paused) {
            const zone = $('texte').getBoundingClientRect(), r = el.getBoundingClientRect();
            if (r.top < zone.top + 40 || r.bottom > zone.bottom - 40) el.scrollIntoView({ block: 'center', behavior: 'smooth' });
          }
        }
        motCourant = k;
      }
    }
  } finally { requestAnimationFrame(boucle); }
}
requestAnimationFrame(boucle);
document.addEventListener('keydown', (e) => {
  const el = document.activeElement;
  if (el && (el.tagName === 'TEXTAREA' || (el.tagName === 'INPUT' && el.type === 'text'))) return;
  if (e.code === 'Space') { e.preventDefault(); $('lire').click(); }
  if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') { e.preventDefault(); allerA(video.currentTime + (e.key === 'ArrowLeft' ? -1 : 1) * (e.shiftKey ? 0.1 : 1)); }
  if (e.key === 'Escape') { getSelection().removeAllRanges(); }
});
window.addEventListener('beforeunload', () => { if (Object.keys(choixEnAttente).length || Object.keys(autresEnAttente).length) envoyer(); });
charger();
