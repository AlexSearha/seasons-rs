// Page d'édition d'un projet : aperçu 9:16 en temps réel, sous-titres et style, vidéo, couverture, brouillon Postiz.
const pid = decodeURIComponent(location.pathname.split('/').pop());
const $ = (id) => document.getElementById(id);
const echap = (t) => String(t ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const ETATS_ANNULABLES = ['attente', 'telechargement', 'transcription', 'traduction', 'selection', 'musique', 'conversion', 'coupes', 'montage'];
const STATUTS = { a_relire: 'À relire', en_file: 'En attente', rendu: 'Création...', pret: 'Prête', erreur: 'Erreur', ecarte: 'Écarté' };
const MARGE = 15;
const MARGE_COTES = 70;
let LARGEUR = 1080, HAUTEUR = 1920;  // taille de la vidéo finale de l'extrait affiché (9:16 ou 16:9)
let filtreVideo = '';  // filtre CSS de l'ambiance, gardé quand le cadrage change le style de la vidéo

let projet = null;
let actif = null;
let langueVue = 'fr';
let reglages = null;
let catalogue = [];

const video = $('video');
const fond = $('video-fond');

async function api(url, options = {}) {
  const r = await fetch(url, options);
  if (r.status === 401) { location.href = '/connexion?suite=' + encodeURIComponent(location.pathname); throw new Error('Connexion requise'); }
  const rep = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(rep.erreur || `Erreur ${r.status}`);
  return rep;
}
const json = (methode, corps) => ({ method: methode, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(corps) });

// ---------------------------------------------------------------- outils
const fmt = (s) => {
  const neg = s < 0; s = Math.abs(s);
  const m = Math.floor(s / 60); const r = s - m * 60;
  return `${neg ? '-' : ''}${m}:${r.toFixed(1).padStart(4, '0')}`;
};
const clip = () => projet.clips.find((c) => c.n === actif);
const modifiable = (c) => !['en_file', 'rendu'].includes(c.statut);
const hexRgba = (h, a) => `rgba(${parseInt(h.slice(1, 3), 16)},${parseInt(h.slice(3, 5), 16)},${parseInt(h.slice(5, 7), 16)},${a})`;

// ---------------------------------------------------------------- polices (mêmes fichiers que le rendu final)
const policesChargees = {};
const ratios = {};  // hauteur de ligne de chaque police, utilisée par le rendu vidéo (libass)
const famille = (id, poids) => `Atelier ${(catalogue.find((p) => p.id === id) || { nom: id }).nom} ${poids}`;
function chargerPolice(id, poids) {
  const cle = `${id}-${poids}`;
  if (!policesChargees[cle]) {
    const f = new FontFace(famille(id, poids), `url(/polices/${id}-${poids}.ttf)`);
    policesChargees[cle] = Promise.all([
      f.load().then((x) => { document.fonts.add(x); return x; }).catch(() => null),
      api(`/api/polices/${id}/${poids}`).then((m) => { ratios[cle] = m.ratio; }).catch(() => null),
    ]).then(([x]) => { dessinerSousTitre(); return x; });
  }
  return policesChargees[cle];
}
function remplirPolices(select) {
  const groupes = {};
  for (const p of catalogue) (groupes[p.categorie] = groupes[p.categorie] || []).push(p);
  select.innerHTML = Object.entries(groupes).map(([cat, ps]) =>
    `<optgroup label="${echap(cat)}">${ps.map((p) => `<option value="${p.id}">${echap(p.nom)}</option>`).join('')}</optgroup>`).join('');
}
function remplirPoids(zone, id, poids) {
  const p = catalogue.find((x) => x.id === id);
  const noms = { 400: 'Normal', 500: 'Moyen', 600: 'Demi-gras', 700: 'Gras', 800: 'Très gras', 900: 'Noir' };
  zone.innerHTML = p.poids.length > 1 ? p.poids.map((w) => `<button data-val="${w}" class="${w === poids ? 'actif' : ''}">${noms[w] || w}</button>`).join('') : '';
  zone.hidden = p.poids.length <= 1;
}
function poidsProche(id, poids) {
  const p = catalogue.find((x) => x.id === id);
  return p.poids.reduce((a, b) => (Math.abs(b - poids) < Math.abs(a - poids) ? b : a));
}


// ---------------------------------------------------------------- passages (même calcul que passages.py)
// Un extrait peut réunir plusieurs passages de la vidéo, mis bout à bout avec une coupe franche.
// « source » = temps de la vidéo d'origine, « sortie » = temps de la vidéo finale.
const passagesDe = (c) => (Array.isArray(c.passages) && c.passages.length >= 2 ? c.passages : [{ debut: c.debut, fin: c.fin }]);
const dureeC = (c) => passagesDe(c).reduce((s, p) => s + p.fin - p.debut, 0);
function decalages(c) { let t = 0; return passagesDe(c).map((p) => { const o = t; t += p.fin - p.debut; return o; }); }
const dansPassage = (c, s) => passagesDe(c).some((p) => s >= p.debut - 1e-6 && s < p.fin - 1e-6);
const indexPassage = (c, s) => passagesDe(c).findIndex((p) => s >= p.debut - 1e-6 && s < p.fin - 1e-6);
function versSortie(c, s) {  // hors des passages : le début du passage suivant
  const ps = passagesDe(c), os = decalages(c);
  for (let i = 0; i < ps.length; i++) {
    if (s < ps[i].debut) return os[i];
    if (s <= ps[i].fin) return os[i] + s - ps[i].debut;
  }
  return dureeC(c);
}
function versSource(c, u, fin = false) {
  const ps = passagesDe(c), os = decalages(c);
  for (let i = 0; i < ps.length; i++) {
    const l = ps[i].fin - ps[i].debut;
    if (u < os[i] + l - 1e-6 || (fin && u <= os[i] + l + 1e-6)) return ps[i].debut + Math.max(0, u - os[i]);
  }
  return ps[ps.length - 1].fin;
}
function morceaux(c, d, f) {  // parties d'un intervalle de la source visibles dans la vidéo finale
  const os = decalages(c); const res = [];
  passagesDe(c).forEach((p, i) => { const a = Math.max(d, p.debut), b = Math.min(f, p.fin); if (b > a) res.push([os[i] + a - p.debut, os[i] + b - p.debut]); });
  return res;
}
// Horaires affichés des sous-titres : temps de la vidéo finale, négatif avant l'extrait, au-delà de la durée après.
function tempsAffiche(c, s) {
  const ps = passagesDe(c);
  if (s < ps[0].debut) return s - ps[0].debut;
  if (s > ps[ps.length - 1].fin) return dureeC(c) + s - ps[ps.length - 1].fin;
  return versSortie(c, s);
}
function tempsSource(c, u, fin = false) {
  const ps = passagesDe(c); const total = dureeC(c);
  if (u < 0) return ps[0].debut + u;
  if (u > total) return ps[ps.length - 1].fin + u - total;
  return versSource(c, u, fin);
}
function appliquerPassages(c, ps) {
  c.debut = ps[0].debut; c.fin = ps[ps.length - 1].fin;
  if (ps.length > 1) c.passages = ps; else delete c.passages;
}
const arrondi = (x, k = 100) => Math.round(x * k) / k;
function lireTemps(txt) {  // « 1:02,5 », « 62.5 », « -0:01 »
  const m = String(txt).trim().replace(',', '.').match(/^(-)?(?:(\d+):)?(\d+(?:\.\d*)?)$/);
  if (!m) return null;
  const v = Number(m[2] || 0) * 60 + Number(m[3]);
  return m[1] ? -v : v;
}

// ---------------------------------------------------------------- sauvegarde automatique et annuler / rétablir
let enAttente = {};
let minuterie = null;
const CHAMPS_HISTORIQUE = ['titre', 'passages', 'plans', 'lignes', 'lignesRetirees', 'sousTitres', 'langueIncrustee', 'ambiance', 'stickers', 'volume', 'format', 'propositionsPlans'];
const historique = {};  // par extrait : { passe, futur, avant, rafale }
const hist = (n) => historique[n] || (historique[n] = { passe: [], futur: [], avant: null, rafale: null });
function instantane(c) {
  const o = {};
  for (const k of CHAMPS_HISTORIQUE) o[k] = k === 'passages' ? passagesDe(c) : c[k];
  return JSON.parse(JSON.stringify(o));
}
function noterHistorique(c, champs, nouvelleEtape = false) {
  if (!Object.keys(champs).some((k) => CHAMPS_HISTORIQUE.includes(k) || k === 'debut' || k === 'fin')) return;
  if (nouvelleEtape) finirRafale(c);  // une décision (bouton) = une étape à annuler, même rapprochée de la précédente
  const h = hist(c.n);
  // une « rafale » (curseur qu'on glisse, texte qu'on tape) ne fait qu'une seule étape à annuler
  if (!h.rafale) { if (h.avant) { h.passe.push(h.avant); if (h.passe.length > 100) h.passe.shift(); } h.futur = []; }
  clearTimeout(h.rafale);
  h.rafale = setTimeout(() => { h.rafale = null; const x = projet.clips.find((y) => y.n === c.n); if (x) h.avant = instantane(x); }, 700);
  afficherHistorique();
}
function finirRafale(c) {
  const h = hist(c.n);
  if (h.rafale) { clearTimeout(h.rafale); h.rafale = null; h.avant = instantane(c); }
}
function afficherHistorique() {
  const c = clip(); if (!c) return;
  const h = hist(c.n);
  $('annuler').disabled = !modifiable(c) || (!h.passe.length && !h.rafale);
  $('refaire').disabled = !modifiable(c) || !h.futur.length;
}
function restaurer(c, snap) {
  for (const k of CHAMPS_HISTORIQUE) {
    if (k === 'passages') continue;
    if (snap[k] === undefined) delete c[k]; else c[k] = JSON.parse(JSON.stringify(snap[k]));
  }
  appliquerPassages(c, JSON.parse(JSON.stringify(snap.passages)));
  for (const k of CHAMPS_HISTORIQUE) {
    const v = k === 'passages' ? snap.passages : snap[k];
    if (v !== undefined) enAttente[k] = JSON.parse(JSON.stringify(v));
    else if (['ambiance', 'stickers', 'lignesRetirees'].includes(k)) enAttente[k] = k === 'ambiance' ? { preset: 'aucune' } : [];
  }
  clearTimeout(minuterie); minuterie = setTimeout(envoyer, 0);
  $('sauvegarde').textContent = 'Modifications...';
  afficherListe(); afficherClip();
}
function annuler() {
  const c = clip(); if (!c || !modifiable(c)) return;
  finirRafale(c);
  const h = hist(c.n);
  if (!h.passe.length) return;
  h.futur.push(instantane(c));
  const snap = h.passe.pop();
  restaurer(c, snap); h.avant = instantane(c);
  afficherHistorique();
}
function refaire() {
  const c = clip(); if (!c || !modifiable(c)) return;
  finirRafale(c);
  const h = hist(c.n);
  if (!h.futur.length) return;
  h.passe.push(instantane(c));
  restaurer(c, h.futur.pop()); h.avant = instantane(c);
  afficherHistorique();
}
$('annuler').addEventListener('click', annuler);
$('refaire').addEventListener('click', refaire);

function sauver(champs, immediat = false, nouvelleEtape = false) {
  const c = clip();
  if (!c) return;
  noterHistorique(c, champs, nouvelleEtape);
  for (const [k, v] of Object.entries(champs)) {
    if (v && typeof v === 'object' && !Array.isArray(v) && c[k] && typeof c[k] === 'object' && !['lignes', 'ambiance'].includes(k)) {
      c[k] = { ...c[k], ...v };
      enAttente[k] = { ...(enAttente[k] || {}), ...v };
    } else { c[k] = v; enAttente[k] = v; }
  }
  if ('passages' in champs) delete enAttente.debut, delete enAttente.fin;
  $('sauvegarde').textContent = 'Modifications...';
  clearTimeout(minuterie);
  minuterie = setTimeout(envoyer, immediat ? 0 : 600);
}
async function envoyer() {
  const champs = enAttente; enAttente = {};
  const n = actif;
  if (!Object.keys(champs).length) return;
  try {
    const rep = await api(`/api/projets/${pid}/clips/${n}`, json('PUT', champs));
    const c = projet.clips.find((x) => x.n === n);
    if (c) {
      c.statut = rep.statut; c.message = rep.message; c.couverture = { ...rep.couverture, ...(enAttente.couverture || {}) };
      if (('debut' in champs || 'fin' in champs || 'passages' in champs) && !Object.keys(enAttente).length) {
        // le serveur complète les sous-titres de la partie ajoutée et recale les stickers
        c.lignes = rep.lignes; c.stickers = rep.stickers;
        appliquerPassages(c, rep.passages && rep.passages.length > 1 ? rep.passages : [{ debut: rep.debut, fin: rep.fin }]);
        if (n === actif) { afficherLignes(); afficherPistes(); afficherStickers(); }
      }
    }
    $('sauvegarde').textContent = 'Enregistré';
    afficherListe(); afficherStatut();
  } catch (e) {
    $('sauvegarde').textContent = 'Échec de l\'enregistrement : ' + e.message;
  }
}
const vider = async () => { clearTimeout(minuterie); if (Object.keys(enAttente).length) await envoyer(); };
window.addEventListener('beforeunload', () => { if (Object.keys(enAttente).length) envoyer(); });

// ---------------------------------------------------------------- petits messages (avec « Annuler »)
let minuterieToast = null;
function toast(texte, action = null, fn = null, duree = 8000) {
  $('toast-texte').textContent = texte;
  const b = $('toast-action');
  b.hidden = !action; b.textContent = action || '';
  b.onclick = () => { $('toast').hidden = true; if (fn) fn(); };
  $('toast').hidden = false;
  clearTimeout(minuterieToast);
  minuterieToast = setTimeout(() => { $('toast').hidden = true; }, duree);
}

// ---------------------------------------------------------------- chargement
async function charger() {
  try { projet = await api(`/api/projets/${pid}`); } catch (e) { $('titre-projet').textContent = e.message; return; }
  document.title = `${projet.titre} - Seasons Atelier`;
  $('titre-projet').textContent = projet.titre;
  if (projet.origine === 'rushes') { $('lien-studio').hidden = false; $('lien-studio').href = `/projet/${pid}/studio`; }
  $('envoyer-studio').hidden = projet.type !== 'parole' || projet.origine === 'rushes';
  if (projet.etat !== 'a_relire') {
    $('attente-projet').hidden = false;
    $('texte-attente').innerHTML = projet.etat === 'erreur'
      ? `<span class="erreur-texte">Erreur : ${echap(projet.erreur)}</span><br><a href="/">Retour aux projets pour relancer</a>`
      : `${echap(projet.etape || projet.etat)}${projet.avancement ? ' · ' + echap(projet.avancement) : ''}`;
    $('annuler-preparation').hidden = !ETATS_ANNULABLES.includes(projet.etat);
    if (projet.etat !== 'erreur') setTimeout(charger, 3000);
    return;
  }
  $('attente-projet').hidden = true;
  [catalogue, reglages] = await Promise.all([api('/api/polices'), api('/api/reglages')]);
  remplirPolices($('st-police'));
  $('editeur').hidden = false;
  video.src = fond.src = `/api/projets/${pid}/video`;
  const demande = Number(location.hash.slice(1));
  if (!projet.clips.length) {
    projet.clips.push(await api(`/api/projets/${pid}/clips`, json('POST', { debut: 0, duree: 30 })));
  }
  choisir(projet.clips.some((c) => c.n === demande) ? demande : projet.clips[0].n);
  suivre();
}

function choisir(n) {
  if (Object.keys(enAttente).length) { clearTimeout(minuterie); envoyer(); }
  actif = n;
  history.replaceState(null, '', `#${n}`);
  const c = clip();
  langueVue = c.langueIncrustee === 'en' ? 'en' : 'fr';
  propositionVue = null; passageEdite = 0; stickerChoisi = null;
  const h = hist(n); if (!h.avant) h.avant = instantane(c);
  $('apercu-exact').hidden = true;
  afficherListe(); afficherClip();
  allerA(c.debut);
}

// ---------------------------------------------------------------- liste des extraits : sélection multiple, menu
const selection = new Set();
const trouver = (n) => projet.clips.find((c) => c.n === n);
function ordreListe() {
  return [...projet.clips.filter((c) => c.statut !== 'ecarte'), ...projet.clips.filter((c) => c.statut === 'ecarte')].map((c) => c.n);
}
function afficherFrise() {
  const d = projet.duree || 1;
  const blocs = projet.clips.flatMap((c) => passagesDe(c).map((p) => `<div class="bloc ${c.n === actif ? 'actif' : ''} ${c.statut === 'pret' ? 'pret' : ''}
    ${c.statut === 'ecarte' ? 'ecarte' : ''} ${selection.has(c.n) ? 'choisi' : ''}" data-clip="${c.n}" title="${echap(c.titre)}"
    style="left:${(p.debut / d) * 100}%;width:${Math.max(0.4, ((p.fin - p.debut) / d) * 100)}%"></div>`)).join('');
  $('frise').innerHTML = blocs + '<div class="curseur-lecture" id="curseur-lecture"></div>';
}
function carte(c) {
  const pub = c.publication || {};
  const etat = pub.statut === 'envoye' ? '<span class="pastille pret">Dans Postiz</span>' : `<span class="pastille ${c.statut}">${STATUTS[c.statut] || c.statut}</span>`;
  const nb = passagesDe(c).length;
  return `<div class="carte ${c.n === actif ? 'actif' : ''} ${selection.has(c.n) ? 'choisie' : ''} ${c.statut === 'ecarte' ? 'ecarte' : ''}" data-clip="${c.n}">
    <label class="case-carte" title="Choisir plusieurs extraits"><input type="checkbox" ${selection.has(c.n) ? 'checked' : ''}></label>
    <div class="corps-carte">
      <div class="titre">${echap(c.titre)}</div>
      <div class="meta"><span>${Math.round(dureeC(c))} s</span>${nb > 1 ? `<span class="nb-passages">${nb} passages</span>` : ''}${c.manuel ? '<span class="manuel">à la main</span>' : c.note ? `<span>note ${c.note}/10</span>` : ''}${etat}</div>
    </div>
    <button class="discret bouton-menu" data-menu="${c.n}" title="Actions sur cet extrait">⋯</button>
  </div>`;
}
function afficherListe() {
  afficherFrise();
  for (const n of [...selection]) if (!trouver(n)) selection.delete(n);
  const gardes = projet.clips.filter((c) => c.statut !== 'ecarte'), ecartes = projet.clips.filter((c) => c.statut === 'ecarte');
  $('cartes').innerHTML = gardes.map(carte).join('') || '<div class="vide">Tous les extraits sont écartés : ouvre « Écartés » plus bas pour en remettre.</div>';
  $('cartes-ecartees').innerHTML = ecartes.map(carte).join('');
  $('ecartes').hidden = !ecartes.length;
  $('ecartes-titre').textContent = `Écartés (${ecartes.length})`;
  if (ecartes.some((c) => c.n === actif)) $('ecartes').open = true;
  const nb = selection.size;
  $('liste-clips').classList.toggle('mode-selection', nb > 0);
  $('barre-selection').hidden = !nb;
  $('aide-liste').hidden = nb > 0;
  $('sel-nombre').textContent = `${nb} extrait${nb > 1 ? 's' : ''} choisi${nb > 1 ? 's' : ''}`;
  $('sel-reunir').disabled = nb < 2;
  $('sel-reunir').title = nb < 2 ? 'Choisis au moins deux extraits' : 'Les passages sont mis bout à bout, dans l\'ordre de la vidéo, coupe franche entre eux';
}
function basculer(n) {
  if (selection.has(n)) selection.delete(n); else selection.add(n);
  afficherListe();
}
$('liste-clips').addEventListener('click', (e) => {
  const m = e.target.closest('[data-menu]');
  if (m) { e.stopPropagation(); const r = m.getBoundingClientRect(); ouvrirMenu(Number(m.dataset.menu), r.right, r.bottom); return; }
  const el = e.target.closest('.carte'); if (!el) return;
  const n = Number(el.dataset.clip);
  if (e.target.closest('.case-carte')) { if (e.target.tagName === 'INPUT') basculer(n); return; }
  if (e.ctrlKey || e.metaKey) { if (!selection.size && actif !== n) selection.add(actif); basculer(n); return; }
  if (e.shiftKey) {
    const ordre = ordreListe(); const [a, b] = [ordre.indexOf(actif), ordre.indexOf(n)].sort((x, y) => x - y);
    for (const k of ordre.slice(a, b + 1)) selection.add(k);
    afficherListe(); return;
  }
  if (selection.size) selection.clear();
  if (n !== actif) choisir(n); else afficherListe();
});
$('liste-clips').addEventListener('contextmenu', (e) => {
  const el = e.target.closest('.carte'); if (!el) return;
  e.preventDefault(); ouvrirMenu(Number(el.dataset.clip), e.clientX, e.clientY);
});
(() => {  // appui long sur écran tactile = menu
  let minuterieAppui = null, x0 = 0, y0 = 0;
  $('liste-clips').addEventListener('pointerdown', (e) => {
    if (e.pointerType !== 'touch') return;
    const el = e.target.closest('.carte'); if (!el) return;
    x0 = e.clientX; y0 = e.clientY;
    minuterieAppui = setTimeout(() => ouvrirMenu(Number(el.dataset.clip), x0, y0), 550);
  });
  const stop = () => clearTimeout(minuterieAppui);
  $('liste-clips').addEventListener('pointerup', stop);
  $('liste-clips').addEventListener('pointercancel', stop);
  $('liste-clips').addEventListener('pointermove', (e) => { if (Math.hypot(e.clientX - x0, e.clientY - y0) > 10) stop(); });
})();
let menuOuvertLe = 0;
function ouvrirMenu(n, x, y) {
  const groupe = selection.has(n) && selection.size > 1 ? [...selection] : [n];
  const c = trouver(n);
  const items = groupe.length > 1
    ? [['reunir', `Réunir les ${groupe.length} en une vidéo`], ['ecarter', `Écarter les ${groupe.length}`], ['supprimer', `Supprimer les ${groupe.length}`, 'danger']]
    : [['renommer', 'Renommer'], ['selectionner', selection.has(n) ? 'Retirer de la sélection' : 'Choisir (pour réunir avec d\'autres)'],
      [c.statut === 'ecarte' ? 'remettre' : 'ecarter', c.statut === 'ecarte' ? 'Remettre dans la liste' : 'Écarter'], ['supprimer', 'Supprimer', 'danger']];
  const menu = $('menu-contexte');
  menu.innerHTML = items.map(([a, t, cl]) => `<button data-action="${a}" class="${cl || ''}">${t}</button>`).join('');
  menu.dataset.groupe = groupe.join(',');
  menu.hidden = false; menuOuvertLe = performance.now();
  const r = menu.getBoundingClientRect();
  menu.style.left = `${Math.max(8, Math.min(x, innerWidth - r.width - 8))}px`;
  menu.style.top = `${Math.max(8, Math.min(y, innerHeight - r.height - 8))}px`;
}
const fermerMenu = () => { $('menu-contexte').hidden = true; };
document.addEventListener('pointerdown', (e) => { if (!e.target.closest('#menu-contexte')) fermerMenu(); });
const fermerSiDefile = () => { if (performance.now() - menuOuvertLe > 300) fermerMenu(); };
window.addEventListener('scroll', fermerSiDefile);
$('liste-clips').addEventListener('scroll', fermerSiDefile);
window.addEventListener('resize', fermerMenu);
$('menu-contexte').addEventListener('click', (e) => {
  const b = e.target.closest('[data-action]'); if (!b) return;
  const groupe = $('menu-contexte').dataset.groupe.split(',').map(Number);
  fermerMenu();
  const n = groupe[0];
  ({
    renommer: () => { if (n !== actif) choisir(n); $('titre-clip').focus(); $('titre-clip').select(); },
    selectionner: () => basculer(n),
    ecarter: () => ecarterClips(groupe, true),
    remettre: () => ecarterClips(groupe, false),
    supprimer: () => supprimerClips(groupe),
    reunir: () => reunirClips(groupe),
  })[b.dataset.action]();
});
$('sel-vider').addEventListener('click', () => { selection.clear(); afficherListe(); });
$('sel-reunir').addEventListener('click', () => reunirClips([...selection]));
$('sel-ecarter').addEventListener('click', () => ecarterClips([...selection], true));
$('sel-supprimer').addEventListener('click', () => supprimerClips([...selection]));

async function ecarterClips(ns, ecarter) {
  await vider();
  const faits = [];
  for (const n of ns) {
    const c = trouver(n);
    if (!c || !modifiable(c) || (c.statut === 'ecarte') === ecarter) continue;
    try { Object.assign(c, await api(`/api/projets/${pid}/clips/${n}/${ecarter ? 'ecarter' : 'restaurer'}`, { method: 'POST' })); faits.push(n); }
    catch (e) { toast(e.message); }
  }
  selection.clear(); afficherListe(); afficherClip();
  if (faits.length) toast(ecarter ? (faits.length > 1 ? `${faits.length} extraits écartés` : 'Extrait écarté') : (faits.length > 1 ? `${faits.length} extraits remis` : 'Extrait remis dans la liste'),
    'Annuler', () => ecarterClips(faits, !ecarter));
}
async function supprimerClips(ns) {
  await vider();
  const ordre = ordreListe();
  const faits = [], bloques = [];
  for (const n of ns) {
    const c = trouver(n); if (!c) continue;
    if (!modifiable(c)) { bloques.push(c); continue; }
    try { await api(`/api/projets/${pid}/clips/${n}`, { method: 'DELETE' }); faits.push(c); } catch (e) { bloques.push(c); }
  }
  projet.clips = projet.clips.filter((c) => !faits.includes(c));
  selection.clear();
  if (!projet.clips.length) projet.clips.push(await api(`/api/projets/${pid}/clips`, json('POST', { debut: 0, duree: 30 })));
  if (!trouver(actif)) {
    const i = ordre.indexOf(actif);
    const suivant = [...ordre.slice(i + 1), ...ordre.slice(0, i).reverse()].find((n) => trouver(n));
    choisir(suivant ?? projet.clips[0].n);
  } else afficherListe();
  if (faits.length) {
    toast(faits.length > 1 ? `${faits.length} extraits supprimés` : `« ${faits[0].titre} » supprimé`, 'Annuler', () => retablirClips(faits.map((c) => c.n)));
  } else if (bloques.length) toast('Impossible de supprimer un extrait pendant la création de sa vidéo.');
}
async function retablirClips(ns) {
  for (const n of ns) {
    try { projet.clips.push(await api(`/api/projets/${pid}/clips/${n}/retablir`, { method: 'POST' })); } catch (e) { toast(e.message); }
  }
  projet.clips.sort((a, b) => a.n - b.n);
  if (trouver(ns[0])) choisir(ns[0]); else afficherListe();
}
async function reunirClips(ns) {
  if (ns.length < 2) return;
  await vider();
  try {
    const c = await api(`/api/projets/${pid}/clips/reunir`, json('POST', { ns }));
    projet.clips.push(c); selection.clear(); choisir(c.n);
    toast(`Nouvel extrait : ${passagesDe(c).length} passages mis bout à bout. Les originaux restent dans la liste.`, 'Écarter les originaux',
      () => ecarterClips(ns, true), 12000);
  } catch (e) { toast(e.message); }
}

// ---------------------------------------------------------------- affichage général
function afficherClip() {
  const c = clip();
  const ok = modifiable(c);
  $('titre-clip').value = c.titre;
  $('raison').textContent = c.raison ? `Pourquoi ce passage : ${c.raison}` : '';
  for (const [zone, val] of [['choix-incrustation', c.langueIncrustee], ['choix-langue', langueVue]]) {
    for (const b of $(zone).querySelectorAll('button')) b.classList.toggle('actif', b.dataset.val === val);
  }
  for (const el of document.querySelectorAll('.colonne-reglages details input, .colonne-reglages details select, .colonne-reglages details button, #titre-clip')) {
    el.disabled = !ok;
  }
  $('apercu').classList.toggle('verrouille', !ok);
  [LARGEUR, HAUTEUR] = c.format === '16:9' ? [1920, 1080] : [1080, 1920];
  $('apercu').classList.toggle('paysage', c.format === '16:9');
  for (const b of $('choix-format').querySelectorAll('button')) b.classList.toggle('actif', b.dataset.val === (c.format || '9:16'));
  $('aide-format').textContent = c.format === '16:9' ? 'Vidéo YouTube classique (1920 x 1080)' : 'Reels, Shorts, TikTok (1080 x 1920)';
  document.querySelector('.couverture').classList.toggle('paysage', c.format === '16:9');
  $('couv-aide-format').textContent = `Recadrée en ${c.format === '16:9' ? '16:9 (miniature YouTube)' : '9:16'} et choisie pour Postiz.`;
  planEdite = indexPlan(video.currentTime);
  afficherPassages();
  afficherCadrage();
  afficherLignes();
  afficherStyle();
  afficherAmbiance();
  afficherStickers();
  afficherStatut();
  afficherCouverture();
  afficherPublication();
  afficherPropositionsPlans();
  afficherHistorique();
  requestAnimationFrame(() => { dessinerSousTitre(); appliquerCadrageApercu(true); dessinerStickers(null, true); });
}
function ouvrirEtape(id, el = null) {
  const d = $(id); d.open = true;
  (el || d).scrollIntoView({ behavior: 'smooth', block: el ? 'center' : 'start' });
  if (el) { el.classList.add('eclaire'); setTimeout(() => el.classList.remove('eclaire'), 1200); }
}

// ---------------------------------------------------------------- passages : bornes, ajout, retrait
let passageEdite = 0;
function afficherPassages() {
  const c = clip(); const ps = passagesDe(c); const ok = modifiable(c);
  if (passageEdite >= ps.length) passageEdite = ps.length - 1;
  const p = ps[passageEdite];
  const plusieurs = ps.length > 1;
  $('borne-debut').textContent = fmt(p.debut);
  $('borne-fin').textContent = fmt(p.fin);
  $('duree').textContent = plusieurs ? `${dureeC(c).toFixed(1)} s au total · ce passage ${(p.fin - p.debut).toFixed(1)} s` : `${dureeC(c).toFixed(1)} s`;
  $('liste-passages').hidden = !plusieurs;
  $('liste-passages').innerHTML = ps.map((x, i) => `<button class="${i === passageEdite ? 'actif' : ''}" data-passage="${i}">
    <b>Passage ${i + 1}</b><small>${fmt(x.debut)} → ${fmt(x.fin)}</small></button>`).join('<span class="coupe-entre" title="Coupe franche">✂</span>');
  $('titre-passage').closest('.ligne-reglage').hidden = !plusieurs;
  $('titre-passage').textContent = `Passage ${passageEdite + 1} sur ${ps.length}`;
  $('aide-passage').textContent = 'Les réglages Début et Fin ci-dessous agissent sur ce passage.';
  $('passage-retirer').hidden = !plusieurs;
  $('bornes-proposees').hidden = plusieurs || c.debutPropose === undefined;
  for (const b of $('liste-passages').querySelectorAll('button')) b.disabled = false;
  for (const id of ['passage-ajouter', 'passage-retirer']) $(id).disabled = !ok;
  afficherPistes();
}
$('liste-passages').addEventListener('click', (e) => {
  const b = e.target.closest('[data-passage]'); if (!b) return;
  passageEdite = Number(b.dataset.passage);
  allerA(passagesDe(clip())[passageEdite].debut); lectureDansExtrait = true;
  afficherPassages();
});
function changerPassage(k, debut, fin) {
  const c = clip(); const ps = passagesDe(c).map((p) => ({ ...p }));
  debut = Math.max(0, arrondi(debut, 10)); fin = Math.min(projet.duree, arrondi(fin, 10));
  if (ps[k - 1]) debut = Math.max(debut, ps[k - 1].fin + 0.1);
  if (ps[k + 1]) fin = Math.min(fin, ps[k + 1].debut - 0.1);
  if (fin - debut < (ps.length > 1 ? 0.5 : 3)) return false;
  ps[k] = { debut, fin };
  if (ps.reduce((s, p) => s + p.fin - p.debut, 0) < 3) return false;
  if (ps.length > 1) { appliquerPassages(c, ps); sauver({ passages: ps }); } else sauver({ debut, fin });
  afficherPassages(); afficherFrise(); afficherLignes(); afficherCadrage();
  return true;
}
function bornePassage(borne, t) {  // « Ici », touches I et O
  const c = clip(); if (!modifiable(c)) return;
  const k = passageEdite; const p = passagesDe(c)[k];
  const ok = borne === 'debut' ? changerPassage(k, t, p.fin) : changerPassage(k, p.debut, t);
  if (!ok) toast(borne === 'debut' ? 'Ce début laisserait un passage trop court.' : 'Cette fin laisserait un passage trop court.');
}
document.querySelectorAll('[data-borne]').forEach((b) => b.addEventListener('click', () => {
  const c = clip(); const pas = Number(b.dataset.pas); const k = passageEdite; const p = passagesDe(c)[k];
  if (b.dataset.borne === 'debut') { changerPassage(k, p.debut + pas, p.fin); allerA(passagesDe(c)[k].debut); }
  else { changerPassage(k, p.debut, p.fin + pas); const q = passagesDe(c)[k]; allerA(Math.max(q.debut, q.fin - 3)); }
}));
$('debut-ici').addEventListener('click', () => bornePassage('debut', video.currentTime));
$('fin-ici').addEventListener('click', () => bornePassage('fin', video.currentTime));
$('bornes-proposees').addEventListener('click', () => { const c = clip(); changerPassage(0, c.debutPropose, c.finPropose); allerA(c.debut); });
$('passage-ajouter').addEventListener('click', () => {
  const c = clip(); const t = video.currentTime;
  if (dansPassage(c, t)) {
    toast('Place d\'abord la lecture hors des passages : clique sur la frise « Vidéo entière » à l\'endroit voulu.');
    return;
  }
  const ps = passagesDe(c).map((p) => ({ ...p }));
  if (ps.length >= 12) { toast('12 passages au plus par extrait.'); return; }
  const suivant = ps.find((p) => p.debut > t);
  const debut = arrondi(t, 10), fin = arrondi(Math.min(t + 10, suivant ? suivant.debut - 0.1 : projet.duree), 10);
  if (fin - debut < 0.5) { toast('Pas assez de place ici avant le passage suivant.'); return; }
  ps.push({ debut, fin }); ps.sort((a, b) => a.debut - b.debut);
  appliquerPassages(c, ps); sauver({ passages: ps });
  passageEdite = ps.findIndex((p) => p.debut === debut);
  lectureDansExtrait = true;
  afficherPassages(); afficherFrise(); afficherLignes(); afficherListe();
  toast(`Passage ${passageEdite + 1} ajouté (10 s). Règle sa fin avec « Ici » (touche O) ou les boutons de Fin.`);
});
$('passage-retirer').addEventListener('click', () => {
  const c = clip(); const ps = passagesDe(c).filter((p, i) => i !== passageEdite);
  if (ps.reduce((s, p) => s + p.fin - p.debut, 0) < 3) { toast('L\'extrait doit garder au moins 3 secondes.'); return; }
  appliquerPassages(c, ps); sauver({ passages: ps });
  passageEdite = Math.max(0, passageEdite - 1);
  afficherPassages(); afficherFrise(); afficherLignes(); afficherListe();
  toast('Passage retiré.', 'Annuler', annuler);
});

// ---------------------------------------------------------------- frise de l'extrait en pistes (passages, sous-titres, stickers)
function afficherPistes() {
  const c = clip(); if (!c) return;
  const total = dureeC(c) || 1;
  const pc = (u) => `${(u / total) * 100}%`;
  const ps = passagesDe(c), os = decalages(c);
  $('voie-passages').innerHTML = ps.map((p, i) => `<div class="bloc-piste passage ${i === passageEdite ? 'actif' : ''}" data-passage="${i}"
      style="left:${pc(os[i])};width:${pc(p.fin - p.debut)}" title="Passage ${i + 1} : ${fmt(p.debut)} → ${fmt(p.fin)} dans la vidéo d'origine">
      <span class="poignee g"></span><span class="etiq">${ps.length > 1 ? `${i + 1} · ` : ''}${fmt(p.debut)} → ${fmt(p.fin)}</span><span class="poignee d"></span></div>`).join('')
    + os.slice(1).map((o) => `<div class="coupe-passage" style="left:${pc(o)}" title="Coupe franche"></div>`).join('')
    + plans().slice(1).filter((x) => dansPassage(c, x.t))
      .map((x) => `<div class="marque-coupe" data-coupe="${x.t}" style="left:${pc(versSortie(c, x.t))}" title="Changement de cadrage à ${fmt(versSortie(c, x.t))}"></div>`).join('')
    + ((c.propositionsPlans || {}).liste || []).filter((x) => dansPassage(c, x.t))
      .map((x) => `<div class="marque-coupe proposee" data-coupe="${x.t}" style="left:${pc(versSortie(c, x.t))}" title="Cut proposé : ${x.type === 'resserrer' ? 'resserrer' : 'élargir'} (${echap(x.raison)})"></div>`).join('');
  const lignes = lignesVue();
  $('voie-lignes').classList.toggle('eteinte', c.langueIncrustee === 'aucune');
  $('voie-lignes').title = c.langueIncrustee === 'aucune' ? 'Aucun sous-titre incrusté (étape 2)' : '';
  $('voie-lignes').innerHTML = lignes.flatMap((l, i) => morceaux(c, l.debut, l.fin).map(([a, b]) => `<div class="bloc-piste ligne-bloc ${l.texte.trim() ? '' : 'vide'}"
      data-ligne="${i}" style="left:${pc(a)};width:${pc(b - a)}" title="${fmt(a)} → ${fmt(b)} · ${echap(l.texte)}">
      <span class="poignee g"></span><span class="etiq">${echap(l.texte) || '(vide)'}</span><span class="poignee d"></span></div>`)).join('')
    || '<span class="vide-piste">Aucun sous-titre</span>';
  const st = c.stickers || [];
  $('voie-stickers').innerHTML = st.map((s) => `<div class="bloc-piste sticker-bloc ${s.id === stickerChoisi ? 'actif' : ''}" data-sticker="${s.id}"
      style="left:${pc(s.debut)};width:${pc(s.fin - s.debut)}" title="${echap(s.titre || 'Sticker')} : ${fmt(s.debut)} → ${fmt(s.fin)}">
      <span class="poignee g"></span><span class="etiq"><img src="${urlSticker(s.fichier)}" alt="">${echap(s.titre || 'Sticker')}</span><span class="poignee d"></span></div>`).join('')
    || '<span class="vide-piste">Aucun sticker · étape 4</span>';
}
// Cliquer = aller à cet instant ; glisser un bloc = le déplacer ; glisser un bord = l'allonger ou le raccourcir.
(() => {
  let g = null;
  const borner = (v, a, b) => Math.max(a, Math.min(b, v));
  $('voies').addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return;
    const c = clip(); const r = $('voies').getBoundingClientRect(); const total = dureeC(c);
    const sParPx = total / r.width;
    const marque = e.target.closest('.marque-coupe');
    if (marque) { allerA(Number(marque.dataset.coupe) + 0.05); lectureDansExtrait = true; return; }
    const bloc = e.target.closest('.bloc-piste');
    const u0 = borner((e.clientX - r.left) * sParPx, 0, total - 0.02);
    const mode = e.target.closest('.poignee.g') ? 'g' : e.target.closest('.poignee.d') ? 'd' : 'm';
    g = { x0: e.clientX, sParPx, total, u0, bouge: false, bloc, mode };
    if (bloc && bloc.dataset.passage !== undefined) Object.assign(g, { type: 'passage', k: Number(bloc.dataset.passage), orig: { ...passagesDe(c)[Number(bloc.dataset.passage)] } });
    else if (bloc && bloc.dataset.ligne !== undefined) Object.assign(g, { type: 'ligne', i: Number(bloc.dataset.ligne), orig: { ...lignesVue()[Number(bloc.dataset.ligne)] } });
    else if (bloc && bloc.dataset.sticker) Object.assign(g, { type: 'sticker', id: bloc.dataset.sticker, orig: { ...(c.stickers || []).find((s) => s.id === bloc.dataset.sticker) } });
    else g.type = 'lecture';
    if (!modifiable(c) && g.type !== 'lecture') g.type = 'lecture';
    if (g.type === 'passage' && g.mode === 'm') g.type = 'lecture';  // un passage se règle par ses bords
    if (g.type === 'lecture') { allerA(versSource(c, u0)); lectureDansExtrait = true; }
    else video.pause();
    $('voies').setPointerCapture(e.pointerId);
    e.preventDefault();
  });
  $('voies').addEventListener('pointermove', (e) => {
    if (!g) return;
    const c = clip();
    const dx = e.clientX - g.x0; if (Math.abs(dx) > 3) g.bouge = true;
    if (!g.bouge) return;
    const d = dx * g.sParPx;
    if (g.type === 'lecture') { allerA(versSource(c, borner(g.u0 + d, 0, g.total - 0.02))); return; }
    if (g.type === 'passage') {
      const o = g.orig; const ps = passagesDe(c);
      const lim = [ps[g.k - 1] ? ps[g.k - 1].fin + 0.1 : 0, ps[g.k + 1] ? ps[g.k + 1].debut - 0.1 : projet.duree];
      g.nouveau = g.mode === 'g' ? { debut: borner(o.debut + d, lim[0], o.fin - 0.5), fin: o.fin } : { debut: o.debut, fin: borner(o.fin + d, o.debut + 0.5, lim[1]) };
      g.bloc.querySelector('.etiq').textContent = `${fmt(g.nouveau.debut)} → ${fmt(g.nouveau.fin)}`;
      g.bloc.classList.add('glisse');
      allerA(g.mode === 'g' ? g.nouveau.debut : g.nouveau.fin - 0.05);  // on voit l'image de la coupe pendant qu'on règle
      return;
    }
    if (g.type === 'ligne') {
      const lignes = lignesVue(); const l = lignes[g.i]; const o = g.orig;
      let a = versSortie(c, o.debut), b = versSortie(c, o.fin);
      if (g.mode === 'm') { const dd = borner(d, -a, g.total - b); a += dd; b += dd; } else if (g.mode === 'g') a = borner(a + d, 0, b - 0.2); else b = borner(b + d, a + 0.2, g.total);
      let debut = versSource(c, a), fin = versSource(c, b, true);
      const avant = lignes[g.i - 1], apres = lignes[g.i + 1];
      if (avant && debut < avant.fin) { if (g.mode === 'm') fin += avant.fin - debut; debut = avant.fin; }
      if (apres && fin > apres.debut) { if (g.mode === 'm') debut -= fin - apres.debut; fin = apres.debut; }
      if (fin - debut < 0.2) return;
      l.debut = arrondi(debut); l.fin = arrondi(fin);
      afficherPistes();
      allerA(g.mode === 'd' ? l.fin - 0.05 : l.debut + 0.05);
      return;
    }
    if (g.type === 'sticker') {
      const s = (c.stickers || []).find((x) => x.id === g.id); const o = g.orig; if (!s) return;
      if (g.mode === 'm') { const dd = borner(d, -o.debut, g.total - o.fin); s.debut = arrondi(o.debut + dd); s.fin = arrondi(o.fin + dd); }
      else if (g.mode === 'g') s.debut = arrondi(borner(o.debut + d, 0, o.fin - 0.2));
      else s.fin = arrondi(borner(o.fin + d, o.debut + 0.2, g.total));
      stickerChoisi = s.id;
      afficherPistes();
      allerA(versSource(c, g.mode === 'd' ? s.fin - 0.05 : s.debut + 0.05));
    }
  });
  const fin = () => {
    if (!g) return;
    const c = clip(); const x = g; g = null;
    if (x.type === 'lecture') return;
    if (!x.bouge) {  // simple clic : on choisit l'élément et on ouvre ses réglages
      if (x.type === 'passage') { passageEdite = x.k; afficherPassages(); ouvrirEtape('etape-extrait'); }
      if (x.type === 'ligne') {
        allerA(lignesVue()[x.i].debut + 0.05);
        const el = $('lignes').querySelector(`[data-ligne="${x.i}"]`);
        ouvrirEtape('etape-lignes', el);
        if (el) el.querySelector('textarea').focus({ preventScroll: true });
      }
      if (x.type === 'sticker') { choisirSticker(x.id, true); }
      return;
    }
    if (x.type === 'passage' && x.nouveau) {
      if (!changerPassage(x.k, x.nouveau.debut, x.nouveau.fin)) afficherPistes();
    }
    if (x.type === 'ligne') { sauverLignes(); afficherLignes(); afficherPistes(); }
    if (x.type === 'sticker') { sauver({ stickers: c.stickers }); afficherStickers(); }
  };
  $('voies').addEventListener('pointerup', fin);
  $('voies').addEventListener('pointercancel', fin);
})();

