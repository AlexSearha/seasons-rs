// Page d'édition d'un projet : aperçu 9:16 en temps réel, sous-titres et style, vidéo, couverture, brouillon Postiz.
const pid = decodeURIComponent(location.pathname.split('/').pop());
const $ = (id) => document.getElementById(id);
const echap = (t) => String(t ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const STATUTS = { a_relire: 'À relire', en_file: 'En attente', rendu: 'Création...', pret: 'Prête', erreur: 'Erreur', ecarte: 'Écarté' };
const MARGE = 15;
const LARGEUR = 1080, HAUTEUR = 1920, MARGE_COTES = 70;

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

// ---------------------------------------------------------------- sauvegarde automatique
let enAttente = {};
let minuterie = null;
function sauver(champs, immediat = false) {
  const c = clip();
  if (!c) return;
  for (const [k, v] of Object.entries(champs)) {
    if (v && typeof v === 'object' && !Array.isArray(v) && c[k] && typeof c[k] === 'object' && !['lignes'].includes(k)) {
      c[k] = { ...c[k], ...v };
      enAttente[k] = { ...(enAttente[k] || {}), ...v };
    } else { c[k] = v; enAttente[k] = v; }
  }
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
      if (('debut' in champs || 'fin' in champs) && !Object.keys(enAttente).length) { c.lignes = rep.lignes; if (n === actif) afficherLignes(); }
    }
    $('sauvegarde').textContent = 'Enregistré';
    afficherListe(); afficherStatut();
  } catch (e) {
    $('sauvegarde').textContent = 'Échec de l\'enregistrement : ' + e.message;
  }
}
window.addEventListener('beforeunload', () => { if (Object.keys(enAttente).length) envoyer(); });