// ---------------------------------------------------------------- lignes de sous-titres
function lignesVue() { return clip().lignes[langueVue] || (clip().lignes[langueVue] = []); }

function afficherLignes() {
  const c = clip();
  const ok = modifiable(c);
  const lignes = lignesVue();
  const ps = passagesDe(c);
  const dedans = (l) => !!l && ps.some((p) => l.fin > p.debut && l.debut < p.fin);
  const proche = (l) => ps.some((p) => l.fin > p.debut - MARGE && l.debut < p.fin + MARGE);
  const visibles = lignes.map((l, i) => ({ l, i })).filter(({ l, i }) => dedans(l) || (proche(l) && (dedans(lignes[i - 1]) || dedans(lignes[i + 1]))));
  if (!visibles.length) {
    $('lignes').innerHTML = `<div class="vide">Aucun sous-titre ${langueVue === 'fr' ? 'en français' : 'en anglais'} pour cet extrait. Tu peux en ajouter avec le bouton ci-dessous.</div>`;
    afficherPistes();
    return;
  }
  const dis = ok ? '' : 'disabled';
  $('lignes').innerHTML = visibles.map(({ l, i }) => `
    <div class="ligne ${dedans(l) ? '' : 'hors'}" data-ligne="${i}">
      <div class="temps-ligne">
        <span><input class="tps" data-champ="debut" value="${fmt(tempsAffiche(c, l.debut))}" title="Début dans la vidéo finale (tape un horaire puis Entrée)" ${dis}><button class="ici" data-action="debut-ici" title="Commencer à la position de lecture" ${dis}>ici</button></span>
        <span><input class="tps" data-champ="fin" value="${fmt(tempsAffiche(c, l.fin))}" title="Fin dans la vidéo finale (tape un horaire puis Entrée)" ${dis}><button class="ici" data-action="fin-ici" title="Finir à la position de lecture" ${dis}>ici</button></span>
      </div>
      <textarea rows="1" ${dis}>${echap(l.texte)}</textarea>
      <span class="outils">
        <button class="discret" data-action="couper" title="Couper la ligne à l'endroit du curseur" ${dis}>Couper</button>
        <button class="discret" data-action="joindre" title="Joindre avec la ligne suivante" ${dis}>Joindre</button>
        <button class="discret" data-action="supprimer" ${dis}>Suppr.</button>
      </span>
    </div>`).join('');
  for (const t of $('lignes').querySelectorAll('textarea')) ajusterHauteur(t);
  afficherPistes();
}
function ajusterHauteur(t) { t.style.height = 'auto'; t.style.height = Math.max(34, t.scrollHeight + 2) + 'px'; }
const sauverLignes = () => sauver({ lignes: clip().lignes });
function retirerZone(debut, fin) {  // la transcription ne reviendra pas remplir cette zone
  const c = clip();
  sauver({ lignesRetirees: [...(c.lignesRetirees || []), [arrondi(debut, 1000), arrondi(fin, 1000)]] });
}
function changerHoraire(i, champ, s) {
  const lignes = lignesVue(); const l = lignes[i];
  s = Math.max(0, Math.min(projet.duree, s));
  if (champ === 'debut') l.debut = arrondi(Math.min(s, l.fin - 0.2)); else l.fin = arrondi(Math.max(s, l.debut + 0.2));
  lignes.sort((a, b) => a.debut - b.debut);
  sauverLignes(); afficherLignes();
}
$('lignes').addEventListener('input', (e) => {
  if (e.target.tagName !== 'TEXTAREA') return;
  const i = Number(e.target.closest('.ligne').dataset.ligne);
  lignesVue()[i].texte = e.target.value.replace(/\n/g, ' ');
  ajusterHauteur(e.target);
  sauverLignes();
  afficherPistes();
});
$('lignes').addEventListener('change', (e) => {
  const inp = e.target.closest('input.tps'); if (!inp) return;
  const i = Number(inp.closest('.ligne').dataset.ligne);
  const u = lireTemps(inp.value);
  if (u === null) { toast('Horaire illisible : écris par exemple 0:12,5'); afficherLignes(); return; }
  changerHoraire(i, inp.dataset.champ, tempsSource(clip(), u, inp.dataset.champ === 'fin'));
});
$('lignes').addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target.matches('input.tps')) { e.preventDefault(); e.target.blur(); } });
$('lignes').addEventListener('focusin', (e) => {
  const el = e.target.closest('.ligne'); if (!el || !video.paused) return;
  const l = lignesVue()[Number(el.dataset.ligne)];
  allerA(e.target.dataset.champ === 'fin' ? l.fin - 0.05 : l.debut + 0.05);
});
$('lignes').addEventListener('click', (e) => {
  const b = e.target.closest('[data-action]');
  if (!b || b.disabled) return;
  const ligne = b.closest('.ligne');
  const i = Number(ligne.dataset.ligne);
  const lignes = lignesVue();
  const l = lignes[i];
  const t = video.currentTime;
  if (b.dataset.action === 'debut-ici') { changerHoraire(i, 'debut', t); return; }
  if (b.dataset.action === 'fin-ici') { changerHoraire(i, 'fin', t); return; }
  if (b.dataset.action === 'supprimer') { lignes.splice(i, 1); retirerZone(l.debut, l.fin); }
  if (b.dataset.action === 'joindre' && lignes[i + 1]) {
    l.texte = `${l.texte.trim()} ${lignes[i + 1].texte.trim()}`.trim();
    l.fin = lignes[i + 1].fin; lignes.splice(i + 1, 1);
  }
  if (b.dataset.action === 'couper') {
    const zone = ligne.querySelector('textarea');
    let pos = zone.selectionStart;
    if (!pos || pos >= l.texte.length) pos = l.texte.lastIndexOf(' ', Math.floor(l.texte.length / 2)) + 1 || Math.floor(l.texte.length / 2);
    const a = l.texte.slice(0, pos).trim(), z = l.texte.slice(pos).trim();
    if (!a || !z) return;
    const milieu = l.debut + (l.fin - l.debut) * (a.length / (a.length + z.length));
    lignes.splice(i, 1, { debut: l.debut, fin: milieu, texte: a }, { debut: milieu, fin: l.fin, texte: z });
  }
  sauverLignes(); afficherLignes();
});
$('ajouter-ligne').addEventListener('click', () => {
  const c = clip(); const lignes = lignesVue();
  const p = passagesDe(c)[Math.max(0, indexPassage(c, video.currentTime))] || passagesDe(c)[passageEdite];
  const t = dansPassage(c, video.currentTime) ? video.currentTime : p.debut;
  const suivante = lignes.find((l) => l.debut > t);
  const nouvelle = { debut: arrondi(t), fin: arrondi(Math.max(t + 0.5, Math.min(t + 3, suivante ? suivante.debut : p.fin, p.fin))), texte: '' };
  lignes.splice(suivante ? lignes.indexOf(suivante) : lignes.length, 0, nouvelle);
  sauverLignes(); afficherLignes();
  const el = $('lignes').querySelector(`[data-ligne="${lignes.indexOf(nouvelle)}"] textarea`);
  if (el) el.focus();
});
$('plus-apres').addEventListener('click', () => {
  const c = clip(); const t = video.currentTime;
  let nb = 0;
  for (const lg of ['fr', 'en']) {
    const garde = [];
    for (const l of c.lignes[lg] || []) {
      if (l.debut >= t - 0.01) { if (morceaux(c, l.debut, l.fin).length) nb += lg === langueVue ? 1 : 0; continue; }
      if (l.fin > t) l.fin = arrondi(t);
      garde.push(l);
    }
    c.lignes[lg] = garde;
  }
  sauverLignes(); retirerZone(t, 1e6); afficherLignes();
  toast(`Plus de sous-titres après ${fmt(versSortie(c, t))} (${nb} ligne${nb > 1 ? 's' : ''} retirée${nb > 1 ? 's' : ''}).`, 'Annuler', annuler);
});
// ---------------------------------------------------------------- style des sous-titres
function afficherStyle() {
  const st = clip().sousTitres;
  chargerPolice(st.police, st.poids);
  $('st-police').value = st.police;
  remplirPoids($('st-poids'), st.police, st.poids);
  $('st-taille').value = st.taille; $('st-taille-val').textContent = st.taille;
  $('st-couleur').value = st.couleur;
  $('st-majuscules').checked = st.majuscules;
  $('st-couleur-contour').value = st.couleurContour;
  $('st-contour').value = st.contour; $('st-contour-val').textContent = st.contour;
  $('st-couleur-fond').value = st.couleurFond;
  $('st-opacite-fond').value = st.opaciteFond; $('st-opacite-val').textContent = Math.round(st.opaciteFond * 100) + ' %';
  for (const b of $('st-mode').querySelectorAll('button')) b.classList.toggle('actif', b.dataset.val === (st.fond ? 'fond' : 'contour'));
  for (const el of document.querySelectorAll('[data-mode]')) el.hidden = el.dataset.mode !== (st.fond ? 'fond' : 'contour');
  for (const b of $('st-position').querySelectorAll('button')) b.classList.toggle('actif', Math.abs(Number(b.dataset.val) - st.y) < 0.02);
  $('st-y').value = st.y; $('st-y-val').textContent = `${Math.round(st.y * 100)} %`;
  if (!modifiable(clip())) for (const el of $('etape-style').querySelectorAll('button, input, select')) el.disabled = true;
  dessinerSousTitre(true);
}
function changerStyle(modifs) {
  const st = { ...clip().sousTitres, ...modifs };
  if ('police' in modifs) st.poids = poidsProche(st.police, st.poids);
  sauver({ sousTitres: st });
  afficherStyle();
}
$('st-police').addEventListener('change', (e) => changerStyle({ police: e.target.value }));
$('st-poids').addEventListener('click', (e) => { const b = e.target.closest('button'); if (b && !b.disabled) changerStyle({ poids: Number(b.dataset.val) }); });
$('st-taille').addEventListener('input', (e) => changerStyle({ taille: Number(e.target.value) }));
$('st-couleur').addEventListener('input', (e) => changerStyle({ couleur: e.target.value }));
$('st-majuscules').addEventListener('change', (e) => changerStyle({ majuscules: e.target.checked }));
$('st-couleur-contour').addEventListener('input', (e) => changerStyle({ couleurContour: e.target.value }));
$('st-contour').addEventListener('input', (e) => changerStyle({ contour: Number(e.target.value) }));
$('st-couleur-fond').addEventListener('input', (e) => changerStyle({ couleurFond: e.target.value }));
$('st-opacite-fond').addEventListener('input', (e) => changerStyle({ opaciteFond: Number(e.target.value) }));
$('st-mode').addEventListener('click', (e) => { const b = e.target.closest('button'); if (b && !b.disabled) changerStyle({ fond: b.dataset.val === 'fond' }); });
$('st-y').addEventListener('input', (e) => changerStyle({ y: Number(e.target.value) }));
$('st-position').addEventListener('click', (e) => { const b = e.target.closest('button'); if (b && !b.disabled) changerStyle({ y: Number(b.dataset.val) }); });
$('st-tous').addEventListener('click', async () => {
  if (!confirm('Appliquer ce style à tous les extraits de ce projet ? Ceux déjà créés seront à recréer.')) return;
  clearTimeout(minuterie); await envoyer();
  await api(`/api/projets/${pid}/sous-titres-pour-tous`, json('POST', clip().sousTitres));
  const frais = await api(`/api/projets/${pid}`);
  for (const f of frais.clips) { const c = projet.clips.find((x) => x.n === f.n); if (c) Object.assign(c, { sousTitres: f.sousTitres, statut: f.statut }); }
  afficherListe(); afficherClip();
  $('sauvegarde').textContent = 'Style appliqué à tous les extraits';
});
$('st-defaut').addEventListener('click', async () => {
  reglages = { ...reglages, ...(await api('/api/reglages/sous-titres', json('PUT', clip().sousTitres))) };
  $('sauvegarde').textContent = 'Style gardé pour les prochains extraits';
});

// ---------------------------------------------------------------- aperçu des sous-titres
let exempleVisible = false;
function dessinerSousTitre(forcerExemple = false) {
  if (!projet || !projet.clips || actif === null) return;
  const c = clip();
  if (!c) return;
  const st = c.sousTitres;
  const k = $('apercu').clientWidth / LARGEUR;
  const boite = $('sous-titre'); const span = $('sous-titre-texte');
  if (forcerExemple) exempleVisible = true;
  const t = video.currentTime;
  const lignes = lignesVue();
  let l = dansPassage(c, t) ? lignes.find((x) => x.debut <= t && t < x.fin && x.texte.trim()) : null;
  if (!l && video.paused && exempleVisible) l = lignes.find((x) => morceaux(c, x.debut, x.fin).length && x.texte.trim()) || { texte: 'Exemple de sous-titre' };
  const texte = c.langueIncrustee === 'aucune' || !l ? '' : l.texte.trim().replace(/\s+/g, ' ');
  if (span.textContent !== texte) span.textContent = texte;
  boite.hidden = !texte;
  boite.style.top = `${st.y * 100}%`;
  boite.style.left = boite.style.right = `${(MARGE_COTES / LARGEUR) * 100}%`;
  span.style.fontFamily = `"${famille(st.police, st.poids)}", "DejaVu Sans", sans-serif`;
  span.style.fontSize = `${st.taille * k}px`;
  boite.style.lineHeight = ratios[`${st.police}-${st.poids}`] || 1.22;
  span.style.color = st.couleur;
  span.style.textTransform = st.majuscules ? 'uppercase' : 'none';
  if (st.fond) {
    const pad = Math.max(6, Math.round(st.taille * 0.16)) * k;
    span.style.background = hexRgba(st.couleurFond, st.opaciteFond);
    span.style.padding = `${pad * 0.35}px ${pad}px`;
    span.style.webkitTextStroke = '0';
  } else {
    span.style.background = 'none'; span.style.padding = '0';
    span.style.webkitTextStroke = st.contour > 0 ? `${st.contour * 2 * k}px ${st.couleurContour}` : '0';
  }
  const i = l ? lignes.indexOf(l) : -1;
  for (const el of $('lignes').querySelectorAll('.ligne')) el.classList.toggle('courante', Number(el.dataset.ligne) === i);
}