// ---------------------------------------------------------------- chargement
async function charger() {
  try { projet = await api(`/api/projets/${pid}`); } catch (e) { $('titre-projet').textContent = e.message; return; }
  document.title = `${projet.titre} - Seasons Atelier`;
  $('titre-projet').textContent = projet.titre;
  if (projet.etat !== 'a_relire') {
    $('attente-projet').hidden = false;
    $('texte-attente').innerHTML = projet.etat === 'erreur'
      ? `<span class="erreur-texte">Erreur : ${echap(projet.erreur)}</span><br><a href="/">Retour aux projets pour relancer</a>`
      : `${echap(projet.etape || projet.etat)}${projet.avancement ? ' · ' + echap(projet.avancement) : ''}`;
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
  propositionVue = null;
  afficherListe(); afficherClip();
  allerA(c.debut);
}

// ---------------------------------------------------------------- affichage général
function afficherFrise() {
  const d = projet.duree || 1;
  const blocs = projet.clips.map((c) => `<div class="bloc ${c.n === actif ? 'actif' : ''} ${c.statut === 'pret' ? 'pret' : ''} ${c.statut === 'ecarte' ? 'ecarte' : ''}"
    data-clip="${c.n}" title="${echap(c.titre)}" style="left:${(c.debut / d) * 100}%;width:${Math.max(0.4, ((c.fin - c.debut) / d) * 100)}%"></div>`).join('');
  $('frise').innerHTML = blocs + '<div class="curseur-lecture" id="curseur-lecture"></div>';
}

function afficherListe() {
  afficherFrise();
  $('liste-clips').innerHTML = projet.clips.map((c) => {
    const pub = c.publication || {};
    const etat = pub.statut === 'envoye' ? '<span class="pastille pret">Dans Postiz</span>' : `<span class="pastille ${c.statut}">${STATUTS[c.statut] || c.statut}</span>`;
    return `<div class="carte ${c.n === actif ? 'actif' : ''} ${c.statut === 'ecarte' ? 'ecarte' : ''}" data-clip="${c.n}">
      <div class="titre">${echap(c.titre)}</div>
      <div class="meta"><span>${Math.round(c.fin - c.debut)} s</span>${c.manuel ? '<span class="manuel">à la main</span>' : c.note ? `<span>note ${c.note}/10</span>` : ''}${etat}</div>
    </div>`;
  }).join('');
}

function afficherClip() {
  const c = clip();
  const ok = modifiable(c);
  $('titre-clip').value = c.titre;
  $('raison').textContent = c.raison ? `Pourquoi ce passage : ${c.raison}` : '';
  $('borne-debut').textContent = fmt(c.debut);
  $('borne-fin').textContent = fmt(c.fin);
  $('duree').textContent = `${(c.fin - c.debut).toFixed(1)} s`;
  for (const [zone, val] of [['choix-incrustation', c.langueIncrustee], ['choix-langue', langueVue]]) {
    for (const b of $(zone).querySelectorAll('button')) b.classList.toggle('actif', b.dataset.val === val);
  }
  for (const el of document.querySelectorAll('.colonne-reglages details input, .colonne-reglages details select, .colonne-reglages details button, #titre-clip')) {
    el.disabled = !ok;
  }
  planEdite = indexPlan(video.currentTime);
  afficherCadrage();
  afficherLignes();
  afficherStyle();
  afficherStatut();
  afficherCouverture();
  afficherPublication();
}

// ---------------------------------------------------------------- lignes de sous-titres
function lignesVue() { return clip().lignes[langueVue] || (clip().lignes[langueVue] = []); }

function afficherLignes() {
  const c = clip();
  const ok = modifiable(c);
  const lignes = lignesVue();
  const dedans = lignes.map((l, i) => ({ l, i })).filter(({ l }) => l.fin > c.debut && l.debut < c.fin);
  const premier = dedans.length ? dedans[0].i : lignes.findIndex((l) => l.debut >= c.debut);
  const dernier = dedans.length ? dedans[dedans.length - 1].i : premier - 1;
  const visibles = lignes.map((l, i) => ({ l, i }))
    .filter(({ l, i }) => i >= premier - 1 && i <= dernier + 1 && l.fin > c.debut - MARGE && l.debut < c.fin + MARGE);
  if (!visibles.length) {
    $('lignes').innerHTML = `<div class="vide">Aucun sous-titre ${langueVue === 'fr' ? 'en français' : 'en anglais'} pour cet extrait. Tu peux en ajouter avec le bouton ci-dessous.</div>`;
    return;
  }
  $('lignes').innerHTML = visibles.map(({ l, i }) => `
    <div class="ligne ${l.fin <= c.debut || l.debut >= c.fin ? 'hors' : ''}" data-ligne="${i}">
      <span class="horaire" data-aller="${l.debut}" title="${fmt(l.debut - c.debut)} → ${fmt(l.fin - c.debut)}">${fmt(l.debut - c.debut)}</span>
      <textarea rows="1" ${ok ? '' : 'disabled'}>${echap(l.texte)}</textarea>
      <span class="outils">
        <button class="discret" data-action="couper" title="Couper la ligne à l'endroit du curseur" ${ok ? '' : 'disabled'}>Couper</button>
        <button class="discret" data-action="joindre" title="Joindre avec la ligne suivante" ${ok ? '' : 'disabled'}>Joindre</button>
        <button class="discret" data-action="supprimer" ${ok ? '' : 'disabled'}>Suppr.</button>
      </span>
    </div>`).join('');
  for (const t of $('lignes').querySelectorAll('textarea')) ajusterHauteur(t);
}
function ajusterHauteur(t) { t.style.height = 'auto'; t.style.height = Math.max(34, t.scrollHeight + 2) + 'px'; }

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
  let l = (t >= c.debut && t < c.fin) ? lignes.find((x) => x.debut <= t && t < x.fin && x.texte.trim()) : null;
  if (!l && video.paused && exempleVisible) l = lignes.find((x) => x.fin > c.debut && x.debut < c.fin && x.texte.trim()) || { texte: 'Exemple de sous-titre' };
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

function allerA(t) {
  const c = clip();
  video.currentTime = Math.max(0, Math.min(t, (projet.duree || c.fin) - 0.05));
  fond.currentTime = video.currentTime;
}

let lectureDansExtrait = true;
function boucle() {
  try {
    const c = projet && actif !== null ? clip() : null;
    if (c) {
      if (!video.paused && lectureDansExtrait && video.currentTime >= c.fin) { video.pause(); allerA(c.debut); }
      if (Math.abs(fond.currentTime - video.currentTime) > 0.25) fond.currentTime = video.currentTime;
      const total = c.fin - c.debut;
      const pos = Math.min(Math.max(video.currentTime - c.debut, 0), total);
      $('rempli').style.width = `${(pos / total) * 100}%`;
      $('temps').textContent = `${fmt(pos)} / ${fmt(total)}`;
      $('temps-video').textContent = `${fmt(video.currentTime)} / ${fmt(projet.duree || 0)}`;
      const cur = $('curseur-lecture'); if (cur) cur.style.left = `${(video.currentTime / (projet.duree || 1)) * 100}%`;
      dessinerSousTitre();
      const k = indexPlan(video.currentTime);
      if (k !== planEdite) { planEdite = k; afficherCadrage(); } else appliquerCadrageApercu();
    }
  } finally { requestAnimationFrame(boucle); }
}
requestAnimationFrame(boucle);

video.addEventListener('play', () => { $('lire').textContent = 'Pause'; fond.play().catch(() => {}); exempleVisible = false; });
video.addEventListener('pause', () => { $('lire').textContent = 'Lire'; fond.pause(); });
$('lire').addEventListener('click', () => {
  const c = clip();
  if (video.paused) { lectureDansExtrait = video.currentTime >= c.debut - 0.05 && video.currentTime < c.fin - 0.05; video.play(); }
  else video.pause();
});
$('barre').addEventListener('click', (e) => {
  const c = clip(); const r = e.currentTarget.getBoundingClientRect();
  allerA(c.debut + (c.fin - c.debut) * ((e.clientX - r.left) / r.width));
  lectureDansExtrait = true;
});
$('frise').addEventListener('click', (e) => {
  const bloc = e.target.closest('[data-clip]');
  if (bloc && Number(bloc.dataset.clip) !== actif) { choisir(Number(bloc.dataset.clip)); return; }
  const r = $('frise').getBoundingClientRect();
  allerA((projet.duree || 0) * ((e.clientX - r.left) / r.width));
  lectureDansExtrait = false;
});
$('nouvel-extrait').addEventListener('click', async () => {
  clearTimeout(minuterie); await envoyer();
  video.pause();
  try {
    const c = await api(`/api/projets/${pid}/clips`, json('POST', { debut: video.currentTime, duree: Number($('duree-nouvel').value) }));
    projet.clips.push(c); choisir(c.n);
  } catch (e) { alert(e.message); }
});
$('supprimer-extrait').addEventListener('click', async () => {
  const c = clip();
  if (!confirm(`Supprimer « ${c.titre} » ?`)) return;
  clearTimeout(minuterie); enAttente = {};
  try { await api(`/api/projets/${pid}/clips/${c.n}`, { method: 'DELETE' }); } catch (e) { alert(e.message); return; }
  projet.clips = projet.clips.filter((x) => x.n !== c.n);
  if (projet.clips.length) choisir(projet.clips[0].n); else location.reload();
});
document.addEventListener('keydown', (e) => {
  if (e.code === 'Space' && !['TEXTAREA', 'INPUT', 'SELECT'].includes(document.activeElement.tagName)) { e.preventDefault(); $('lire').click(); }
});
window.addEventListener('resize', () => { dessinerSousTitre(); appliquerCadrageApercu(true); });

// ---------------------------------------------------------------- réglages de l'extrait
$('liste-clips').addEventListener('click', (e) => { const el = e.target.closest('[data-clip]'); if (el) choisir(Number(el.dataset.clip)); });
$('titre-clip').addEventListener('input', (e) => { sauver({ titre: e.target.value }); afficherListe(); });

function changerBornes(debut, fin) {
  debut = Math.max(0, Math.round(debut * 10) / 10);
  fin = Math.min(projet.duree, Math.round(fin * 10) / 10);
  if (fin - debut < 3) return;
  sauver({ debut, fin });
  afficherClip();
}
document.querySelectorAll('[data-borne]').forEach((b) => b.addEventListener('click', () => {
  const c = clip(); const pas = Number(b.dataset.pas);
  if (b.dataset.borne === 'debut') { changerBornes(c.debut + pas, c.fin); allerA(c.debut); }
  else { changerBornes(c.debut, c.fin + pas); allerA(Math.max(c.debut, c.fin - 3)); }
}));
$('debut-ici').addEventListener('click', () => changerBornes(video.currentTime, clip().fin));
$('fin-ici').addEventListener('click', () => changerBornes(clip().debut, video.currentTime));
$('bornes-proposees').addEventListener('click', () => { const c = clip(); changerBornes(c.debutPropose, c.finPropose); allerA(c.debut); });

function brancherChoix(zone, action) {
  $(zone).addEventListener('click', (e) => { const b = e.target.closest('button'); if (b && !b.disabled) action(b.dataset.val); });
}
brancherChoix('choix-incrustation', (v) => { sauver({ langueIncrustee: v }); if (v !== 'aucune') langueVue = v; afficherClip(); });
brancherChoix('choix-langue', (v) => { langueVue = v; afficherClip(); });
brancherChoix('choix-volume', (v) => { clip().volume = v; sauver({ volume: v }); afficherStatut(); });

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
  if (pl.cadrage !== 'centre') { video.style.cssText = ''; return; }
  const [cw, ch, x, y] = zoneRecadrage(pl);
  const s = ap.clientHeight / ch;
  video.style.cssText = `object-fit:fill;inset:auto;width:${projet.largeur * s}px;height:${projet.hauteur * s}px;left:${-x * s}px;top:${-y * s}px`;
}
function afficherCadrage() {
  const c = clip(); const ps = plans(); const pl = ps[planEdite] || ps[0]; const ok = modifiable(c);
  const nb = ps.filter((x, i) => i === 0 || (x.t > c.debut && x.t < c.fin)).length;
  $('plan-titre').textContent = nb > 1 ? `Plan ${planEdite + 1} sur ${ps.length}` : 'Cadrage';
  const [a, b] = bornesPlan(planEdite);
  $('plan-periode').textContent = nb > 1 ? `de ${fmt(a - c.debut)} à ${fmt(b - c.debut)}` : '';
  for (const btn of $('choix-cadrage').querySelectorAll('button')) { btn.classList.toggle('actif', btn.dataset.val === pl.cadrage); btn.disabled = !ok; }
  $('reglages-recadrage').hidden = pl.cadrage !== 'centre';
  for (const [id, v, txt] of [['plan-x', pl.x, `${Math.round(pl.x * 100)}`], ['plan-y', pl.y, `${Math.round(pl.y * 100)}`], ['plan-zoom', pl.zoom, `×${Number(pl.zoom).toFixed(2).replace(/\.?0+$/, '')}`]]) {
    $(id).value = v; $(id).disabled = !ok; $(`${id}-val`).textContent = txt;
  }
  $('supprimer-coupe').hidden = planEdite === 0;
  for (const id of ['couper-ici', 'supprimer-coupe', 'plan-recentrer']) $(id).disabled = !ok;
  $('marques-coupes').innerHTML = ps.slice(1).filter((x) => x.t > c.debut && x.t < c.fin)
    .map((x) => `<div class="marque-coupe" data-coupe="${x.t}" style="left:${((x.t - c.debut) / (c.fin - c.debut)) * 100}%" title="Coupe à ${fmt(x.t - c.debut)}"></div>`).join('');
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
  if (t <= c.debut + 0.3 || t >= c.fin - 0.3) { alert('Place la lecture à l\'intérieur de l\'extrait, puis coupe.'); return; }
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
$('marques-coupes').addEventListener('click', (e) => {
  const m = e.target.closest('[data-coupe]'); if (!m) return;
  e.stopPropagation(); allerA(Number(m.dataset.coupe) + 0.05);
});
// Glisser l'image dans l'aperçu pour la placer (plan en plein écran)
(() => {
  let glisse = null;
  $('apercu').addEventListener('pointerdown', (e) => {
    const c = clip(); const k = indexPlan(video.currentTime); const pl = plans()[k];
    if (!modifiable(c) || pl.cadrage !== 'centre' || e.target.closest('#sous-titre')) return;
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

const sauverLignes = () => sauver({ lignes: clip().lignes });
$('lignes').addEventListener('input', (e) => {
  if (e.target.tagName !== 'TEXTAREA') return;
  const i = Number(e.target.closest('.ligne').dataset.ligne);
  lignesVue()[i].texte = e.target.value.replace(/\n/g, ' ');
  ajusterHauteur(e.target);
  sauverLignes();
});
$('lignes').addEventListener('focusin', (e) => {
  if (e.target.tagName !== 'TEXTAREA') return;
  const l = lignesVue()[Number(e.target.closest('.ligne').dataset.ligne)];
  if (video.paused) allerA(l.debut + 0.05);
});
$('lignes').addEventListener('click', (e) => {
  const h = e.target.closest('[data-aller]');
  if (h) { allerA(Number(h.dataset.aller) + 0.05); return; }
  const b = e.target.closest('[data-action]');
  if (!b || b.disabled) return;
  const ligne = b.closest('.ligne');
  const i = Number(ligne.dataset.ligne);
  const lignes = lignesVue();
  const l = lignes[i];
  if (b.dataset.action === 'supprimer') lignes.splice(i, 1);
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
  const t = Math.max(c.debut, Math.min(video.currentTime, c.fin - 0.5));
  const suivante = lignes.find((l) => l.debut > t);
  const nouvelle = { debut: Math.round(t * 100) / 100, fin: Math.round(Math.min(t + 2.5, suivante ? suivante.debut : c.fin) * 100) / 100, texte: '' };
  lignes.splice(suivante ? lignes.indexOf(suivante) : lignes.length, 0, nouvelle);
  sauverLignes(); afficherLignes();
  const el = $('lignes').querySelector(`[data-ligne="${lignes.indexOf(nouvelle)}"] textarea`);
  if (el) el.focus();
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
  $('supprimer-extrait').hidden = !c.manuel;
  for (const b of $('choix-volume').querySelectorAll('button')) { b.classList.toggle('actif', b.dataset.val === (c.volume || 'harmonise')); b.disabled = enCours; }
  $('volume-aide').textContent = texteVolume(c.renduLe ? c.volumeInfo : null, c.volume);
  $('supprimer-extrait').disabled = enCours;
  $('progression').hidden = !enCours;
  $('progression').firstElementChild.style.width = `${Math.round((c.progression || 0) * 100)}%`;
  const msg = $('message');
  msg.classList.toggle('erreur', c.statut === 'erreur');
  msg.textContent = c.statut === 'erreur' ? `Erreur : ${c.erreur}` : c.statut === 'en_file' ? 'En attente : une seule vidéo est créée à la fois.'
    : c.statut === 'rendu' ? 'Création de la vidéo en cours...' : c.statut === 'pret' ? 'Vidéo prête. Passe à la couverture puis au brouillon.'
    : c.renduLe ? 'Modifiée depuis la dernière création : recrée la vidéo pour appliquer les changements.' : '';
  const base = `/api/projets/${pid}/clips/${c.n}`;
  $('telechargements').innerHTML = c.statut === 'pret'
    ? `<a href="${base}/final.mp4?telecharger=1">Vidéo (.mp4)</a><a href="${base}/fr.srt">Sous-titres français (.srt)</a><a href="${base}/en.srt">Sous-titres anglais (.srt)</a>` : '';
}

$('valider').addEventListener('click', async () => {
  clearTimeout(minuterie); await envoyer();
  video.pause();
  const c = clip();
  Object.assign(c, await api(`/api/projets/${pid}/clips/${c.n}/valider`, { method: 'POST' }));
  afficherListe(); afficherClip(); suivre();
});
$('ecarter').addEventListener('click', async () => {
  clearTimeout(minuterie); await envoyer();
  const c = clip();
  Object.assign(c, await api(`/api/projets/${pid}/clips/${c.n}/${c.statut === 'ecarte' ? 'restaurer' : 'ecarter'}`, { method: 'POST' }));
  afficherListe(); afficherClip();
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
  let h = 0; for (const ch of JSON.stringify(c.plans) + c.debut) h = (h * 31 + ch.charCodeAt(0)) | 0;  // change quand le cadrage change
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
  $('couv-temps').max = Math.max(0.1, c.fin - c.debut - 0.05);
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
  if (!(c.publication.reseaux || []).length) { alert('Coche au moins un réseau.'); return; }
  const date = dateChoisie();
  if (date && new Date(date) < new Date() && !confirm('Cette date est déjà passée. Envoyer quand même ?')) return;
  if (!c.couverture.choisie && !confirm('Aucune couverture choisie : les réseaux prendront une image de la vidéo. Continuer ?')) return;
  if (c.publication.statut === 'envoye' && !confirm('Un brouillon a déjà été envoyé pour cet extrait. En créer un deuxième ?')) return;
  clearTimeout(minuterie); await envoyer();
  try {
    const rep = await api(`/api/projets/${pid}/clips/${c.n}/postiz`, json('POST', { date }));
    c.publication = rep.publication;
    afficherPublication(); afficherListe(); suivre();
  } catch (err) { $('pub-message').textContent = err.message; $('pub-message').classList.add('erreur'); }
});

charger();