// Glisser les sous-titres sur l'aperçu pour les placer
(() => {
  let glisse = false;
  $('sous-titre').addEventListener('pointerdown', (e) => {
    if (!modifiable(clip())) return;
    glisse = true; e.preventDefault(); e.stopPropagation(); $('sous-titre').setPointerCapture(e.pointerId); video.pause();
  });
  $('sous-titre').addEventListener('pointermove', (e) => {
    if (!glisse) return;
    const r = $('apercu').getBoundingClientRect();
    clip().sousTitres.y = Math.max(0.04, Math.min(0.97, (e.clientY - r.top) / r.height));
    dessinerSousTitre(true);
  });
  $('sous-titre').addEventListener('pointerup', () => {
    if (!glisse) return;
    glisse = false;
    sauver({ sousTitres: { y: Math.round(clip().sousTitres.y * 1000) / 1000 } });
    afficherStyle();
  });
})();
function brancherChoix(zone, action) {
  $(zone).addEventListener('click', (e) => { const b = e.target.closest('button'); if (b && !b.disabled) action(b.dataset.val); });
}
brancherChoix('choix-incrustation', (v) => { sauver({ langueIncrustee: v }); if (v !== 'aucune') langueVue = v; afficherClip(); });
brancherChoix('choix-langue', (v) => { langueVue = v; afficherClip(); });
brancherChoix('choix-volume', (v) => { sauver({ volume: v }); afficherStatut(); });

// ---------------------------------------------------------------- plans de cadrage (coupes)
// Chaque plan a son cadrage ; le premier couvre le début de l'extrait, les suivants commencent à leur coupe.
let planEdite = 0;       // plan sous la tête de lecture, celui que les réglages modifient
const plans = () => clip().plans;
function indexPlan(t) {
  const ps = plans(); let k = 0;
  for (let i = 1; i < ps.length; i++) if (ps[i].t <= t + 1e-6) k = i;
  return k;
}
function bornesPlan(i) {
  const c = clip(); const ps = plans();
  const debut = i === 0 ? c.debut : ps[i].t;
  const fin = i + 1 < ps.length ? ps[i + 1].t : c.fin;
  return [Math.max(c.debut, debut), Math.min(c.fin, fin)];
}
// Même calcul que le serveur (rendu.zone_recadrage) : rectangle pris dans la vidéo d'origine
function zoneRecadrage(pl) {
  const W = projet.largeur, H = projet.hauteur;
  const [bw, bh] = W / H > LARGEUR / HAUTEUR ? [H * LARGEUR / HAUTEUR, H] : [W, W * HAUTEUR / LARGEUR];
  const z = Math.max(1, Math.min(3, pl.zoom || 1));
  const cw = Math.max(2, Math.floor(Math.floor(bw / z) / 2) * 2), ch = Math.max(2, Math.floor(Math.floor(bh / z) / 2) * 2);
  const borne = (v) => Math.max(-1, Math.min(1, v || 0));
  return [cw, ch, Math.floor((W - cw) * (0.5 + borne(pl.x) / 2)), Math.floor((H - ch) * (0.5 + borne(pl.y) / 2))];
}
let cleApercu = '';
function appliquerCadrageApercu(forcer = false) {
  if (!projet || actif === null) return;
  const pl = plans()[indexPlan(video.currentTime)];
  const ap = $('apercu');
  const cle = JSON.stringify(pl) + ap.clientWidth;
  if (!forcer && cle === cleApercu) return;
  cleApercu = cle;
  ap.classList.toggle('centre', pl.cadrage === 'centre');
  const filtre = filtreVideo ? `;filter:${filtreVideo}` : '';
  if (pl.cadrage !== 'centre') {  // image entière : le zoom agrandit l'image au centre (comme le rendu)
    const z = Math.max(1, Math.min(3, pl.zoom || 1));
    video.style.cssText = (z > 1.001 ? `transform:scale(${z})` : '') + filtre;
    return;
  }
  const [cw, ch, x, y] = zoneRecadrage(pl);
  const s = ap.clientHeight / ch;
  video.style.cssText = `object-fit:fill;inset:auto;width:${projet.largeur * s}px;height:${projet.hauteur * s}px;left:${-x * s}px;top:${-y * s}px${filtre}`;
}
function afficherCadrage() {
  const c = clip(); const ps = plans(); const pl = ps[planEdite] || ps[0]; const ok = modifiable(c);
  const nb = ps.filter((x, i) => i === 0 || dansPassage(c, x.t)).length;
  $('plan-titre').textContent = nb > 1 ? `Plan ${planEdite + 1} sur ${ps.length}` : 'Cadrage';
  const [a, b] = bornesPlan(planEdite);
  $('plan-periode').textContent = nb > 1 ? `de ${fmt(versSortie(c, a))} à ${fmt(versSortie(c, b))}` : '';
  for (const btn of $('choix-cadrage').querySelectorAll('button')) { btn.classList.toggle('actif', btn.dataset.val === pl.cadrage); btn.disabled = !ok; }
  $('reglages-recadrage').hidden = pl.cadrage !== 'centre';
  for (const [id, v, txt] of [['plan-x', pl.x, `${Math.round(pl.x * 100)}`], ['plan-y', pl.y, `${Math.round(pl.y * 100)}`], ['plan-zoom', pl.zoom, `×${Number(pl.zoom).toFixed(2).replace(/\.?0+$/, '')}`]]) {
    $(id).value = v; $(id).disabled = !ok; $(`${id}-val`).textContent = txt;
  }
  $('supprimer-coupe').hidden = planEdite === 0;
  for (const id of ['couper-ici', 'supprimer-coupe', 'plan-recentrer']) $(id).disabled = !ok;
  afficherPistes();
  appliquerCadrageApercu(true);
}
function changerPlan(modifs) {
  const ps = plans().map((x, i) => (i === planEdite ? { ...x, ...modifs } : x));
  sauver({ plans: ps });
  afficherCadrage();
}
brancherChoix('choix-cadrage', (v) => changerPlan({ cadrage: v }));
$('plan-x').addEventListener('input', (e) => changerPlan({ x: Number(e.target.value) }));
$('plan-y').addEventListener('input', (e) => changerPlan({ y: Number(e.target.value) }));
$('plan-zoom').addEventListener('input', (e) => changerPlan({ zoom: Number(e.target.value) }));
$('plan-recentrer').addEventListener('click', () => changerPlan({ x: 0, y: 0, zoom: 1 }));
$('couper-ici').addEventListener('click', () => {
  const c = clip(); const t = Math.round(video.currentTime * 100) / 100;
  if (!dansPassage(c, t - 0.3) || !dansPassage(c, t + 0.3)) { toast('Place la lecture à l\'intérieur d\'un passage, puis coupe.'); return; }
  const ps = plans().slice(); const k = indexPlan(t);
  if (ps.some((x, i) => i > 0 && Math.abs(x.t - t) < 0.3)) return;
  video.pause();
  ps.splice(k + 1, 0, { ...ps[k], t });
  sauver({ plans: ps });
  planEdite = k + 1; afficherCadrage();
});
$('supprimer-coupe').addEventListener('click', () => {
  if (planEdite === 0) return;
  const ps = plans().filter((x, i) => i !== planEdite);
  sauver({ plans: ps });
  planEdite -= 1; afficherCadrage();
});
// Glisser l'image dans l'aperçu pour la placer (plan en plein écran)
(() => {
  let glisse = null;
  $('apercu').addEventListener('pointerdown', (e) => {
    const c = clip(); const k = indexPlan(video.currentTime); const pl = plans()[k];
    if (!modifiable(c) || pl.cadrage !== 'centre' || e.target.closest('#sous-titre, .sticker, #apercu-exact')) return;
    const [cw, ch] = zoneRecadrage(pl);
    glisse = { k, x0: e.clientX, y0: e.clientY, pl: { ...pl }, s: $('apercu').clientHeight / ch, cw, ch };
    $('apercu').setPointerCapture(e.pointerId); e.preventDefault(); video.pause();
  });
  $('apercu').addEventListener('pointermove', (e) => {
    if (!glisse) return;
    const W = projet.largeur, H = projet.hauteur; const g = glisse;
    const [, , x0, y0] = zoneRecadrage(g.pl);
    const nx = x0 - (e.clientX - g.x0) / g.s, ny = y0 - (e.clientY - g.y0) / g.s;
    const vers = (off, libre) => (libre > 0 ? Math.max(-1, Math.min(1, (off / libre - 0.5) * 2)) : 0);
    plans()[g.k] = { ...g.pl, x: Math.round(vers(nx, W - g.cw) * 1000) / 1000, y: Math.round(vers(ny, H - g.ch) * 1000) / 1000 };
    appliquerCadrageApercu(true);
  });
  $('apercu').addEventListener('pointerup', () => {
    if (!glisse) return;
    glisse = null;
    sauver({ plans: plans().slice() });
    afficherCadrage();
  });
})();

function allerA(t) {
  const c = clip();
  video.currentTime = Math.max(0, Math.min(t, (projet.duree || c.fin) - 0.05));
  fond.currentTime = video.currentTime;
}

// Lecture : on joue les passages l'un après l'autre (coupe franche), puis on revient au début.
let lectureDansExtrait = true;
function boucle() {
  try {
    const c = projet && actif !== null ? clip() : null;
    if (c) {
      const ps = passagesDe(c);
      if (!video.paused && lectureDansExtrait) {
        const t = video.currentTime;
        const j = ps.findIndex((p) => t < p.fin - 0.03);
        if (j === -1) { video.pause(); allerA(ps[0].debut); }
        else if (t < ps[j].debut - 0.08) allerA(ps[j].debut);
      }
      const t = video.currentTime;
      if (Math.abs(fond.currentTime - t) > 0.25) fond.currentTime = t;
      const total = dureeC(c);
      const u = versSortie(c, t);
      const dedans = dansPassage(c, t);
      $('temps').textContent = dedans ? `${fmt(u)} / ${fmt(total)}` : `hors extrait · ${fmt(total)}`;
      $('tete-pistes').style.left = `${(u / (total || 1)) * 100}%`;
      $('tete-pistes').classList.toggle('hors', !dedans);
      $('temps-video').textContent = `${fmt(t)} / ${fmt(projet.duree || 0)}`;
      const cur = $('curseur-lecture'); if (cur) cur.style.left = `${(t / (projet.duree || 1)) * 100}%`;
      const k = indexPassage(c, t);
      if (k >= 0 && k !== passageEdite) { passageEdite = k; afficherPassages(); }
      dessinerSousTitre();
      dessinerStickers(dedans ? u : null);
      const kp = indexPlan(t);
      if (kp !== planEdite) { planEdite = kp; afficherCadrage(); } else appliquerCadrageApercu();
    }
  } finally { requestAnimationFrame(boucle); }
}
requestAnimationFrame(boucle);

video.addEventListener('play', () => { $('lire').textContent = 'Pause'; fond.play().catch(() => {}); exempleVisible = false; $('apercu-exact').hidden = true; });
video.addEventListener('pause', () => { $('lire').textContent = 'Lire'; fond.pause(); });
$('lire').addEventListener('click', () => {
  const c = clip();
  if (video.paused) {
    lectureDansExtrait = dansPassage(c, video.currentTime + 0.05);
    const ps = passagesDe(c);
    if (!lectureDansExtrait && video.currentTime >= ps[ps.length - 1].fin - 0.1) { allerA(ps[0].debut); lectureDansExtrait = true; }
    video.play();
  } else video.pause();
});
$('frise').addEventListener('click', (e) => {
  const bloc = e.target.closest('[data-clip]');
  if (bloc && Number(bloc.dataset.clip) !== actif) { choisir(Number(bloc.dataset.clip)); return; }
  const r = $('frise').getBoundingClientRect();
  allerA((projet.duree || 0) * ((e.clientX - r.left) / r.width));
  lectureDansExtrait = false;
});
$('nouvel-extrait').addEventListener('click', async () => {
  await vider();
  video.pause();
  try {
    const c = await api(`/api/projets/${pid}/clips`, json('POST', { debut: video.currentTime, duree: Number($('duree-nouvel').value) }));
    projet.clips.push(c); choisir(c.n);
  } catch (e) { toast(e.message); }
});
$('supprimer-extrait').addEventListener('click', () => supprimerClips([actif]));

// ---------------------------------------------------------------- raccourcis clavier
const saisie = (el) => el && (el.tagName === 'TEXTAREA' || el.tagName === 'SELECT' || el.isContentEditable
  || (el.tagName === 'INPUT' && !['checkbox', 'radio', 'range', 'color', 'button'].includes(el.type)));
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') { fermerMenu(); if (selection.size) { selection.clear(); afficherListe(); } if (stickerChoisi) choisirSticker(null); $('apercu-exact').hidden = true; return; }
  if (saisie(document.activeElement) || !clip()) return;
  const ctrl = e.ctrlKey || e.metaKey;
  if (ctrl && e.key.toLowerCase() === 'z') { e.preventDefault(); if (e.shiftKey) refaire(); else annuler(); return; }
  if (ctrl && e.key.toLowerCase() === 'y') { e.preventDefault(); refaire(); return; }
  if (ctrl || e.altKey) return;
  if (e.code === 'Space') { e.preventDefault(); $('lire').click(); return; }
  if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
    e.preventDefault();
    allerA(video.currentTime + (e.key === 'ArrowLeft' ? -1 : 1) * (e.shiftKey ? 0.1 : 1));
    return;
  }
  if (e.key === 'i' || e.key === 'I') { bornePassage('debut', video.currentTime); return; }
  if (e.key === 'o' || e.key === 'O') { bornePassage('fin', video.currentTime); return; }
  if (e.key === 'Delete' || e.key === 'Backspace') {
    if (stickerChoisi) { e.preventDefault(); retirerSticker(stickerChoisi); return; }
    if (selection.size) { e.preventDefault(); supprimerClips([...selection]); return; }
    if ($('liste-clips').contains(document.activeElement)) { e.preventDefault(); supprimerClips([actif]); }
  }
});
window.addEventListener('resize', () => { dessinerSousTitre(); appliquerCadrageApercu(true); dessinerStickers(null, true); });

// ---------------------------------------------------------------- réglages de l'extrait
$('titre-clip').addEventListener('input', (e) => { sauver({ titre: e.target.value }); afficherListe(); });
$('titre-clip').addEventListener('keydown', (e) => { if (e.key === 'Enter') e.target.blur(); });

// ---------------------------------------------------------------- ambiance (filtre sur la vidéo, sous les stickers et les textes)
const AMBIANCE_DEFAUT = { preset: 'aucune', intensite: 0.7, grain: 0, vignette: 0 };
const ambiance = () => ({ ...AMBIANCE_DEFAUT, ...(clip().ambiance || {}) });
// Approximation CSS des filtres ffmpeg de rendu.filtre_ambiance ; « Voir l'image exacte » montre le vrai rendu.
function filtresCss(a) {
  const i = a.intensite;
  return {
    aucune: ['', ''],
    archive: [`sepia(${i}) contrast(${1 + 0.12 * i}) brightness(${1 - 0.03 * i})`, ''],
    nb: [`grayscale(${i}) contrast(${1 + 0.15 * i})`, ''],
    nuit: [`brightness(${1 - 0.1 * i}) saturate(${1 - 0.35 * i})`, `rgba(30, 60, 170, ${0.32 * i})`],
    chaud: [`saturate(${1 + 0.12 * i}) sepia(${0.12 * i})`, `rgba(255, 140, 50, ${0.28 * i})`],
    cinema: [`contrast(${1 + 0.18 * i}) saturate(${1 - 0.12 * i})`, `rgba(0, 120, 130, ${0.22 * i})`],
  }[a.preset] || ['', ''];
}
let grainActif = 0;
function afficherAmbiance() {
  const a = ambiance();
  for (const b of $('amb-preset').querySelectorAll('button')) b.classList.toggle('actif', b.dataset.val === a.preset);
  for (const k of ['intensite', 'grain', 'vignette']) { $(`amb-${k}`).value = a[k]; $(`amb-${k}-val`).textContent = `${Math.round(a[k] * 100)} %`; }
  $('amb-intensite').disabled = a.preset === 'aucune' || !modifiable(clip());
  const [filtre, teinte] = filtresCss(a);
  filtreVideo = filtre;
  appliquerCadrageApercu(true);
  fond.style.filter = `blur(14px) brightness(.88) ${filtre}`;
  $('couche-teinte').style.background = teinte || 'none';
  $('couche-vignette').style.opacity = a.vignette;
  $('couche-vignette').style.background = `radial-gradient(ellipse at center, transparent ${62 - 30 * a.vignette}%, rgba(0,0,0,${0.35 + 0.55 * a.vignette}) 100%)`;
  grainActif = a.grain;
  $('couche-grain').style.opacity = a.grain > 0.01 ? 0.12 + 0.4 * a.grain : 0;
}
(function grain() {  // bruit animé, redessiné 12 fois par seconde
  const cv = $('couche-grain'); const ctx = cv.getContext('2d'); const img = ctx.createImageData(cv.width, cv.height);
  setInterval(() => {
    if (grainActif <= 0.01 || document.hidden) return;
    const d = img.data;
    for (let k = 0; k < d.length; k += 4) { const v = Math.random() * 255; d[k] = d[k + 1] = d[k + 2] = v; d[k + 3] = 255; }
    ctx.putImageData(img, 0, 0);
  }, 83);
})();
function changerAmbiance(modifs) { sauver({ ambiance: { ...ambiance(), ...modifs } }); afficherAmbiance(); $('apercu-exact').hidden = true; }
brancherChoix('amb-preset', (v) => changerAmbiance({ preset: v }));
for (const k of ['intensite', 'grain', 'vignette']) $(`amb-${k}`).addEventListener('input', (e) => changerAmbiance({ [k]: Number(e.target.value) }));
$('amb-exact').addEventListener('click', async () => {
  const c = clip(); video.pause();
  await vider();
  const u = versSortie(c, video.currentTime);
  $('apercu-exact-img').src = `/api/projets/${pid}/clips/${c.n}/apercu.jpg?t=${u.toFixed(2)}&v=${Date.now()}`;
  $('apercu-exact').hidden = false;
});
$('apercu-exact').addEventListener('click', () => { $('apercu-exact').hidden = true; });

// ---------------------------------------------------------------- stickers (GIPHY ou fichiers importés)
let stickerChoisi = null;
const urlSticker = (f) => `/api/projets/${pid}/stickers/${encodeURIComponent(f)}`;
const stickers = () => clip().stickers || (clip().stickers = []);
function afficherStickers() {
  const c = clip(); const ok = modifiable(c); const dis = ok ? '' : 'disabled';
  const st = stickers();
  $('liste-stickers').innerHTML = st.map((s) => `
    <div class="sticker-ligne ${s.id === stickerChoisi ? 'actif' : ''}" data-sticker="${s.id}">
      <img src="${urlSticker(s.fichier)}" alt="">
      <div class="infos"><b>${echap(s.titre || 'Sticker')}</b><span>${fmt(s.debut)} → ${fmt(s.fin)}</span></div>
      <div class="actions-sticker">
        <button class="discret" data-act="debut" title="Apparaît à la position de lecture" ${dis}>Début ici</button>
        <button class="discret" data-act="fin" title="Disparaît à la position de lecture" ${dis}>Fin ici</button>
        <input type="range" data-act="taille" min="0.05" max="1.2" step="0.01" value="${s.l}" title="Taille" ${dis}>
        <button class="discret" data-act="suppr" ${dis}>Suppr.</button>
      </div>
    </div>`).join('') || '<div class="aide">Aucun sticker. Ajoute-en un : il apparaît à la position de lecture pendant 3 secondes, puis glisse-le sur l\'aperçu.</div>';
  for (const id of ['sticker-ajouter', 'sticker-fichier']) $(id).disabled = !ok;
  dessinerStickers(null, true);
  afficherPistes();
}
let cleStickers = '';
function dessinerStickers(u, forcer = false) {
  const c = projet && actif !== null ? clip() : null; if (!c) return;
  if (u === null) u = dansPassage(c, video.currentTime) ? versSortie(c, video.currentTime) : null;
  const visibles = (c.stickers || []).filter((s) => u !== null && u >= s.debut && u < s.fin);
  const k = $('apercu').clientWidth / LARGEUR;
  const cle = JSON.stringify(visibles) + k + stickerChoisi;
  if (!forcer && cle === cleStickers) return;
  cleStickers = cle;
  const zone = $('couche-stickers');
  const presents = new Map([...zone.children].map((el) => [el.dataset.sticker, el]));
  for (const s of visibles) {
    let el = presents.get(s.id);
    if (!el) {
      el = document.createElement('div'); el.className = 'sticker'; el.dataset.sticker = s.id;
      el.innerHTML = `<img alt="" draggable="false"><span class="poignee-taille" title="Glisse pour changer la taille"></span>`;
      zone.appendChild(el);
    }
    presents.delete(s.id);
    const img = el.querySelector('img'); const src = urlSticker(s.fichier);
    if (img.dataset.src !== src) { img.dataset.src = src; img.src = src; }
    const w = s.l * LARGEUR * k;
    el.style.width = `${w}px`; el.style.height = `${w * s.ratio}px`;
    el.style.left = `${s.x * 100}%`; el.style.top = `${s.y * 100}%`;
    el.classList.toggle('actif', s.id === stickerChoisi);
  }
  for (const el of presents.values()) el.remove();
}
function choisirSticker(id, aller = false) {
  stickerChoisi = id;
  const c = clip(); const s = (c.stickers || []).find((x) => x.id === id);
  if (s && aller) {
    video.pause();
    const u = versSortie(c, video.currentTime);
    if (!(u >= s.debut && u < s.fin) || !dansPassage(c, video.currentTime)) allerA(versSource(c, s.debut + 0.05));
    ouvrirEtape('etape-ambiance', $('liste-stickers').querySelector(`[data-sticker="${id}"]`));
  }
  afficherStickers();
}
function retirerSticker(id) {
  sauver({ stickers: stickers().filter((s) => s.id !== id) });
  if (stickerChoisi === id) stickerChoisi = null;
  afficherStickers();
  toast('Sticker retiré.', 'Annuler', annuler);
}
function ajouterSticker(info) {
  const c = clip(); const total = dureeC(c);
  const u = dansPassage(c, video.currentTime) ? versSortie(c, video.currentTime) : 0;
  const debut = arrondi(Math.min(u, Math.max(0, total - 1))), fin = arrondi(Math.min(total, debut + 3));
  const id = Math.random().toString(16).slice(2, 10);
  sauver({ stickers: [...stickers(), { id, fichier: info.fichier, titre: info.titre, ratio: info.ratio, x: 0.5, y: 0.32, l: 0.4, debut, fin }] });
  allerA(versSource(c, debut + 0.05));
  choisirSticker(id);
}
$('liste-stickers').addEventListener('click', (e) => {
  const ligne = e.target.closest('[data-sticker]'); if (!ligne) return;
  const id = ligne.dataset.sticker; const b = e.target.closest('button[data-act]');
  const c = clip(); const s = stickers().find((x) => x.id === id);
  if (!b) { if (e.target.tagName !== 'INPUT') choisirSticker(id, false), allerA(versSource(c, s.debut + 0.05)); return; }
  const u = versSortie(c, video.currentTime);
  if (b.dataset.act === 'suppr') { retirerSticker(id); return; }
  if (b.dataset.act === 'debut') { if (u >= s.fin - 0.2) { toast('Le début doit venir avant la fin du sticker.'); return; } s.debut = arrondi(u); }
  if (b.dataset.act === 'fin') { if (u <= s.debut + 0.2) { toast('La fin doit venir après le début du sticker.'); return; } s.fin = arrondi(u); }
  stickerChoisi = id;
  sauver({ stickers: stickers() }); afficherStickers();
});
$('liste-stickers').addEventListener('input', (e) => {
  if (e.target.dataset.act !== 'taille') return;
  const s = stickers().find((x) => x.id === e.target.closest('[data-sticker]').dataset.sticker);
  s.l = Number(e.target.value); stickerChoisi = s.id;
  sauver({ stickers: stickers() }); dessinerStickers(null, true);
});
// Glisser un sticker sur l'aperçu pour le placer ; la poignée en bas à droite change sa taille.
(() => {
  let g = null;
  $('couche-stickers').addEventListener('pointerdown', (e) => {
    const el = e.target.closest('.sticker'); if (!el) return;
    const c = clip(); const s = stickers().find((x) => x.id === el.dataset.sticker);
    e.preventDefault(); e.stopPropagation(); video.pause();
    stickerChoisi = s.id;
    if (!modifiable(c)) { afficherStickers(); return; }
    const r = $('apercu').getBoundingClientRect();
    g = { s, x0: e.clientX, y0: e.clientY, orig: { ...s }, r, taille: !!e.target.closest('.poignee-taille'), bouge: false };
    $('couche-stickers').setPointerCapture(e.pointerId);
    dessinerStickers(null, true);
  });
  $('couche-stickers').addEventListener('pointermove', (e) => {
    if (!g) return;
    const dx = e.clientX - g.x0, dy = e.clientY - g.y0;
    if (Math.hypot(dx, dy) > 2) g.bouge = true;
    if (g.taille) g.s.l = arrondi(Math.max(0.05, Math.min(1.5, g.orig.l + (2 * dx) / g.r.width)), 1000);
    else { g.s.x = arrondi(Math.max(0, Math.min(1, g.orig.x + dx / g.r.width)), 1000); g.s.y = arrondi(Math.max(0, Math.min(1, g.orig.y + dy / g.r.height)), 1000); }
    dessinerStickers(null, true);
  });
  const fin = () => {
    if (!g) return;
    const x = g; g = null;
    if (x.bouge) sauver({ stickers: stickers() });
    afficherStickers();
    ouvrirEtape('etape-ambiance', $('liste-stickers').querySelector(`[data-sticker="${x.s.id}"]`));
  };
  $('couche-stickers').addEventListener('pointerup', fin);
  $('couche-stickers').addEventListener('pointercancel', fin);
})();
$('apercu').addEventListener('pointerdown', (e) => { if (!e.target.closest('.sticker') && stickerChoisi) { stickerChoisi = null; afficherStickers(); } });

// Recherche GIPHY (passe par le serveur, qui garde la clé)
let giphySuite = 0, giphyRequete = '', minuterieGiphy = null;
async function chercherGiphy(suite = false) {
  const q = $('giphy-q').value.trim();
  if (!suite) { giphySuite = 0; giphyRequete = q; $('giphy-grille').innerHTML = ''; }
  $('giphy-message').classList.remove('erreur');
  $('giphy-message').textContent = 'Recherche...';
  try {
    const rep = await api(`/api/giphy?q=${encodeURIComponent(giphyRequete)}&suite=${giphySuite}`);
    giphySuite = rep.suite;
    $('giphy-grille').insertAdjacentHTML('beforeend', rep.resultats.map((r) => `<button class="giphy-choix" data-giphy="${echap(r.id)}" title="${echap(r.titre)}">
      <img src="${echap(r.apercu)}" alt="${echap(r.titre)}" loading="lazy"></button>`).join(''));
    $('giphy-message').textContent = rep.resultats.length ? '' : 'Aucun sticker trouvé : essaie un mot en anglais.';
    $('giphy-plus').hidden = giphySuite >= rep.total || !rep.resultats.length;
  } catch (e) { $('giphy-message').textContent = e.message; $('giphy-message').classList.add('erreur'); }
}
$('sticker-ajouter').addEventListener('click', () => {
  $('giphy').hidden = false;
  if (!projet.services.giphy) {
    $('giphy-message').innerHTML = 'La recherche GIPHY demande une clé gratuite : crée-la sur <a href="https://developers.giphy.com/dashboard/" target="_blank" rel="noopener">developers.giphy.com</a> puis mets-la dans <code>ATELIER_GIPHY_CLE</code> (fichier .env de la stack). En attendant, importe tes propres GIF ou PNG.';
    return;
  }
  $('giphy-q').focus();
  if (!$('giphy-grille').children.length) chercherGiphy();
});
$('giphy-fermer').addEventListener('click', () => { $('giphy').hidden = true; });
$('giphy-q').addEventListener('input', () => { clearTimeout(minuterieGiphy); minuterieGiphy = setTimeout(() => chercherGiphy(), 450); });
$('giphy-q').addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); clearTimeout(minuterieGiphy); chercherGiphy(); } });
$('giphy-plus').addEventListener('click', () => chercherGiphy(true));
$('giphy-grille').addEventListener('click', async (e) => {
  const b = e.target.closest('[data-giphy]'); if (!b || b.disabled) return;
  b.disabled = true; b.classList.add('attente');
  try { ajouterSticker(await api(`/api/projets/${pid}/stickers/giphy`, json('POST', { id: b.dataset.giphy }))); }
  catch (err) { toast(err.message); }
  finally { b.disabled = false; b.classList.remove('attente'); }
});
$('sticker-fichier').addEventListener('change', async (e) => {
  const f = e.target.files[0]; e.target.value = '';
  if (!f) return;
  try { ajouterSticker(await api(`/api/projets/${pid}/stickers/fichier?nom=${encodeURIComponent(f.name)}`, { method: 'POST', body: f })); }
  catch (err) { toast(err.message); }
});
// ---------------------------------------------------------------- vidéo : création et suivi
// volume harmonisé : phrase expliquant ce qui a été fait au dernier rendu
function texteVolume(info, mode) {
  if ((mode || 'harmonise') === 'original') return 'Volume d\'origine : le son est laissé tel quel.';
  const aide = 'Le niveau perçu est ramené vers −14 LUFS (référence d\'Instagram et YouTube) d\'un seul bloc, sans compresser la musique.';
  if (!info) return aide;
  const v = (x) => `${x > 0 ? '+' : x < 0 ? '−' : ''}${Math.abs(x).toFixed(1).replace('.', ',')}`;
  let t = `Dernière vidéo : ${v(info.avant)} → ${v(info.apres)} LUFS (${v(info.gain)} dB)`;
  if (!info.atteint) t += ', arrêté sous la cible pour ne pas écraser les crêtes';
  else if (info.limiteur) t += ', crêtes adoucies par le limiteur';
  return `${t}.`;
}
function afficherStatut() {
  const c = clip();
  const enCours = ['en_file', 'rendu'].includes(c.statut);
  $('valider').disabled = enCours;
  $('valider').textContent = c.statut === 'pret' ? 'Recréer la vidéo' : 'Créer la vidéo';
  $('ecarter').textContent = c.statut === 'ecarte' ? 'Remettre dans la liste' : 'Écarter';
  $('ecarter').disabled = enCours;
  for (const b of $('choix-volume').querySelectorAll('button')) { b.classList.toggle('actif', b.dataset.val === (c.volume || 'harmonise')); b.disabled = enCours; }
  $('volume-aide').textContent = texteVolume(c.renduLe ? c.volumeInfo : null, c.volume);
  $('supprimer-extrait').disabled = enCours;
  $('progression').hidden = !enCours;
  $('annuler-rendu').hidden = !enCours; $('annuler-rendu').disabled = false;
  $('progression').firstElementChild.style.width = `${Math.round((c.progression || 0) * 100)}%`;
  const msg = $('message');
  msg.classList.toggle('erreur', c.statut === 'erreur');
  msg.textContent = c.statut === 'erreur' ? `Erreur : ${c.erreur}` : c.statut === 'en_file' ? 'En attente : une seule vidéo est créée à la fois.'
    : c.statut === 'rendu' ? 'Création de la vidéo en cours...' : c.statut === 'pret' ? 'Vidéo prête. Passe à la couverture puis au brouillon.'
    : c.annule ? 'Création annulée. Tes réglages sont gardés : relance-la quand tu veux.'
    : c.renduLe ? 'Modifiée depuis la dernière création : recrée la vidéo pour appliquer les changements.' : '';
  const base = `/api/projets/${pid}/clips/${c.n}`;
  $('telechargements').innerHTML = c.statut === 'pret'
    ? `<a href="${base}/final.mp4?telecharger=1">Vidéo (.mp4)</a><a href="${base}/fr.srt">Sous-titres français (.srt)</a><a href="${base}/en.srt">Sous-titres anglais (.srt)</a>` : '';
}

$('annuler-preparation').addEventListener('click', async (e) => {
  e.target.disabled = true;
  try { await api(`/api/projets/${pid}/annuler`, { method: 'POST' }); } catch (err) { alert(err.message); }
  e.target.disabled = false; charger();
});
$('annuler-rendu').addEventListener('click', async (e) => {
  const c = clip(); if (!c) return;
  e.target.disabled = true;
  try { Object.assign(c, await api(`/api/projets/${pid}/clips/${c.n}/annuler`, { method: 'POST' })); }
  catch (err) { alert(err.message); }
  afficherListe(); afficherClip();
});

$('valider').addEventListener('click', async () => {
  clearTimeout(minuterie); await envoyer();
  video.pause();
  const c = clip();
  Object.assign(c, await api(`/api/projets/${pid}/clips/${c.n}/valider`, { method: 'POST' }));
  afficherListe(); afficherClip(); suivre();
});
$('ecarter').addEventListener('click', async () => {
  const c = clip();
  await ecarterClips([c.n], c.statut !== 'ecarte');
  if (c.statut === 'ecarte') { const suivant = projet.clips.find((x) => x.statut === 'a_relire'); if (suivant) choisir(suivant.n); }
});

let suivi = null;
function suivre() {
  clearTimeout(suivi);
  const occupe = projet.clips.some((c) => ['en_file', 'rendu'].includes(c.statut) || (c.publication || {}).statut === 'envoi'
    || (c.couverture || {}).statut === 'generation');
  if (!occupe) return;
  suivi = setTimeout(async () => {
    let frais;
    try { frais = await api(`/api/projets/${pid}`); } catch (e) { suivre(); return; }
    let recharger = false;
    for (const f of frais.clips) {
      const c = projet.clips.find((x) => x.n === f.n);
      if (!c) continue;
      if (c.n === actif && c.statut !== f.statut) recharger = true;
      if (c.n === actif && (c.publication || {}).statut !== (f.publication || {}).statut) recharger = true;
      const couvAvant = c.couverture || {};
      if (c.n === actif && (couvAvant.statut !== f.couverture.statut || (couvAvant.propositions || []).length !== f.couverture.propositions.length)) recharger = true;
      Object.assign(c, { statut: f.statut, progression: f.progression, erreur: f.erreur, message: f.message, renduLe: f.renduLe,
        couverture: { ...f.couverture, texte: c.couverture.texte, consignes: c.couverture.consignes }, publication: { ...f.publication, reseaux: (c.publication || f.publication).reseaux, date: (c.publication || f.publication).date } });
    }
    afficherListe();
    if (recharger) afficherClip(); else afficherStatut();
    suivre();
  }, 2000);
}

// ---------------------------------------------------------------- couverture (générée par IA)
const cv = () => clip().couverture;
let exempleVersion = Date.now();
let propositionVue = null;  // proposition affichée en grand
const urlProposition = (nom) => `/api/projets/${pid}/clips/${actif}/couverture/propositions/${encodeURIComponent(nom)}`;

function urlBase() {
  const c = clip(); const couv = cv();
  if (couv.base === 'image') return couv.image ? `/api/projets/${pid}/images/${encodeURIComponent(couv.image)}` : '';
  let h = 0; for (const ch of JSON.stringify([c.plans, passagesDe(c), c.ambiance])) h = (h * 31 + ch.charCodeAt(0)) | 0;  // change quand le cadrage change
  return `/api/projets/${pid}/clips/${c.n}/couverture/fond.jpg?t=${Number(couv.temps).toFixed(2)}&v=${h}`;
}
function changerSrc(img, src) { if (img.dataset.src !== src) { img.dataset.src = src; img.src = src; } img.hidden = !src; }

const nbPropositions = {};  // pour montrer automatiquement une nouvelle proposition dès qu'elle arrive
function afficherCouverture() {
  if ($('couv-consigne').closest('details').open) afficherConsigne();
  const c = clip(); const couv = cv();
  const props = couv.propositions || [];
  if (nbPropositions[c.n] !== undefined && props.length > nbPropositions[c.n]) propositionVue = props[0].fichier;
  nbPropositions[c.n] = props.length;
  if (propositionVue && !props.some((x) => x.fichier === propositionVue)) propositionVue = null;
  const vue = propositionVue || couv.choisie || (props[0] && props[0].fichier) || null;
  const enCours = couv.statut === 'generation';
  $('couv-texte').value = couv.texte || '';
  $('couv-consignes').value = couv.consignes || '';
  for (const b of $('couv-base').querySelectorAll('button')) b.classList.toggle('actif', b.dataset.val === couv.base);
  for (const el of document.querySelectorAll('[data-base]')) el.hidden = el.dataset.base !== couv.base;
  $('couv-fichier-bouton').textContent = couv.image ? 'Changer d\'image' : 'Importer une image';
  $('couv-telle-quelle').hidden = !(couv.base === 'image' && couv.image) || (vue && vue === couv.choisie && (props.find((x) => x.fichier === vue) || {}).importee);
  $('couv-temps').max = Math.max(0.1, dureeC(c) - 0.05);
  $('couv-temps').value = couv.temps;
  changerSrc($('couv-base-img'), urlBase());
  $('couv-exemple-img').hidden = !reglages.exempleCouverture;
  if (reglages.exempleCouverture) changerSrc($('couv-exemple-img'), `/api/couverture/exemple.jpg?v=${exempleVersion}`);
  $('couv-exemple-bouton').textContent = reglages.exempleCouverture ? 'Changer d\'image d\'exemple' : 'Choisir une image d\'exemple';
  // grande image : la proposition regardée, sinon l'image à adapter
  changerSrc($('couv-grande'), vue ? urlProposition(vue) : urlBase());
  $('couv-grande').classList.toggle('base', !vue);
  $('couv-attente').hidden = !enCours;
  const infoVue = props.find((x) => x.fichier === vue);
  $('couv-legende').textContent = vue ? (vue === couv.choisie ? 'Couverture choisie' : infoVue && infoVue.importee ? 'Couverture importée' : 'Proposition de l\'IA')
    : 'Image à adapter (pas encore de couverture)';
  $('couv-legende').classList.toggle('ok', !!vue && vue === couv.choisie);
  $('couv-actions').hidden = !vue;
  if (vue) {
    $('couv-choisir').textContent = vue === couv.choisie ? 'Ne plus l\'utiliser' : 'Utiliser comme couverture';
    $('couv-choisir').classList.toggle('principal', vue !== couv.choisie);
    $('couv-telecharger').href = urlProposition(vue) + '?telecharger=1';
    $('couv-choisir').dataset.fichier = vue;
  }
  const sansBase = couv.base === 'image' && !couv.image;
  $('couv-bloc-ia').hidden = !reglages.iaImage;
  $('couv-generer').disabled = enCours || !reglages.exempleCouverture || sansBase;
  for (const b of document.querySelectorAll('[data-ia]')) b.disabled = sansBase;
  const msg = $('couv-message');
  msg.classList.toggle('erreur', couv.statut === 'erreur' && !!reglages.iaImage);
  msg.textContent = couv.statut === 'erreur' && reglages.iaImage ? `Erreur : ${couv.message}` : enCours ? 'Génération en cours...'
    : sansBase ? 'Importe l\'image à adapter.'
    : !reglages.exempleCouverture ? 'Sans image d\'exemple, seule l\'image à adapter sera téléchargée.' : '';
  $('couv-propositions').innerHTML = props.map((x) => `
    <button class="proposition ${x.fichier === vue ? 'vue' : ''}" data-proposition="${echap(x.fichier)}" title="${echap(x.texte)}">
      <img src="${urlProposition(x.fichier)}" alt="">${x.fichier === couv.choisie ? '<span class="badge">Choisie</span>' : ''}
    </button>`).join('');
}
function sauverCouverture(modifs) { Object.assign(cv(), modifs); sauver({ couverture: modifs }); afficherCouverture(); }
$('couv-texte').addEventListener('input', (e) => { cv().texte = e.target.value; sauver({ couverture: { texte: e.target.value } }); });
$('couv-consignes').addEventListener('input', (e) => { cv().consignes = e.target.value; sauver({ couverture: { consignes: e.target.value } }); });
$('couv-base').addEventListener('click', (e) => {
  const b = e.target.closest('button'); if (!b) return;
  if (b.dataset.val === 'image' && !cv().image) { $('couv-fichier').click(); return; }
  sauverCouverture({ base: b.dataset.val });
});
let minuterieFond = null;
$('couv-temps').addEventListener('input', (e) => {
  const t = Math.round(Number(e.target.value) * 100) / 100;
  cv().temps = t; propositionVue = null;
  clearTimeout(minuterieFond);
  minuterieFond = setTimeout(() => sauverCouverture({ temps: t }), 250);  // évite une image extraite à chaque pixel
});
$('couv-fichier').addEventListener('change', async (e) => {
  const f = e.target.files[0]; e.target.value = '';
  if (!f) return;
  clearTimeout(minuterie); await envoyer();
  $('couv-message').textContent = 'Envoi de l\'image...';
  try { clip().couverture = (await api(`/api/projets/${pid}/clips/${actif}/couverture/image`, { method: 'POST', body: f })).couverture; propositionVue = null; afficherCouverture(); }
  catch (err) { $('couv-message').textContent = err.message; }
});
$('couv-exemple').addEventListener('change', async (e) => {
  const f = e.target.files[0]; e.target.value = '';
  if (!f) return;
  $('couv-message').textContent = 'Envoi de l\'image d\'exemple...';
  try { await api('/api/couverture/exemple', { method: 'POST', body: f }); reglages.exempleCouverture = true; exempleVersion = Date.now(); afficherCouverture(); }
  catch (err) { $('couv-message').textContent = err.message; }
});
$('couv-generer').addEventListener('click', async () => {
  clearTimeout(minuterie); clearTimeout(minuterieFond); await envoyer();
  try {
    const rep = await api(`/api/projets/${pid}/clips/${actif}/couverture/generer`, { method: 'POST' });
    clip().couverture = rep.couverture; propositionVue = null;
    afficherCouverture(); suivre();
  } catch (err) { $('couv-message').textContent = err.message; $('couv-message').classList.add('erreur'); }
});
async function enregistrerAvant() {
  // le texte et les consignes doivent être enregistrés avant de copier la consigne
  clearTimeout(minuterie);
  if (Object.keys(enAttente).length) await envoyer();
}
const ADRESSES_IA = { gemini: 'https://gemini.google.com/app', chatgpt: 'https://chatgpt.com/' };
const NOMS_IA = { gemini: 'Gemini', chatgpt: 'ChatGPT' };
function telecharger(url) {
  const lien = document.createElement('a');
  lien.href = url; lien.download = '';
  document.body.appendChild(lien); lien.click(); lien.remove();
}
async function copierConsigne() {
  // La consigne est demandée au serveur après l'enregistrement du texte. ClipboardItem accepte une promesse :
  // la copie reste rattachée au clic même si la réponse arrive un peu plus tard.
  const texte = (async () => {
    await enregistrerAvant();
    return (await api(`/api/projets/${pid}/clips/${actif}/couverture/consigne`)).texte;
  })();
  if (window.ClipboardItem && navigator.clipboard && navigator.clipboard.write) {
    try {
      await navigator.clipboard.write([new ClipboardItem({ 'text/plain': texte.then((t) => new Blob([t], { type: 'text/plain' })) })]);
      return true;
    } catch (e) { /* on tente la méthode simple ci-dessous */ }
  }
  try { await navigator.clipboard.writeText(await texte); return true; } catch (e) { return false; }
}
document.querySelectorAll('[data-ia]').forEach((bouton) => bouton.addEventListener('click', async () => {
  const ia = bouton.dataset.ia;
  const msg = $('couv-message'); msg.classList.remove('erreur');
  msg.textContent = 'Préparation...';
  const copie = await copierConsigne();
  const base = `/api/projets/${pid}/clips/${actif}/couverture/fichiers/`;
  if (reglages.exempleCouverture) telecharger(base + '1-style.jpg');
  setTimeout(() => telecharger(base + '2-a-modifier.jpg'), 400);
  setTimeout(() => telecharger(base + 'consigne.txt'), 800);
  afficherConsigne();
  const onglet = window.open(ADRESSES_IA[ia], '_blank');
  if (onglet) onglet.opener = null;
  msg.innerHTML = 'Images et <code>consigne.txt</code> téléchargées' + (copie ? ', consigne copiée. ' : ' (copie automatique impossible : ouvre « Voir la consigne »). ')
    + (onglet === null ? `Ouvre <a href="${ADRESSES_IA[ia]}" target="_blank" rel="noopener">${NOMS_IA[ia]}</a>, ` : `Dans ${NOMS_IA[ia]} : `)
    + 'glisse les 2 images, ' + (copie ? '<kbd>Ctrl</kbd>+<kbd>V</kbd>' : 'colle la consigne') + ', Entrée.';
}));
async function afficherConsigne() {
  try { $('couv-consigne').value = (await api(`/api/projets/${pid}/clips/${actif}/couverture/consigne`)).texte; } catch (e) { /* rien */ }
}
$('couv-consigne').closest('details').addEventListener('toggle', async (e) => {
  if (e.target.open) { await enregistrerAvant(); afficherConsigne(); }
});
$('couv-copier-manuel').addEventListener('click', async () => {
  const zone = $('couv-consigne');
  zone.select();
  let ok = false;
  try { await navigator.clipboard.writeText(zone.value); ok = true; } catch (e) { ok = document.execCommand('copy'); }
  $('couv-copier-manuel').textContent = ok ? 'Copiée' : 'Sélectionnée : fais Ctrl+C';
  setTimeout(() => { $('couv-copier-manuel').textContent = 'Copier'; }, 2000);
});
$('couv-importer').addEventListener('change', async (e) => {
  const f = e.target.files[0]; e.target.value = '';
  if (!f) return;
  $('couv-message').classList.remove('erreur');
  $('couv-message').textContent = 'Import de la couverture...';
  try {
    clip().couverture = (await api(`/api/projets/${pid}/clips/${actif}/couverture/importer`, { method: 'POST', body: f })).couverture;
    propositionVue = clip().couverture.choisie;
    afficherCouverture(); afficherPublication();
    $('couv-message').textContent = 'Couverture importée et choisie pour le brouillon Postiz.';
  } catch (err) { $('couv-message').textContent = err.message; $('couv-message').classList.add('erreur'); }
});
$('couv-propositions').addEventListener('click', (e) => {
  const b = e.target.closest('[data-proposition]'); if (!b) return;
  propositionVue = b.dataset.proposition; afficherCouverture();
});
$('couv-choisir').addEventListener('click', async () => {
  const nom = $('couv-choisir').dataset.fichier;
  const rep = await api(`/api/projets/${pid}/clips/${actif}/couverture/choisir`, json('POST', { fichier: cv().choisie === nom ? null : nom }));
  clip().couverture = rep.couverture; propositionVue = nom;
  afficherCouverture(); afficherPublication();
});
$('couv-supprimer').addEventListener('click', async () => {
  const nom = $('couv-choisir').dataset.fichier;
  if (!confirm('Supprimer cette proposition ?')) return;
  clip().couverture = (await api(urlProposition(nom), { method: 'DELETE' })).couverture;
  propositionVue = null; afficherCouverture(); afficherPublication();
});

// ---------------------------------------------------------------- publication (brouillon Postiz)
function dateParDefaut() {
  const d = new Date(); d.setDate(d.getDate() + 1); d.setHours(18, 0, 0, 0); return d;
}
const deuxChiffres = (n) => String(n).padStart(2, '0');
function afficherPublication() {
  const c = clip();
  const pret = c.statut === 'pret';
  $('publication-verrou').hidden = pret;
  $('publication-zone').hidden = !pret;
  const pub = c.publication || {};
  $('description').value = c.description || '';
  $('pub-tags').textContent = (c.tags || []).length ? `Tags YouTube : ${c.tags.join(', ')}` : '';
  zoneTextes.afficher();
  for (const box of $('reseaux').querySelectorAll('input')) box.checked = (pub.reseaux || []).includes(box.value);
  const d = pub.date ? new Date(pub.date) : dateParDefaut();
  $('pub-date').value = `${d.getFullYear()}-${deuxChiffres(d.getMonth() + 1)}-${deuxChiffres(d.getDate())}`;
  $('pub-heure').value = `${deuxChiffres(d.getHours())}:${deuxChiffres(d.getMinutes())}`;
  const envoi = pub.statut === 'envoi';
  $('envoyer-postiz').disabled = envoi || !projet.services.postiz;
  $('envoyer-postiz').textContent = pub.statut === 'envoye' ? 'Envoyer un nouveau brouillon' : 'Envoyer en brouillon';
  const msg = $('pub-message');
  msg.classList.toggle('erreur', pub.statut === 'erreur');
  if (!projet.services.postiz) msg.textContent = 'Postiz n\'est pas configuré dans le compose (ATELIER_POSTIZ_URL et ATELIER_POSTIZ_CLE).';
  else if (pub.statut === 'envoye') {
    const quand = new Date(pub.dateEnvoyee || pub.date);
    msg.textContent = `${pub.message} Daté du ${quand.toLocaleString('fr-FR', { dateStyle: 'full', timeStyle: 'short' })}.`;
  } else msg.textContent = pub.statut ? (pub.message || '') : '';
  $('pub-couverture').textContent = c.couverture.choisie ? 'Couverture : celle que tu as choisie à l\'étape 5.'
    : 'Couverture : aucune choisie, les réseaux prendront une image de la vidéo.';
}
function dateChoisie() {
  if (!$('pub-date').value) return null;
  const d = new Date(`${$('pub-date').value}T${$('pub-heure').value || '18:00'}`);
  return isNaN(d) ? null : d.toISOString();
}
$('description').addEventListener('input', (e) => sauver({ description: e.target.value }));
const zoneTextes = TextesIA.init({
  conteneur: $('zone-textes'), pid, n: () => actif, clip,
  sauver: (modif) => sauver(modif),
  vider: async () => { clearTimeout(minuterie); if (Object.keys(enAttente).length) await envoyer(); },
  appliquer: (titre, description, tags) => {
    sauver({ titre, description, tags });
    $('titre-clip').value = titre; $('description').value = description;
    afficherListe(); afficherPublication();
  },
});
$('reseaux').addEventListener('change', () => sauver({ publication: { reseaux: [...$('reseaux').querySelectorAll('input:checked')].map((b) => b.value) } }));
for (const id of ['pub-date', 'pub-heure']) $(id).addEventListener('change', () => sauver({ publication: { date: dateChoisie() } }));
$('envoyer-postiz').addEventListener('click', async () => {
  const c = clip();
  if (!(c.publication.reseaux || []).length) { toast('Coche au moins un réseau.'); return; }
  const date = dateChoisie();
  if (date && new Date(date) < new Date() && !confirm('Cette date est déjà passée. Envoyer quand même ?')) return;
  const avertir = c.couverture.base === 'image' && c.couverture.image
    ? 'Ton image est chargée comme « image à adapter », mais elle n\'est pas choisie comme couverture : les réseaux prendront une image de la vidéo.\n\nPour l\'utiliser, clique « Utiliser telle quelle comme couverture » (étape 6).\n\nEnvoyer quand même ?'
    : 'Aucune couverture choisie : les réseaux prendront une image de la vidéo. Continuer ?';
  if (!c.couverture.choisie && !confirm(avertir)) return;
  if (c.publication.statut === 'envoye' && !confirm('Un brouillon a déjà été envoyé pour cet extrait. En créer un deuxième ?')) return;
  clearTimeout(minuterie); await envoyer();
  try {
    const rep = await api(`/api/projets/${pid}/clips/${c.n}/postiz`, json('POST', { date }));
    c.publication = rep.publication;
    afficherPublication(); afficherListe(); suivre();
  } catch (err) { $('pub-message').textContent = err.message; $('pub-message').classList.add('erreur'); }
});

charger();


// ---------------------------------------------------------------- format de la vidéo finale (9:16 ou 16:9)
brancherChoix('choix-format', (v) => {
  const c = clip();
  if ((c.format || '9:16') === v) return;
  sauver({ format: v }, false, true);
  afficherClip();
  toast(v === '16:9' ? 'Format paysage 16:9 : vérifie le cadrage et la place des sous-titres.' : 'Format vertical 9:16.');
});

// ---------------------------------------------------------------- cuts visuels proposés (changements de cadre, sans retirer de temps)
function afficherPropositionsPlans() {
  const c = clip(); const ok = modifiable(c);
  const liste = ((c.propositionsPlans || {}).liste || []).slice().sort((a, b) => a.t - b.t);
  const dis = ok ? '' : 'disabled';
  $('liste-props-plans').innerHTML = liste.map((x) => `
    <div class="prop-plan" data-prop="${x.id}">
      <button class="discret temps-prop" data-act="aller" title="Aller à ce moment">${fmt(versSortie(c, x.t))}</button>
      <span class="type-prop ${x.type}">${x.type === 'resserrer' ? 'Resserrer' : 'Élargir'}</span>
      <span class="raison-prop">${echap(x.raison)}</span>
      <button class="discret" data-act="oui" title="Ajouter ce changement de cadre" ${dis}>Garder</button>
      <button class="discret" data-act="non" title="Refuser" ${dis}>✕</button>
    </div>`).join('');
  $('plans-tout-accepter').hidden = $('plans-tout-refuser').hidden = !liste.length;
  $('proposer-plans').textContent = liste.length ? 'Proposer à nouveau' : 'Proposer des cuts visuels';
  $('proposer-plans').disabled = !ok;
}
function accepterPropositions(ids) {
  const c = clip();
  const liste = (c.propositionsPlans || {}).liste || [];
  const ps = plans().map((x) => ({ ...x }));
  const zoomLarge = Number(ps[0].zoom || 1);
  for (const x of liste.filter((y) => ids.includes(y.id))) {
    let base = ps[0];
    for (const pl of ps.slice(1)) if (pl.t <= x.t + 1e-6) base = pl;
    const zoom = x.type === 'resserrer' ? Math.min(3, Math.round(zoomLarge * 1.15 * 100) / 100) : zoomLarge;
    ps.push({ ...base, t: x.t, zoom });
  }
  ps.sort((a, b) => (a.t ?? -1) - (b.t ?? -1));
  sauver({ plans: ps, propositionsPlans: { ...(c.propositionsPlans || {}), liste: liste.filter((y) => !ids.includes(y.id)) } }, false, true);
  planEdite = indexPlan(video.currentTime);
  afficherCadrage(); afficherPropositionsPlans(); afficherPistes();
}
function refuserPropositions(ids) {
  const c = clip();
  const liste = (c.propositionsPlans || {}).liste || [];
  sauver({ propositionsPlans: { ...(c.propositionsPlans || {}), liste: liste.filter((y) => !ids.includes(y.id)) } }, false, true);
  afficherPropositionsPlans(); afficherPistes();
}
$('liste-props-plans').addEventListener('click', (e) => {
  const b = e.target.closest('[data-act]'); if (!b || b.disabled) return;
  const id = b.closest('[data-prop]').dataset.prop;
  const x = ((clip().propositionsPlans || {}).liste || []).find((y) => y.id === id); if (!x) return;
  if (b.dataset.act === 'aller') { video.pause(); allerA(x.t + 0.05); lectureDansExtrait = true; }
  if (b.dataset.act === 'oui') accepterPropositions([id]);
  if (b.dataset.act === 'non') refuserPropositions([id]);
});
$('plans-tout-accepter').addEventListener('click', () => accepterPropositions(((clip().propositionsPlans || {}).liste || []).map((x) => x.id)));
$('plans-tout-refuser').addEventListener('click', () => refuserPropositions(((clip().propositionsPlans || {}).liste || []).map((x) => x.id)));
$('proposer-plans').addEventListener('click', async () => {
  const b = $('proposer-plans'); b.disabled = true; const avant = b.textContent; b.textContent = 'Lecture du texte...';
  await vider();
  try {
    const rep = await api(`/api/projets/${pid}/clips/${actif}/plans/proposer`, { method: 'POST' });
    finirRafale(clip());
    hist(actif).passe.push(instantane(clip()));  // « Annuler » peut retirer les propositions reçues
    clip().propositionsPlans = rep.propositionsPlans;
    hist(actif).avant = instantane(clip()); hist(actif).futur = [];
    afficherHistorique();
    const nb = (rep.propositionsPlans.liste || []).length;
    toast(nb ? `${nb} cut${nb > 1 ? 's' : ''} visuel${nb > 1 ? 's' : ''} proposé${nb > 1 ? 's' : ''} : garde ceux qui te plaisent.` : 'Aucun cut à proposer ici.');
  } catch (err) { toast(err.message); b.textContent = avant; }
  b.disabled = false;
  afficherPropositionsPlans(); afficherPistes();
});

// ---------------------------------------------------------------- « Mon image » est déjà une couverture finie
$('couv-telle-quelle').addEventListener('click', async () => {
  const b = $('couv-telle-quelle'); b.disabled = true;
  await vider();
  try {
    const c = await api(`/api/projets/${pid}/clips/${actif}/couverture/telle-quelle`, { method: 'POST' });
    clip().couverture = c.couverture; propositionVue = c.couverture.choisie;
    afficherCouverture(); afficherListe();
    toast('Ton image est choisie comme couverture.');
  } catch (err) { toast(err.message); }
  b.disabled = false;
});


// ---------------------------------------------------------------- « Envoyer au studio » : couper silences et tics d'un extrait YouTube
$('envoyer-studio').addEventListener('click', async () => {
  const c = clip();
  const nb = passagesDe(c).length;
  if (!confirm(`Créer un projet de montage à partir de « ${c.titre} »${nb > 1 ? ` (${nb} passages)` : ''} ?\n\n`
    + 'Le studio repère les silences, les « euh » et les faux départs, que tu acceptes ou refuses. '
    + 'Cet extrait-ci reste tel quel ; le montage arrive dans un nouveau projet.')) return;
  await vider();
  const b = $('envoyer-studio'); b.disabled = true;
  try {
    const rep = await api(`/api/projets/${pid}/clips/${c.n}/studio`, { method: 'POST' });
    location.href = `/projet/${encodeURIComponent(rep.id)}/studio`;
  } catch (e) { toast(e.message); b.disabled = false; }
});
