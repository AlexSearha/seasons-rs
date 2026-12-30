// Page d'un projet « écran de composition » : analyse, extrait, réglages, vidéo, couverture, brouillon Postiz.
const $ = (id) => document.getElementById(id);
const pid = decodeURIComponent(location.pathname.split('/').pop());
let projet = null, clip = null, courbes = null, temps = 0;
let mode = null;                      // null | 'zone' | 'tete'
let zoneEdition = null;               // [x0, y0, x1, y1] en fractions pendant la modification
let enAttente = {}, minuterieSauve = null, minuterieApercu = null, minuterieSuivi = null;

async function api(url, options = {}) {
  const r = await fetch(url, options);
  if (r.status === 401) { location.href = '/connexion?suite=' + encodeURIComponent(location.pathname); throw new Error('Connexion requise'); }
  const rep = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(rep.erreur || `Erreur ${r.status}`);
  return rep;
}
const json = (corps) => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(corps) });
const horloge = (s) => { s = Math.max(0, s || 0); const m = Math.floor(s / 60); return `${m}:${(s - m * 60).toFixed(1).padStart(4, '0')}`; };
const secondes = (t) => { const m = String(t).trim().match(/^(?:(\d+):)?(\d+(?:[.,]\d+)?)$/); return m ? (+(m[1] || 0)) * 60 + parseFloat(m[2].replace(',', '.')) : NaN; };

// ---------------------------------------------------------------- chargement et suivi
let numero = +(new URLSearchParams(location.search).get('extrait') || 0);
const clipCourant = (p) => p.clips.find((c) => c.n === numero) || p.clips[0];
async function charger() {
  [projet, reglagesGlobaux] = await Promise.all([api(`/api/projets/${encodeURIComponent(pid)}`), api('/api/reglages')]);
  clip = clipCourant(projet); numero = clip.n;
  afficherOnglets(); afficherRecettes();
  document.title = `${projet.titre} · Seasons Atelier`;
  $('titre-projet').textContent = projet.titre;
  if (projet.analyseEcran.statut === 'pret' && !courbes?.pret) courbes = await api(`/api/projets/${encodeURIComponent(pid)}/ecran/analyse`);
  afficherTout();
  initHistorique();
  suivre();
  if (projet.analyseEcran.statut === 'pret') chargerMesures();
}

function suivre() {
  clearTimeout(minuterieSuivi);
  const occupe = ['attente', 'analyse'].includes(projet.analyseEcran.statut) || ['en_file', 'rendu'].includes(clip.statut)
    || clip.publication?.statut === 'envoi' || clip.couverture?.statut === 'generation';
  if (!occupe) return;
  minuterieSuivi = setTimeout(async () => {
    const avant = projet.analyseEcran.statut;
    const p = await api(`/api/projets/${encodeURIComponent(pid)}`).catch(() => null);
    if (p) {
      projet = p;
      const local = clip; clip = { ...clipCourant(p), ...pickLocal(local) };
      if (avant !== 'pret' && p.analyseEcran.statut === 'pret') {
        courbes = await api(`/api/projets/${encodeURIComponent(pid)}/ecran/analyse`);
        afficherTout(); demanderApercu();
      } else { afficherAnalyse(); afficherVideo(); afficherPostiz(); afficherCouverture(); }
    }
    suivre();
  }, 2000);
}
// garde les champs modifiés pas encore enregistrés
const pickLocal = (c) => Object.fromEntries(Object.keys(enAttente).map((k) => [k, c[k]]));

function afficherTout() {
  afficherOnglets(); afficherAnalyse(); afficherExtrait(); afficherReglages(); afficherVideo(); afficherCouverture(); afficherPostiz();
  const t = $('temps'); t.max = projet.duree.toFixed(1);
  if (!temps) { temps = Math.min(projet.duree, clip.debut + Math.min(5, (clip.fin - clip.debut) / 3)); t.value = temps; }
  changerTemps(temps, false);
}

// ---------------------------------------------------------------- 1. analyse
function afficherAnalyse() {
  const ae = projet.analyseEcran;
  const encours = ['attente', 'analyse'].includes(ae.statut);
  $('analyse-etat').textContent = ae.statut === 'erreur' ? ae.message : encours ? `${ae.message}…` :
    `${ae.message} Tête de lecture suivie sur ${Math.round((ae.suivi || 0) * 100)} % de la vidéo` +
    (ae.pages?.length ? `, ${ae.pages.length} changement${ae.pages.length > 1 ? 's' : ''} de page.` : '.');
  $('analyse-etat').classList.toggle('erreur', ae.statut === 'erreur' || (ae.statut === 'pret' && ae.suivi < 0.3));
  $('analyse-barre').hidden = !encours;
  $('analyse-barre').firstElementChild.style.width = `${Math.round((ae.progression || 0) * 100)}%`;
  ['b-zone', 'b-tete', 'b-auto'].forEach((id) => { $(id).disabled = encours; });
  $('analyse-controle').hidden = !encours && ae.statut !== 'erreur';
  $('b-annuler-analyse').hidden = !encours; $('b-annuler-analyse').disabled = false;
  $('b-reprendre-analyse').hidden = ae.statut !== 'erreur';
  $('b-auto').hidden = !ae.zone && !ae.couleur;
  dessinerZone(); dessinerGraphique();
}

function zoneActuelle() {
  if (zoneEdition) return zoneEdition;
  if (courbes?.zone) return courbes.zone;
  return projet.analyseEcran.zone || projet.analyseEcran.zoneAuto;
}

function dessinerZone() {
  const z = zoneActuelle(), el = $('zone');
  el.hidden = !z;
  if (z) Object.assign(el.style, { left: `${z[0] * 100}%`, top: `${z[1] * 100}%`, width: `${(z[2] - z[0]) * 100}%`, height: `${(z[3] - z[1]) * 100}%` });
  el.classList.toggle('modifiable', mode === 'zone');
  dessinerFamilles();
  // tête de lecture trouvée à cet instant
  const m = $('marque-tete');
  const i = courbes?.pret ? Math.round(temps * courbes.fps / courbes.pas) : -1;
  const x = i >= 0 ? courbes.x[Math.min(i, courbes.x.length - 1)] : null;
  m.hidden = x == null;
  if (x != null) m.style.left = `${x * 100}%`;
}

function dessinerGraphique() {
  const cv = $('graphique'), ctx = cv.getContext('2d');
  cv.width = cv.clientWidth * devicePixelRatio; cv.height = 110 * devicePixelRatio;
  ctx.scale(devicePixelRatio, devicePixelRatio);
  const W = cv.clientWidth, H = 110, d = projet.duree;
  ctx.clearRect(0, 0, W, H);
  // extrait choisi
  ctx.fillStyle = 'rgba(224,122,46,0.10)';
  ctx.fillRect(clip.debut / d * W, 0, (clip.fin - clip.debut) / d * W, H);
  if (courbes?.pret) {
    const n = courbes.x.length, dt = courbes.pas / courbes.fps;
    ctx.beginPath(); ctx.moveTo(0, H);
    courbes.energie.forEach((e, i) => ctx.lineTo(i * dt / d * W, H - e * H * 0.45));
    ctx.lineTo(n * dt / d * W, H); ctx.fillStyle = 'rgba(156,154,146,0.25)'; ctx.fill();
    ctx.fillStyle = '#e07a2e';
    courbes.x.forEach((x, i) => { if (x != null) ctx.fillRect(i * dt / d * W, (1 - x) * (H - 6) + 2, 2, 2); });
    ctx.strokeStyle = 'rgba(236,235,230,0.35)'; ctx.setLineDash([3, 3]);
    (projet.analyseEcran.pages || []).forEach((t) => { ctx.beginPath(); ctx.moveTo(t / d * W, 0); ctx.lineTo(t / d * W, H); ctx.stroke(); });
    ctx.setLineDash([]);
    ctx.fillStyle = '#e07a2e';
    plans().slice(1).forEach((p) => ctx.fillRect(p.t / d * W - 1, 0, 2, H));
  }
  ctx.fillStyle = '#ecebe6'; ctx.fillRect(temps / d * W - 1, 0, 2, H);
}

$('graphique').addEventListener('click', (e) => {
  const r = e.target.getBoundingClientRect();
  changerTemps((e.clientX - r.left) / r.width * projet.duree);
});
$('temps').addEventListener('input', (e) => changerTemps(+e.target.value));

let minuterieImage = null;
function changerTemps(t, apercu = true) {
  temps = Math.max(0, Math.min(projet.duree - 0.1, t));
  $('temps').value = temps; $('temps-texte').textContent = horloge(temps);
  clearTimeout(minuterieImage);
  minuterieImage = setTimeout(() => { $('image-source').src = `/api/projets/${encodeURIComponent(pid)}/ecran/image.jpg?t=${temps.toFixed(1)}`; }, 120);
  dessinerZone(); dessinerGraphique();
  if (clip && courbes) { const k = planA(temps); if (k !== planChoisi && document.activeElement?.id === 'temps') planChoisi = k; afficherPlans(); afficherTextes(); }
  if (apercu) demanderApercu();
}

// modifier la zone : on tire les coins
$('b-zone').addEventListener('click', () => {
  if (mode === 'zone') { mode = null; zoneEdition = null; $('b-zone').textContent = 'Modifier la zone'; $('b-relancer').hidden = true; dessinerZone(); return; }
  mode = 'zone'; zoneEdition = [...(zoneActuelle() || [0.05, 0.05, 0.95, 0.95])];
  $('b-zone').textContent = 'Annuler'; $('b-relancer').hidden = false;
  $('aide-analyse').textContent = 'Tire les coins de la zone pour ne garder que la partie utile de l\'écran (sans les menus ni la barre de transport), puis relance l\'analyse.';
  dessinerZone();
});
document.querySelectorAll('.poignee').forEach((pg) => pg.addEventListener('pointerdown', (e) => {
  if (mode !== 'zone') return;
  e.preventDefault(); pg.setPointerCapture(e.pointerId);
  const r = $('cadre-source').getBoundingClientRect(), coin = pg.dataset.coin;
  const bouger = (ev) => {
    const fx = Math.max(0, Math.min(1, (ev.clientX - r.left) / r.width)), fy = Math.max(0, Math.min(1, (ev.clientY - r.top) / r.height));
    const z = zoneEdition;
    if (coin.includes('w')) z[0] = Math.min(fx, z[2] - 0.05); else z[2] = Math.max(fx, z[0] + 0.05);
    if (coin.includes('n')) z[1] = Math.min(fy, z[3] - 0.05); else z[3] = Math.max(fy, z[1] + 0.05);
    dessinerZone();
  };
  pg.addEventListener('pointermove', bouger);
  pg.addEventListener('pointerup', () => pg.removeEventListener('pointermove', bouger), { once: true });
}));

// indiquer la tête de lecture : un clic dessus
$('b-tete').addEventListener('click', () => {
  mode = mode === 'tete' ? null : 'tete';
  $('b-tete').textContent = mode === 'tete' ? 'Annuler' : 'Indiquer la tête de lecture';
  $('cadre-source').classList.toggle('viseur', mode === 'tete');
  $('aide-analyse').textContent = mode === 'tete' ? 'Choisis un instant où la tête de lecture est visible, puis clique pile dessus dans l\'image.'
    : 'La zone orange est la partie de l\'écran filmée par la caméra. La ligne orange est la tête de lecture trouvée à cet instant.';
});
$('image-source').addEventListener('click', async (e) => {
  if (mode !== 'tete') return;
  const r = e.target.getBoundingClientRect();
  mode = null; $('b-tete').textContent = 'Indiquer la tête de lecture'; $('cadre-source').classList.remove('viseur');
  await relancerAnalyse({ clic: { t: temps, x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height } });
});
$('b-relancer').addEventListener('click', () => relancerAnalyse({ zone: zoneEdition }));
$('b-reprendre-analyse').addEventListener('click', () => relancerAnalyse({}));
$('b-annuler-analyse').addEventListener('click', async (e) => {
  e.target.disabled = true;
  try { projet.analyseEcran = await api(`/api/projets/${encodeURIComponent(pid)}/ecran/annuler`, json({})); afficherAnalyse(); afficherVideo(); }
  catch (err) { alert(err.message); e.target.disabled = false; }
});
$('b-annuler-video').addEventListener('click', async (e) => {
  e.target.disabled = true;
  try { const c = await api(`/api/projets/${encodeURIComponent(pid)}/clips/${numero}/annuler`, json({})); Object.assign(clip, c); afficherVideo(); }
  catch (err) { alert(err.message); e.target.disabled = false; }
});
$('b-auto').addEventListener('click', () => relancerAnalyse({ automatique: true }));

async function relancerAnalyse(corps) {
  try {
    await api(`/api/projets/${encodeURIComponent(pid)}/ecran/analyse`, json(corps));
    mode = null; zoneEdition = null; courbes = null;
    $('b-zone').textContent = 'Modifier la zone'; $('b-relancer').hidden = true;
    await charger();
  } catch (err) { alert(err.message); }
}

// ---------------------------------------------------------------- 2. extrait
function afficherExtrait() {
  $('debut').value = horloge(clip.debut); $('fin').value = horloge(clip.fin);
  $('duree-extrait').textContent = `Durée : ${horloge(clip.fin - clip.debut)}`;
}
function majExtrait(debut, fin) {
  debut = Math.max(0, Math.min(projet.duree - 3, debut)); fin = Math.max(debut + 3, Math.min(projet.duree, fin));
  clip.debut = debut; clip.fin = fin; sauver({ debut, fin }); afficherExtrait(); dessinerGraphique(); demanderApercu();
}
$('debut').addEventListener('change', () => { const v = secondes($('debut').value); isNaN(v) ? afficherExtrait() : majExtrait(v, clip.fin); });
$('fin').addEventListener('change', () => { const v = secondes($('fin').value); isNaN(v) ? afficherExtrait() : majExtrait(clip.debut, v); });
$('b-debut').addEventListener('click', () => majExtrait(temps, clip.fin));
$('b-fin').addEventListener('click', () => majExtrait(clip.debut, temps));

// ---------------------------------------------------------------- 3. réglages
// ---------------------------------------------------------------- plans (montage)
const SCENES = {
  statique: { nom: 'Statique lumineux', fixe: true, aide: 'La page reste fixe sur un fond de nuit ; les notes s\'allument au passage de la tête.' },
  lanterne: { nom: 'Lanterne', fixe: true, aide: 'Toute la page dans la nuit ; une lumière vacillante suit la tête de lecture.' },
  archive: { nom: 'Archive', fixe: true, aide: 'Parchemin, encre brune, bords brûlés, crayon rouge et travelling très lent.' },
  braises: { nom: 'Braises', fixe: true, aide: 'Des escarbilles s\'envolent des notes jouées, plus nombreuses quand la musique monte.' },
  camera: { nom: 'Caméra qui suit', fixe: false, aide: 'La caméra d\'origine : elle suit la tête, zoome avec la musique et bascule.' },
  survol: { nom: 'Survol', fixe: false, aide: 'Vol rasant au-dessus de la page, derrière la tête de lecture.' },
  orbite: { nom: 'Orbite', fixe: false, aide: 'La caméra tourne lentement autour de la tête de lecture.' },
  strates: { nom: 'Strates', fixe: false, aide: 'Chaque famille d\'instruments sur son propre plan, en profondeur. Trace les familles pour un meilleur effet.' },
  epaule: { nom: 'Épaule', fixe: false, aide: 'Caméra à l\'épaule : tremblement et roulis, secousses sur les attaques. Pour les passages intenses.' },
};
const TROIS_D = ['survol', 'orbite', 'strates', 'epaule'];
const TRANSITIONS = { cut: 'cut', fondu: 'fondu', flash: 'flash', glisse: 'glissé' };
let planChoisi = 0;
function plans() {
  const r = clip.ecran;
  if (!Array.isArray(r.plans) || !r.plans.length) r.plans = [{ t: null, scene: r.mode === 'camera' ? 'camera' : 'statique', intensite: 1, transition: 'cut' }];
  return r.plans;
}
const debutPlan = (p) => (p.t == null ? clip.debut : p.t);
function planA(t) {
  const l = plans(); let n = 0;
  l.forEach((p, k) => { if (k && t >= p.t) n = k; });
  return n;
}
function sauverPlans() {
  const l = plans().filter((p, k) => k === 0 || (p.t > clip.debut + 0.3 && p.t < clip.fin - 0.3));
  l.sort((a, b) => (a.t == null ? -1 : b.t == null ? 1 : a.t - b.t));
  l[0].t = null;
  clip.ecran.plans = l;
  planChoisi = Math.min(planChoisi, l.length - 1);
  majReglage({ plans: l });
}
function afficherPlans() {
  if (!clip) return;
  const l = plans(), d = Math.max(0.1, clip.fin - clip.debut), fr = $('frise-plans');
  const pc = (t) => `${Math.max(0, Math.min(100, (t - clip.debut) / d * 100))}%`;
  let html = l.map((p, k) => {
    const a = debutPlan(p), b = k + 1 < l.length ? l[k + 1].t : clip.fin, sc = SCENES[p.scene] || SCENES.statique;
    const entree = k ? ` · ${TRANSITIONS[p.transition] || 'cut'}` : '';
    const bulle = (p.raison || '').replace(/[&<>"]/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[ch]));
    return `<div class="plan ${sc.fixe ? 'fixe' : 'cam'}${k === planChoisi ? ' choisi' : ''}" data-plan="${k}" title="${bulle}" style="left:calc(${pc(a)} + 1px);width:calc(${(b - a) / d * 100}% - 2px)">${sc.nom}<small>${horloge(a - clip.debut)}${entree}</small></div>`;
  }).join('');
  html += (courbes?.reperes || []).filter((r) => r.t > clip.debut && r.t < clip.fin)
    .map((r) => `<div class="repere ${r.type}" style="left:${pc(r.t)}" title="${r.type === 'page' ? 'Changement de page' : 'La musique monte'}"></div>`).join('');
  html += (mesuresMusique || []).filter((t) => t > clip.debut && t < clip.fin)
    .map((t) => `<div class="mesure" style="left:${pc(t)}"></div>`).join('');
  html += `<div class="curseur" style="left:${pc(temps)}"></div>`;
  fr.innerHTML = html;
  const p = l[planChoisi], sc = SCENES[p.scene] || SCENES.statique;
  document.querySelectorAll('[data-scene]').forEach((b) => b.classList.toggle('actif', b.dataset.scene === p.scene));
  $('plan-intensite').value = p.intensite ?? 1;
  $('plan-transition-champ').hidden = planChoisi === 0;
  const prec = planChoisi > 0 ? l[planChoisi - 1] : null;
  $('plan-transition').querySelectorAll('button').forEach((b) => {
    b.classList.toggle('actif', b.dataset.val === (p.transition || 'cut'));
    b.disabled = b.dataset.val === 'glisse' && !(prec && TROIS_D.includes(prec.scene) && TROIS_D.includes(p.scene));
  });
  $('plan-aide').textContent = p.raison ? `Montage auto : ${p.raison}` : sc.aide + (p.transition === 'glisse' && planChoisi ? ' Entrée en glissé : la caméra passe d\'un plan à l\'autre sans couper.' : '');
  $('plan-info').textContent = `Plan ${planChoisi + 1} sur ${l.length}, de ${horloge(debutPlan(p) - clip.debut)} à ${horloge((planChoisi + 1 < l.length ? l[planChoisi + 1].t : clip.fin) - clip.debut)}`;
  $('b-suppr-plan').hidden = l.length < 2;
}
$('frise-plans').addEventListener('click', (e) => {
  const r = $('frise-plans').getBoundingClientRect();
  const t = clip.debut + (e.clientX - r.left) / r.width * (clip.fin - clip.debut);
  planChoisi = planA(t);
  changerTemps(t);
  afficherPlans();
  afficherTextes();
});
$('b-couper').addEventListener('click', () => {
  let t = temps;
  if (t <= clip.debut + 0.3 || t >= clip.fin - 0.3) { $('plan-info').textContent = 'Choisis un instant à l\'intérieur de l\'extrait (curseur Instant ou clic sur la frise).'; return; }
  const proche = (courbes?.reperes || []).find((r) => Math.abs(r.t - t) < 0.35);   // aimanté sur un repère proche
  if (proche) t = proche.t;
  else if (mesuresMusique?.length) {                                                  // sinon sur le début de mesure le plus proche
    const m = mesuresMusique.reduce((a, b) => (Math.abs(b - t) < Math.abs(a - t) ? b : a));
    if (Math.abs(m - t) < 0.8) t = m;
  }
  const l = plans();
  if (l.some((p) => p.t != null && Math.abs(p.t - t) < 0.3)) return;
  const n = planA(t), avant = l[n];
  const suivante = avant.scene === 'survol' ? 'orbite' : 'survol';
  l.push({ t: Math.round(t * 100) / 100, scene: suivante, intensite: 1, transition: TROIS_D.includes(avant.scene) ? 'glisse' : 'fondu' });
  sauverPlans();
  planChoisi = planA(t + 0.01);
  afficherReglages();
});
$('b-suppr-plan').addEventListener('click', () => {
  const l = plans();
  if (l.length < 2) return;
  if (planChoisi === 0) { l.splice(1, 1); } else { l.splice(planChoisi, 1); planChoisi -= 1; }
  sauverPlans(); afficherReglages();
});
document.querySelectorAll('[data-scene]').forEach((b) => b.addEventListener('click', () => {
  const l = plans(), p = l[planChoisi];
  p.scene = b.dataset.scene; p.raison = null;
  if (p.transition === 'glisse' && !(planChoisi > 0 && TROIS_D.includes(l[planChoisi - 1].scene) && TROIS_D.includes(p.scene))) p.transition = 'fondu';
  const suiv = l[planChoisi + 1];
  if (suiv && suiv.transition === 'glisse' && !(TROIS_D.includes(p.scene) && TROIS_D.includes(suiv.scene))) suiv.transition = 'fondu';
  sauverPlans(); afficherReglages();
  if (debutPlan(p) > temps || temps >= (suiv ? suiv.t : clip.fin)) changerTemps(debutPlan(p) + 0.5);
}));
$('plan-intensite').addEventListener('change', (e) => { plans()[planChoisi].intensite = +e.target.value; sauverPlans(); });
$('plan-transition').addEventListener('click', (e) => {
  const b = e.target.closest('button'); if (!b || b.disabled) return;
  plans()[planChoisi].transition = b.dataset.val; sauverPlans(); afficherPlans();
});
// couleurs des familles (comme dans le rendu), de haut en bas
const FAMILLES = {
  braise: ['#c9a227', '#e07a2e', '#b8432c', '#e8963c', '#e1af78'],
  cendre: ['#d8d0c4'],
  sang: ['#d7be96', '#be463c', '#a03228', '#c86e5a'],
};
function afficherReglages() {
  const r = clip.ecran;
  if (r.vue !== 'partition') r.vue = 'pianoroll';
  r.mode = r.mode || 'camera';
  document.querySelectorAll('[data-reglage]').forEach((z) => z.querySelectorAll('button').forEach((b) => b.classList.toggle('actif', b.dataset.val === r[z.dataset.reglage])));
  // réglages communs affichés selon les scènes utilisées dans les plans
  const utilisees = new Set(plans().map((p) => p.scene));
  const avecCamera = utilisees.has('camera'), avecAutres = [...utilisees].some((s) => s !== 'camera');
  document.querySelectorAll('[data-mode]').forEach((el) => { el.hidden = el.dataset.mode === 'camera' ? !avecCamera : !avecAutres; });
  afficherPlans();
  afficherTextes();
  if (document.activeElement !== $('r-titre')) $('r-titre').value = r.titre;
  if (document.activeElement !== $('r-sous-titre')) $('r-sous-titre').value = r.sousTitre;
  $('r-mouvement').value = r.mouvement; $('r-zoom').value = r.zoom; $('r-flou').value = r.flou; $('r-tete').checked = r.teteVisible;
  $('r-lueur').value = r.lueur ?? 1; $('r-traine').value = r.traine ?? 1; $('r-respiration').checked = !!r.respiration;
  $('cadre-apercu').classList.toggle('paysage', r.format === '16:9');
  const n = (r.familles || []).length + 1;
  $('aide-familles').textContent = modeFamilles ? 'Clique dans la zone pour ajouter une séparation entre deux familles, glisse-la pour l\'ajuster, double-clique pour la retirer.'
    : r.ambiance === 'cendre' ? 'L\'ambiance Cendre n\'utilise qu\'une couleur.' : n > 1 ? `${n} familles, une couleur chacune.` : 'Une seule couleur pour toute la page.';
  $('b-familles').textContent = modeFamilles ? 'Terminer' : 'Tracer les familles';
  afficherSon();
  $('volume-aide').textContent = texteVolume(clip.renduLe ? clip.volumeInfo : null, r.volume);
  dessinerFamilles();
}
function majReglage(modif, cle = null) {
  reglagesVersion += 1;
  if (animeFichier) afficherAnime({ statut: 'pret', fichier: animeFichier, debut: clip.debut, fin: clip.fin });
  clip.ecran = { ...clip.ecran, ...modif };
  if (('plans' in modif || 'textes' in modif) && !enRestauration) noterEtat(cle);
  sauver({ ecran: clip.ecran }); afficherReglages(); demanderApercu();
}
document.querySelectorAll('[data-reglage]').forEach((z) => z.addEventListener('click', (e) => {
  const b = e.target.closest('button'); if (b) majReglage({ [z.dataset.reglage]: b.dataset.val });
}));
$('r-titre').addEventListener('input', (e) => majReglage({ titre: e.target.value }));
$('r-sous-titre').addEventListener('input', (e) => majReglage({ sousTitre: e.target.value }));
['mouvement', 'zoom', 'flou', 'lueur', 'traine'].forEach((k) => $(`r-${k}`).addEventListener('change', (e) => majReglage({ [k]: +e.target.value })));
$('r-respiration').addEventListener('change', (e) => majReglage({ respiration: e.target.checked }));

// ---------------------------------------------------------------- textes incrustés
let texteChoisi = null;   // l'objet texte sélectionné (garde la sélection si la liste est retriée)
const nouvelId = () => Math.random().toString(36).slice(2, 10).padEnd(8, '0');
let dernierTexteAffiche = null;
function textes() {
  if (!Array.isArray(clip.ecran.textes)) clip.ecran.textes = [];
  clip.ecran.textes.forEach((x) => { if (!x.id) x.id = nouvelId(); });   // textes créés avant les identifiants
  return clip.ecran.textes;
}
// le texte sélectionné, retrouvé par son identifiant si la liste a été rechargée depuis le serveur entre-temps
function texteCourant() {
  if (texteChoisi && !textes().includes(texteChoisi)) {
    const id = texteChoisi.id;
    texteChoisi = (id && textes().find((x) => x.id === id)) || null;
  }
  return texteChoisi;
}
function sauverTextes(cle = null) {
  clip.ecran.textes = textes().slice().sort((a, b) => a.t - b.t);
  majReglage({ textes: clip.ecran.textes }, cle);
}
function afficherTextes() {
  if (!clip) return;
  const l = textes(), d = Math.max(0.1, clip.fin - clip.debut), fr = $('frise-textes');
  texteCourant();
  const pc = (t) => Math.max(0, Math.min(100, (t - clip.debut) / d * 100));
  fr.innerHTML = l.map((x, k) => {
    const a = pc(x.t), b = pc(x.t + x.duree);
    if (b <= 0 || a >= 100) return '';
    const libelle = (x.texte || x.surtitre || '').replace(/[&<>"]/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[ch]));
    return `<div class="plan texte${x === texteChoisi ? ' choisi' : ''}" data-texte="${k}" style="left:calc(${a}% + 1px);width:calc(${b - a}% - 2px)">${libelle}</div>`;
  }).join('') + `<div class="curseur" style="left:${pc(temps)}%"></div>`;
  const x = texteChoisi;
  $('reglages-texte').hidden = !x; $('b-texte-suppr').hidden = !x; $('b-texte-caler').hidden = !x;
  $('texte-info').textContent = x ? `De ${horloge(x.t - clip.debut)} à ${horloge(x.t + x.duree - clip.debut)}`
    : l.length ? 'Clique sur un texte pour le modifier.' : 'Choisis un instant (curseur ou clic sur la frise), puis ajoute un texte.';
  if (!x) return;
  if (document.activeElement !== $('tx-surtitre')) $('tx-surtitre').value = x.surtitre || '';
  if (document.activeElement !== $('tx-texte')) $('tx-texte').value = x.texte || '';
  if (x.id !== dernierTexteAffiche) { dernierTexteAffiche = x.id; messagePeriode('Temps depuis le début de l\'extrait (minutes:secondes). Entrée pour valider.'); }
  if (document.activeElement !== $('tx-debut')) $('tx-debut').value = horloge(x.t - clip.debut);
  if (document.activeElement !== $('tx-fin')) $('tx-fin').value = horloge(x.t + x.duree - clip.debut);
  $('tx-position').querySelectorAll('button').forEach((b) => b.classList.toggle('actif', b.dataset.val === (x.position || 'bas')));
}
$('frise-textes').addEventListener('click', (e) => {
  const bloc = e.target.closest('[data-texte]');
  if (bloc) {
    texteChoisi = textes()[+bloc.dataset.texte];
    changerTemps(texteChoisi.t + Math.min(1.2, texteChoisi.duree / 2));
  } else {
    const r = $('frise-textes').getBoundingClientRect();
    texteChoisi = null;
    changerTemps(clip.debut + (e.clientX - r.left) / r.width * (clip.fin - clip.debut));
  }
  afficherTextes();
});
$('b-texte-ajouter').addEventListener('click', () => {
  if (temps < clip.debut || temps > clip.fin - 1) { $('texte-info').textContent = 'Choisis un instant à l\'intérieur de l\'extrait.'; return; }
  const t = Math.round(temps * 100) / 100;
  const dessus = textes().find((y) => t >= y.t && t < y.t + y.duree);
  if (dessus) { $('texte-info').textContent = `Il y a déjà un texte à cet instant (« ${(dessus.texte || dessus.surtitre).slice(0, 30)} »). Choisis un instant libre.`; return; }
  const suivant = textes().filter((y) => y.t > t).sort((a, b) => a.t - b.t)[0];
  const place = Math.min(clip.fin, suivant ? suivant.t : clip.fin) - t;
  if (place < 1) { $('texte-info').textContent = 'Pas assez de place avant le texte suivant (1 seconde au moins).'; return; }
  const x = { id: nouvelId(), t, duree: Math.round(Math.min(4, place) * 100) / 100, surtitre: '', texte: 'Nouveau texte', position: 'bas' };
  textes().push(x); texteChoisi = x; sauverTextes();
  changerTemps(x.t + 1.2);
  setTimeout(() => { $('tx-texte').focus(); $('tx-texte').select(); }, 50);
});
$('b-texte-caler').addEventListener('click', () => {
  if (!texteCourant()) return;
  const debut = Math.round(temps * 100) / 100;
  changerPeriode(texteChoisi, debut, Math.min(clip.fin, debut + texteChoisi.duree));
});
$('b-texte-suppr').addEventListener('click', () => {
  if (!texteCourant()) return;
  clip.ecran.textes = textes().filter((x) => x !== texteChoisi); texteChoisi = null; sauverTextes();
});
$('tx-surtitre').addEventListener('input', (e) => { if (texteCourant()) { texteChoisi.surtitre = e.target.value; sauverTextes(`surtitre:${texteChoisi.id}`); } });
$('tx-texte').addEventListener('input', (e) => { if (texteCourant()) { texteChoisi.texte = e.target.value; sauverTextes(`texte:${texteChoisi.id}`); } });
// période d'un texte : début et fin modifiables, refusée si elle chevauche un autre texte (on remet l'ancienne)
function chevauchement(x, debut, fin) {
  return textes().find((y) => y !== x && debut < y.t + y.duree - 0.01 && fin > y.t + 0.01) || null;
}
function messagePeriode(texte, erreur = false) {
  $('tx-periode-info').textContent = texte;
  $('tx-periode-info').classList.toggle('erreur', erreur);
}
function changerPeriode(x, debut, fin) {
  // renvoie true si la période est acceptée ; sinon remet les champs comme avant et explique pourquoi
  const remettre = (raison) => {
    $('tx-debut').value = horloge(x.t - clip.debut); $('tx-fin').value = horloge(x.t + x.duree - clip.debut);
    messagePeriode(`${raison} Période remise comme avant.`, true);
    return false;
  };
  if (isNaN(debut) || isNaN(fin)) return remettre('Format non reconnu (ex. 0:05.0 ou 5).');
  debut = Math.round(debut * 100) / 100; fin = Math.round(fin * 100) / 100;
  if (debut < clip.debut - 0.001 || fin > clip.fin + 0.001) return remettre(`La période doit rester dans l'extrait (0:00.0 à ${horloge(clip.fin - clip.debut)}).`);
  if (fin - debut < 1) return remettre('Un texte doit rester au moins 1 seconde.');
  if (fin - debut > 30) return remettre('Un texte ne peut pas dépasser 30 secondes.');
  const autre = chevauchement(x, debut, fin);
  if (autre) {
    const nom = (autre.texte || autre.surtitre || 'sans titre').slice(0, 40);
    return remettre(`Chevauche le texte « ${nom} » (${horloge(autre.t - clip.debut)} → ${horloge(autre.t + autre.duree - clip.debut)}).`);
  }
  x.t = debut; x.duree = Math.round((fin - debut) * 100) / 100;
  $('tx-debut').value = horloge(x.t - clip.debut); $('tx-fin').value = horloge(x.t + x.duree - clip.debut);
  messagePeriode(`Affiché de ${horloge(debut - clip.debut)} à ${horloge(fin - clip.debut)} (${String(x.duree).replace('.', ',')} s).`);
  sauverTextes();
  return true;
}
function validerPeriode() {
  if (!texteCourant()) return;
  const d = secondes($('tx-debut').value), f = secondes($('tx-fin').value);
  if (d === texteChoisi.t - clip.debut && f === texteChoisi.t + texteChoisi.duree - clip.debut) return;
  if (changerPeriode(texteChoisi, clip.debut + d, clip.debut + f)) changerTemps(texteChoisi.t + Math.min(1.2, texteChoisi.duree / 2));
}
['tx-debut', 'tx-fin'].forEach((id) => {
  $(id).addEventListener('change', validerPeriode);
  $(id).addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); validerPeriode(); } });
});
$('tx-position').addEventListener('click', (e) => {
  const b = e.target.closest('button'); if (!b || !texteCourant()) return;
  texteChoisi.position = b.dataset.val; sauverTextes();
});

// ---------------------------------------------------------------- familles d'instruments (style statique)
let modeFamilles = false;
function dessinerFamilles() {
  const el = $('familles'), z = zoneActuelle(), r = clip?.ecran;
  if (!r) return;
  const visible = r.mode === 'statique' && !!z && (modeFamilles || (r.familles || []).length > 0);
  el.hidden = !visible;
  if (!visible) return;
  Object.assign(el.style, { left: `${z[0] * 100}%`, top: `${z[1] * 100}%`, width: `${(z[2] - z[0]) * 100}%`, height: `${(z[3] - z[1]) * 100}%` });
  el.classList.toggle('modifiable', modeFamilles);
  const coupes = [...(r.familles || [])].sort((a, b) => a - b);
  const bornes = [0, ...coupes, 1];
  const couleurs = FAMILLES[r.ambiance] || FAMILLES.braise;
  el.innerHTML = bornes.slice(0, -1).map((y, i) => `<div class="bande" style="top:${y * 100}%;height:${(bornes[i + 1] - y) * 100}%;background:${couleurs[i % couleurs.length]}"></div>`).join('')
    + coupes.map((y, i) => `<div class="coupe" data-i="${i}" style="top:${y * 100}%"></div>`).join('');
}
function majFamilles(coupes) {
  clip.ecran.familles = coupes.map((y) => Math.round(Math.max(0.02, Math.min(0.98, y)) * 10000) / 10000).sort((a, b) => a - b);
  majReglage({ familles: clip.ecran.familles });
}
$('b-familles').addEventListener('click', () => {
  modeFamilles = !modeFamilles;
  if (modeFamilles && clip.ecran.ambiance === 'cendre') majReglage({ ambiance: 'braise' });
  afficherReglages();
});
$('b-familles-effacer').addEventListener('click', () => { majFamilles([]); });
$('familles').addEventListener('click', (e) => {
  if (!modeFamilles || e.target.closest('.coupe')) return;
  const r = $('familles').getBoundingClientRect();
  if ((clip.ecran.familles || []).length >= 6) return;
  majFamilles([...(clip.ecran.familles || []), (e.clientY - r.top) / r.height]);
});
$('familles').addEventListener('dblclick', (e) => {
  const c = e.target.closest('.coupe'); if (!c || !modeFamilles) return;
  const coupes = [...clip.ecran.familles].sort((a, b) => a - b); coupes.splice(+c.dataset.i, 1); majFamilles(coupes);
});
$('familles').addEventListener('pointerdown', (e) => {
  const c = e.target.closest('.coupe'); if (!c || !modeFamilles) return;
  e.preventDefault(); c.setPointerCapture(e.pointerId);
  const r = $('familles').getBoundingClientRect(), i = +c.dataset.i;
  const coupes = [...clip.ecran.familles].sort((a, b) => a - b);
  const bouger = (ev) => { coupes[i] = Math.max(0.02, Math.min(0.98, (ev.clientY - r.top) / r.height)); c.style.top = `${coupes[i] * 100}%`; };
  c.addEventListener('pointermove', bouger);
  c.addEventListener('pointerup', () => { c.removeEventListener('pointermove', bouger); majFamilles(coupes); }, { once: true });
});

// ---------------------------------------------------------------- son : ton mix à la place du son de l'enregistrement
function afficherSon() {
  const r = clip.ecran, auto = r.decalageAuto;
  const mix = !!r.audio;
  $('son-decalage-champ').hidden = !mix; $('son-retirer').hidden = !mix;
  $('son-bouton').textContent = mix ? 'Changer de mix' : 'Envoyer mon mix (WAV, FLAC, MP3)';
  if (document.activeElement !== $('son-decalage')) $('son-decalage').value = r.decalage ?? 0;
  $('son-etat').classList.remove('erreur');
  if (!mix) { $('son-etat').textContent = 'Son de l\'enregistrement. Tu peux le remplacer par ton mix : il est calé tout seul sur l\'enregistrement.'; return; }
  let calage = '';
  if (auto && auto.valeur != null && auto.fiabilite >= 0.25) calage = ` Calé automatiquement (${auto.valeur > 0 ? '+' : ''}${auto.valeur} s, fiabilité ${Math.round(auto.fiabilite * 100)} %).`;
  else { calage = ' Calage automatique impossible (pas de son dans l\'enregistrement ?) : règle le décalage à la main.'; $('son-etat').classList.add('erreur'); }
  $('son-etat').textContent = `Mix utilisé : ${r.audioNom || r.audio}.${calage} Le décalage est l'instant du mix qui correspond au début de l'enregistrement.`;
}
$('son-decalage').addEventListener('change', (e) => { const v = parseFloat(e.target.value); if (!isNaN(v)) majReglage({ decalage: v }); });
$('son-retirer').addEventListener('click', async () => {
  try { clip = await api(`/api/projets/${encodeURIComponent(pid)}/ecran/audio?n=${numero}`, { method: 'DELETE' }); afficherReglages(); afficherVideo(); }
  catch (err) { $('son-etat').textContent = err.message; }
});
$('son-fichier').addEventListener('change', (e) => {
  const f = e.target.files[0]; e.target.value = ''; if (!f) return;
  vider();
  const xhr = new XMLHttpRequest();
  xhr.open('POST', `/api/projets/${encodeURIComponent(pid)}/ecran/audio?nom=${encodeURIComponent(f.name)}&n=${numero}`);
  $('son-barre').hidden = false; $('son-etat').classList.remove('erreur'); $('son-etat').textContent = 'Envoi du mix…';
  xhr.upload.onprogress = (ev) => {
    if (!ev.lengthComputable) return;
    $('son-barre').firstElementChild.style.width = `${Math.round(ev.loaded / ev.total * 100)}%`;
    if (ev.loaded === ev.total) $('son-etat').textContent = 'Calage du mix sur l\'enregistrement…';
  };
  xhr.onload = () => {
    $('son-barre').hidden = true;
    let rep = {}; try { rep = JSON.parse(xhr.responseText); } catch (err) { /* rien */ }
    if (xhr.status === 401) { location.href = '/connexion?suite=' + encodeURIComponent(location.pathname); return; }
    if (xhr.status >= 300) { $('son-etat').textContent = rep.erreur || rep.detail || `Erreur ${xhr.status}`; $('son-etat').classList.add('erreur'); return; }
    clip = rep; afficherReglages(); afficherVideo();
  };
  xhr.onerror = () => { $('son-barre').hidden = true; $('son-etat').textContent = 'Envoi interrompu.'; $('son-etat').classList.add('erreur'); };
  xhr.send(f);
});
$('r-tete').addEventListener('change', (e) => majReglage({ teteVisible: e.target.checked }));

// ---------------------------------------------------------------- aperçu
// ---------------------------------------------------------------- extraits du même enregistrement
function afficherOnglets() {
  const l = projet.clips.map((c) => (c.n === numero && clip ? clip : c)).sort((a, b) => a.n - b.n);
  $('onglets-extraits').innerHTML = l.map((c) => `<a href="?extrait=${c.n}" role="tab" aria-selected="${c.n === numero}" class="${c.n === numero ? 'actif' : ''}">Extrait ${c.n}<small>${horloge(c.debut)} → ${horloge(c.fin)}${c.statut === 'pret' ? ' · vidéo prête' : ''}</small></a>`).join('');
  $('onglets-extraits').hidden = l.length < 2;
  $('b-extrait-suppr').hidden = l.length < 2;
}
$('b-extrait-ajouter').addEventListener('click', async () => {
  await vider();
  try {
    const c = await api(`/api/projets/${encodeURIComponent(pid)}/ecran/extraits`, json({ debut: temps, duree: 45, modele: numero }));
    location.search = `?extrait=${c.n}`;
  } catch (err) { alert(err.message); }
});
$('b-extrait-suppr').addEventListener('click', async () => {
  if (!confirm(`Supprimer l'extrait ${numero} (et sa vidéo) ?`)) return;
  try {
    await api(`/api/projets/${encodeURIComponent(pid)}/clips/${numero}`, { method: 'DELETE' });
    location.search = '';
  } catch (err) { alert(err.message); }
});

// ---------------------------------------------------------------- recettes
let listeRecettes = [];
async function afficherRecettes(choisie) {
  try { listeRecettes = await api('/api/recettes'); } catch (err) { listeRecettes = []; }
  const sel = $('recette-choix'), garde = choisie || sel.value;
  sel.innerHTML = '<option value="">Choisir une recette…</option>' + listeRecettes.map((r) => {
    const nom = r.nom.replace(/[&<>"]/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[ch]));
    return `<option value="${r.id}">${nom} · ${r.plans.length} plan${r.plans.length > 1 ? 's' : ''}</option>`;
  }).join('');
  sel.value = listeRecettes.some((r) => r.id === garde) ? garde : '';
  $('b-recette-suppr').hidden = !sel.value; $('b-recette-appliquer').disabled = !sel.value;
}
$('recette-choix').addEventListener('change', () => { $('b-recette-suppr').hidden = !$('recette-choix').value; $('b-recette-appliquer').disabled = !$('recette-choix').value; });
$('b-recette-appliquer').addEventListener('click', async () => {
  const id = $('recette-choix').value; if (!id) return;
  await vider();
  try {
    clip = await api(`/api/projets/${encodeURIComponent(pid)}/clips/${numero}/recette`, json({ id, plans: $('recette-plans').checked, titre: $('recette-titre').checked }));
    planChoisi = 0; afficherTout(); demanderApercu(); noterEtat();
    $('recette-info').textContent = 'Recette appliquée.';
  } catch (err) { $('recette-info').textContent = err.message; }
});
$('b-recette-enregistrer').addEventListener('click', async () => {
  const nom = $('recette-nom').value.trim();
  if (!nom) { $('recette-info').textContent = 'Donne un nom à la recette.'; $('recette-nom').focus(); return; }
  await vider();
  try {
    const r = await api('/api/recettes', json({ nom, pid, n: numero }));
    $('recette-nom').value = ''; $('recette-info').textContent = `Recette « ${r.nom} » enregistrée (style et ${r.plans.length} plan${r.plans.length > 1 ? 's' : ''}).`;
    afficherRecettes(r.id);
  } catch (err) { $('recette-info').textContent = err.message; }
});
$('b-recette-suppr').addEventListener('click', async () => {
  const id = $('recette-choix').value; if (!id || !confirm('Supprimer cette recette ?')) return;
  try { await api(`/api/recettes/${id}`, { method: 'DELETE' }); afficherRecettes(''); $('recette-info').textContent = 'Recette supprimée.'; }
  catch (err) { $('recette-info').textContent = err.message; }
});

// ---------------------------------------------------------------- annuler / refaire (plans et textes)
const HISTO_MAX = 100;
let histo = { passe: [], futur: [], etat: null, cle: null, quand: 0 }, enRestauration = false;
const photo = () => JSON.stringify({ plans: plans(), textes: textes() });
function majBoutonsHisto() {
  $('b-annuler').disabled = !histo.passe.length; $('b-refaire').disabled = !histo.futur.length;
  $('b-annuler').title = `Ctrl+Z${histo.passe.length ? ` · ${histo.passe.length} étape${histo.passe.length > 1 ? 's' : ''}` : ''}`;
}
function initHistorique() { histo = { passe: [], futur: [], etat: photo(), cle: null, quand: 0 }; majBoutonsHisto(); }
function noterEtat(cle = null) {
  // appelé après chaque modification des plans ou des textes ; la frappe dans un même champ ne compte qu'une fois
  const e = photo();
  if (histo.etat === null) { histo.etat = e; return; }
  if (e === histo.etat) return;
  const maintenant = Date.now();
  if (!(cle && cle === histo.cle && maintenant - histo.quand < 1500)) {
    histo.passe.push(histo.etat);
    if (histo.passe.length > HISTO_MAX) histo.passe.shift();
  }
  histo.futur = []; histo.etat = e; histo.cle = cle; histo.quand = maintenant;
  majBoutonsHisto();
}
function restaurer(e) {
  const s = JSON.parse(e), idTexte = texteChoisi?.id;
  clip.ecran.plans = s.plans; clip.ecran.textes = s.textes;
  histo.etat = e; histo.cle = null;
  texteChoisi = idTexte ? (textes().find((x) => x.id === idTexte) || null) : null;
  planChoisi = Math.min(planChoisi, plans().length - 1);
  enRestauration = true;
  try { majReglage({ plans: clip.ecran.plans, textes: clip.ecran.textes }); } finally { enRestauration = false; }
  majBoutonsHisto();
}
function annuler() { if (!histo.passe.length) return; histo.futur.push(histo.etat); restaurer(histo.passe.pop()); }
function refaire() { if (!histo.futur.length) return; histo.passe.push(histo.etat); restaurer(histo.futur.pop()); }
$('b-annuler').addEventListener('click', annuler);
$('b-refaire').addEventListener('click', refaire);
document.addEventListener('keydown', (e) => {
  if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
  const k = e.key.toLowerCase();
  if (k !== 'z' && k !== 'y') return;
  // dans un champ de saisie, Ctrl+Z reste celui du navigateur (annuler la frappe)
  if (e.target.closest('textarea, [contenteditable], input:not([type=range]):not([type=checkbox]):not([type=radio]):not([type=button])')) return;
  e.preventDefault();
  if (k === 'y' || (k === 'z' && e.shiftKey)) refaire(); else annuler();
});

// ---------------------------------------------------------------- glisser sur les frises
const PX_BORD = 7, PLAN_MIN = 2, TEXTE_MIN = 1, TEXTE_MAX = 30;
let glisse = null, glisseVient = false;
const largeurFrise = (fr) => fr.getBoundingClientRect().width;
const xDeT = (fr, t) => { const r = fr.getBoundingClientRect(); return r.left + (t - clip.debut) / (clip.fin - clip.debut) * r.width; };
const dtDeDx = (fr, dx) => dx / largeurFrise(fr) * (clip.fin - clip.debut);
const arrondi = (t) => Math.round(t * 100) / 100;
function aimanter(fr, t, libre) {
  // aimanté sur un repère (page, montée) puis sur un début de mesure, à moins de 8 px ; Alt = libre
  if (libre) return { t, sur: null };
  const tol = dtDeDx(fr, 8);
  const plusProche = (liste) => liste.reduce((m, x) => (Math.abs(x - t) < Math.abs(m - t) ? x : m), Infinity);
  const r = plusProche((courbes?.reperes || []).map((x) => x.t));
  if (Math.abs(r - t) <= tol) return { t: r, sur: 'repère' };
  const m = plusProche(mesuresMusique || []);
  if (Math.abs(m - t) <= tol) return { t: m, sur: 'mesure' };
  return { t, sur: null };
}
function coupeSous(x) {
  const fr = $('frise-plans'); let k = null, d = PX_BORD + 1;
  plans().forEach((p, i) => { if (i) { const di = Math.abs(xDeT(fr, p.t) - x); if (di < d) { d = di; k = i; } } });
  return k;
}
function zoneTexte(e) {
  // quel texte et quelle partie : bord gauche (début), bord droit (fin) ou milieu (déplacer)
  const bloc = e.target.closest('[data-texte]'); if (!bloc) return null;
  const x = textes()[+bloc.dataset.texte], r = bloc.getBoundingClientRect();
  const bord = Math.min(PX_BORD, r.width / 3);
  return { x, partie: e.clientX - r.left <= bord ? 'debut' : r.right - e.clientX <= bord ? 'fin' : 'deplacer' };
}
// curseur au survol
$('frise-plans').addEventListener('pointermove', (e) => { if (!glisse) e.currentTarget.style.cursor = coupeSous(e.clientX) != null ? 'ew-resize' : ''; });
$('frise-textes').addEventListener('pointermove', (e) => {
  if (glisse) return;
  const z = zoneTexte(e);
  e.currentTarget.style.cursor = !z ? '' : z.partie === 'deplacer' ? 'grab' : 'ew-resize';
});
$('frise-plans').addEventListener('pointerdown', (e) => {
  if (e.button !== 0 || !clip) return;
  const k = coupeSous(e.clientX); if (k == null) return;
  const l = plans(), p = l[k], avant = debutPlan(l[k - 1]), apres = k + 1 < l.length ? l[k + 1].t : clip.fin;
  glisse = { type: 'coupe', fr: e.currentTarget, plan: p, k, x0: e.clientX, t0: p.t, bouge: false,
    lo: Math.min(p.t, avant + PLAN_MIN), hi: Math.max(p.t, apres - PLAN_MIN) };
  e.currentTarget.setPointerCapture(e.pointerId); e.preventDefault();
});
$('frise-textes').addEventListener('pointerdown', (e) => {
  if (e.button !== 0 || !clip) return;
  const z = zoneTexte(e); if (!z) return;
  const x = z.x, fin = x.t + x.duree, autres = textes().filter((y) => y !== x);
  const lo = Math.max(clip.debut, ...autres.filter((y) => y.t + y.duree <= x.t + 0.01).map((y) => y.t + y.duree));
  const hi = Math.min(clip.fin, ...autres.filter((y) => y.t >= fin - 0.01).map((y) => y.t));
  glisse = { type: 'texte', partie: z.partie, fr: e.currentTarget, texte: x, x0: e.clientX, t0: x.t, fin0: fin, bouge: false,
    lo: Math.min(lo, x.t), hi: Math.max(hi, fin) };
  e.currentTarget.setPointerCapture(e.pointerId); e.preventDefault();
});
function bougerGlisse(e) {
  const g = glisse; if (!g) return;
  if (!g.bouge && Math.abs(e.clientX - g.x0) < 3) return;
  g.bouge = true; g.fr.style.cursor = g.type === 'texte' && g.partie === 'deplacer' ? 'grabbing' : 'ew-resize';
  const dt = dtDeDx(g.fr, e.clientX - g.x0), borne = (v, a, b) => Math.max(a, Math.min(b, v));
  let info;
  if (g.type === 'coupe') {
    const a = aimanter(g.fr, g.t0 + dt, e.altKey);
    g.plan.t = arrondi(borne(a.t, g.lo, g.hi));
    info = `Coupe à ${horloge(g.plan.t - clip.debut)}${a.sur && g.plan.t === arrondi(a.t) ? ` (aimantée sur un ${a.sur})` : ''}`;
    $('plan-info').textContent = info;
    changerTemps(g.plan.t + 0.02, false);
  } else {
    const x = g.texte, duree = g.fin0 - g.t0;
    if (g.partie === 'deplacer') {
      const a = aimanter(g.fr, g.t0 + dt, e.altKey);
      x.t = arrondi(borne(a.t, g.lo, g.hi - duree)); x.duree = arrondi(duree);
    } else if (g.partie === 'debut') {
      const a = aimanter(g.fr, g.t0 + dt, e.altKey);
      x.t = arrondi(borne(a.t, Math.max(g.lo, g.fin0 - TEXTE_MAX), g.fin0 - TEXTE_MIN)); x.duree = arrondi(g.fin0 - x.t);
    } else {
      const a = aimanter(g.fr, g.fin0 + dt, e.altKey);
      x.duree = arrondi(borne(a.t, g.t0 + TEXTE_MIN, Math.min(g.hi, g.t0 + TEXTE_MAX)) - g.t0);
    }
    texteChoisi = x;
    changerTemps(g.partie === 'fin' ? x.t + x.duree - 0.05 : x.t + 0.05, false);
    messagePeriode(`Affiché de ${horloge(x.t - clip.debut)} à ${horloge(x.t + x.duree - clip.debut)} (${String(x.duree).replace('.', ',')} s).`);
  }
}
function finirGlisse(e, annule = false) {
  const g = glisse; if (!g) return;
  glisse = null; g.fr.style.cursor = '';
  try { g.fr.releasePointerCapture(e.pointerId); } catch (err) { /* déjà relâché */ }
  if (!g.bouge) return;
  glisseVient = true; setTimeout(() => { glisseVient = false; }, 0);   // pas de clic de sélection après un glisser
  if (g.type === 'coupe') {
    if (annule) g.plan.t = g.t0;
    sauverPlans(); planChoisi = plans().indexOf(g.plan); afficherReglages();
    changerTemps(g.plan.t + 0.3);
  } else {
    const x = g.texte;
    if (annule) { x.t = g.t0; x.duree = arrondi(g.fin0 - g.t0); }
    texteChoisi = x; sauverTextes();
    changerTemps(x.t + Math.min(1.2, x.duree / 2));
  }
}
['frise-plans', 'frise-textes'].forEach((id) => {
  $(id).addEventListener('pointermove', bougerGlisse);
  $(id).addEventListener('pointerup', (e) => finirGlisse(e));
  $(id).addEventListener('pointercancel', (e) => finirGlisse(e, true));
  $(id).addEventListener('click', (e) => { if (glisseVient) e.stopImmediatePropagation(); }, true);
});
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && glisse) finirGlisse({ pointerId: 0 }, true); });

// ---------------------------------------------------------------- montage automatique
let rythme = 'equilibre';
$('montage-rythme').addEventListener('click', (e) => {
  const b = e.target.closest('button'); if (!b) return;
  rythme = b.dataset.val;
  $('montage-rythme').querySelectorAll('button').forEach((x) => x.classList.toggle('actif', x === b));
});
$('b-montage-auto').addEventListener('click', async () => {
  if (plans().length > 1 && !confirm('Remplacer les plans actuels par un montage automatique ?')) return;
  await vider();
  try {
    $('montage-info').textContent = 'Analyse de la musique (mesures, familles, sections)…';
    $('b-montage-auto').disabled = true;
    const rep = await api(`/api/projets/${encodeURIComponent(pid)}/clips/${numero}/montage-auto`, json({ rythme }));
    const am = rep.analyseMusique; delete rep.analyseMusique;
    clip = rep; planChoisi = 0;
    if (am?.reperes) chargerMesures();
    afficherTout(); demanderApercu(); noterEtat();
    const n = plans().length;
    $('montage-info').textContent = `${n} plan${n > 1 ? 's' : ''}, coupés sur les débuts de mesure (lues sur la ${am.source === 'partition' ? 'partition' : 'musique'}, ≈ ${String(am.dureeMesure).replace('.', ',')} s par mesure) d'après l'orchestration (${am.familles.join(', ')}), le niveau et la structure. Survole un plan pour lire pourquoi ; aperçu animé pour juger.`;
  } catch (err) { $('montage-info').textContent = err.message; }
  $('b-montage-auto').disabled = false;
});
let mesuresMusique = null;
async function chargerMesures() {
  try { const r = await api(`/api/projets/${encodeURIComponent(pid)}/ecran/mesures`); if (r.pret) { mesuresMusique = r.mesures; afficherPlans(); } }
  catch (err) { /* rien : la frise reste sans mesures */ }
}

// ---------------------------------------------------------------- aperçu animé
let animeDuree = '8', animeSuivi = null, animeVersion = 0, reglagesVersion = 0, animeFichier = null;
const urlBrouillon = () => `/api/projets/${encodeURIComponent(pid)}/ecran/brouillon`;
const urlEtatBrouillon = () => `${urlBrouillon()}?n=${numero}`;
$('anime-duree').addEventListener('click', (e) => {
  const b = e.target.closest('button'); if (!b) return;
  animeDuree = b.dataset.val;
  $('anime-duree').querySelectorAll('button').forEach((x) => x.classList.toggle('actif', x === b));
});
function afficherAnime(etat) {
  const calcul = etat.statut === 'calcul';
  $('b-anime').disabled = calcul;
  $('anime-barre').hidden = !calcul;
  $('anime-barre').firstElementChild.style.width = `${Math.round((etat.progression || 0) * 100)}%`;
  $('anime-etat').classList.remove('erreur', 'perime');
  if (calcul) { $('anime-etat').textContent = etat.message || 'Calcul de l\'aperçu…'; return; }
  if (etat.statut === 'erreur') { $('anime-etat').textContent = `Aperçu impossible : ${etat.message}`; $('anime-etat').classList.add('erreur'); return; }
  if (etat.statut === 'pret' && etat.fichier) {
    if (etat.fichier !== animeFichier) {
      animeFichier = etat.fichier;
      const v = $('anime-video');
      v.dataset.debut = etat.debut;
      v.src = `${urlBrouillon()}s/${etat.fichier}`;
      v.hidden = false; $('apercu').hidden = true; $('b-fixe').hidden = false;
      v.play().catch(() => {});
    }
    const perime = reglagesVersion !== animeVersion;
    $('anime-etat').textContent = perime ? 'Réglages modifiés depuis cet aperçu : relance « Aperçu animé » pour les voir.'
      : `Aperçu de ${horloge(etat.debut - clip.debut)} à ${horloge(etat.fin - clip.debut)}, en petite définition (la vidéo finale est en 1080 × 1920).`;
    $('anime-etat').classList.toggle('perime', perime);
  }
}
async function suivreAnime() {
  clearTimeout(animeSuivi);
  try {
    const etat = await api(urlEtatBrouillon());
    afficherAnime(etat);
    if (etat.statut === 'calcul') animeSuivi = setTimeout(suivreAnime, 700);
  } catch (err) { $('anime-etat').textContent = err.message; }
}
$('b-anime').addEventListener('click', async () => {
  await vider();
  const tout = animeDuree === 'tout';
  const debut = tout ? clip.debut : Math.max(clip.debut, Math.min(clip.fin - 8, temps - 3));
  const duree = tout ? clip.fin - clip.debut : Math.min(8, clip.fin - clip.debut);
  animeVersion = reglagesVersion;
  $('anime-video').pause();
  try { afficherAnime(await api(urlBrouillon(), json({ debut, duree, n: numero }))); suivreAnime(); }
  catch (err) { $('anime-etat').textContent = err.message; $('anime-etat').classList.add('erreur'); }
});
$('b-fixe').addEventListener('click', () => {
  const v = $('anime-video'); v.pause(); v.hidden = true; $('apercu').hidden = false; $('b-fixe').hidden = true;
  demanderApercu();
});
// la vidéo suit le curseur « Instant » quand on la lit : on voit où on en est sur les frises
$('anime-video').addEventListener('timeupdate', () => {
  const v = $('anime-video'); if (v.hidden || v.paused) return;
  const debut = parseFloat(v.dataset.debut);
  if (!isNaN(debut)) {
    temps = debut + v.currentTime;
    $('temps').value = temps; $('temps-texte').textContent = horloge(temps);
    afficherPlans(); afficherTextes(); dessinerGraphique();
  }
});

function demanderApercu() {
  if (projet.analyseEcran.statut !== 'pret') return;
  clearTimeout(minuterieApercu);
  minuterieApercu = setTimeout(async () => {
    await vider();
    $('apercu-chargement').hidden = false;
    const t = Math.max(clip.debut, Math.min(clip.fin - 0.1, temps));
    const img = new Image();
    img.onload = () => { $('apercu').src = img.src; $('apercu-chargement').hidden = true; };
    img.onerror = () => { $('apercu-chargement').hidden = true; };
    img.src = `/api/projets/${encodeURIComponent(pid)}/ecran/apercu.jpg?t=${t.toFixed(2)}&n=${numero}&v=${Date.now()}`;
  }, 450);
}

// ---------------------------------------------------------------- enregistrement
function sauver(modif) {
  Object.assign(enAttente, modif);
  $('sauvegarde').textContent = 'Modifications…';
  clearTimeout(minuterieSauve);
  minuterieSauve = setTimeout(vider, 500);
}
async function vider() {
  clearTimeout(minuterieSauve);
  if (!Object.keys(enAttente).length) return;
  const corps = enAttente; enAttente = {};
  try {
    const c = await api(`/api/projets/${encodeURIComponent(pid)}/clips/${numero}`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(corps) });
    clip = { ...c, ...pickLocal(clip) };
    $('sauvegarde').textContent = 'Enregistré';
    afficherVideo();
  } catch (err) { $('sauvegarde').textContent = 'Non enregistré : ' + err.message; }
}

// ---------------------------------------------------------------- 4. vidéo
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
function afficherVideo() {
  const s = clip.statut, ae = projet.analyseEcran;
  $('b-creer').disabled = ae.statut !== 'pret' || ['en_file', 'rendu'].includes(s);
  $('b-creer').textContent = s === 'pret' ? 'Recréer la vidéo' : 'Créer la vidéo';
  $('video-etat').textContent = s === 'en_file' ? 'En file d\'attente…' : s === 'rendu' ? (clip.message || 'Création…')
    : s === 'erreur' ? `Erreur : ${clip.erreur}` : s === 'pret' ? 'Vidéo prête.' : clip.annule ? 'Création annulée : tes réglages sont gardés.' : ae.statut !== 'pret' ? 'Disponible après l\'analyse.' : '';
  $('video-etat').classList.toggle('erreur', s === 'erreur');
  $('video-barre').hidden = s !== 'rendu';
  $('b-annuler-video').hidden = !['en_file', 'rendu'].includes(s); $('b-annuler-video').disabled = false;
  $('video-barre').firstElementChild.style.width = `${Math.round((clip.progression || 0) * 100)}%`;
  const pret = s === 'pret';
  const src = `/api/projets/${encodeURIComponent(pid)}/clips/${numero}/final.mp4?v=${clip.renduLe || 0}`;
  $('video-finale').hidden = !pret; $('video-actions').hidden = !pret;
  if (pret && !$('video-finale').src.endsWith(src)) $('video-finale').src = src;
  $('lien-telecharger').href = `/api/projets/${encodeURIComponent(pid)}/clips/${numero}/final.mp4?telecharger=1`;
  $('bloc-couverture').hidden = !pret;
  $('volume-aide').textContent = texteVolume(clip.renduLe ? clip.volumeInfo : null, clip.ecran.volume);
  if (pret) afficherCouverture();
  afficherPostiz();
}
$('b-creer').addEventListener('click', async () => {
  await vider();
  try { clip = await api(`/api/projets/${encodeURIComponent(pid)}/clips/${numero}/valider`, { method: 'POST' }); afficherVideo(); suivre(); }
  catch (err) { alert(err.message); }
});

// ---------------------------------------------------------------- 5. couverture (comme pour les vidéos YouTube)
const echap = (t) => String(t ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const urlClip = () => `/api/projets/${encodeURIComponent(pid)}/clips/${numero}`;
const urlProposition = (nom) => `${urlClip()}/couverture/propositions/${encodeURIComponent(nom)}`;
let reglagesGlobaux = { exempleCouverture: false, iaImage: false }, exempleVersion = Date.now(), propositionVue = null;
const cv = () => clip.couverture;
function urlBase() {
  const c = cv();
  if (c.base === 'image') return c.image ? `/api/projets/${encodeURIComponent(pid)}/images/${encodeURIComponent(c.image)}` : '';
  return `${urlClip()}/couverture/fond.jpg?t=${Number(c.temps || 0).toFixed(1)}&v=${clip.renduLe || 0}`;
}
function changerSrc(img, src) { if (img.dataset.src !== src) { img.dataset.src = src; img.src = src; } img.hidden = !src; }

function afficherCouverture() {
  if (clip.statut !== 'pret') return;
  const c = cv(), props = c.propositions || [];
  const paysage = clip.ecran.format === '16:9';
  document.querySelector('#bloc-couverture .couverture').classList.toggle('paysage', paysage);
  $('couv-aide-format').textContent = `Recadrée en ${paysage ? '16:9 (miniature YouTube)' : '9:16'} et choisie pour Postiz.`;
  if (propositionVue && !props.some((x) => x.fichier === propositionVue)) propositionVue = null;
  const vue = propositionVue || c.choisie || (props[0] && props[0].fichier) || null;
  const enCours = c.statut === 'generation';
  if (document.activeElement !== $('couv-texte')) $('couv-texte').value = c.texte || '';
  if (document.activeElement !== $('couv-consignes')) $('couv-consignes').value = c.consignes || '';
  $('couv-base').querySelectorAll('button').forEach((b) => b.classList.toggle('actif', b.dataset.val === (c.base || 'video')));
  document.querySelectorAll('[data-base]').forEach((el) => { el.hidden = el.dataset.base !== (c.base || 'video'); });
  $('couv-fichier-bouton').textContent = c.image ? 'Changer d\'image' : 'Importer une image';
  $('couv-temps').max = Math.max(0.1, clip.fin - clip.debut - 0.1).toFixed(1);
  if (document.activeElement !== $('couv-temps')) $('couv-temps').value = c.temps || 0;
  $('couv-temps-texte').textContent = horloge(+$('couv-temps').value);
  changerSrc($('couv-base-img'), urlBase());
  $('couv-exemple-img').hidden = !reglagesGlobaux.exempleCouverture;
  if (reglagesGlobaux.exempleCouverture) changerSrc($('couv-exemple-img'), `/api/couverture/exemple.jpg?v=${exempleVersion}`);
  $('couv-exemple-bouton').textContent = reglagesGlobaux.exempleCouverture ? 'Changer d\'image d\'exemple' : 'Choisir une image d\'exemple';
  changerSrc($('couv-grande'), vue ? urlProposition(vue) : urlBase());
  $('couv-grande').classList.toggle('base', !vue);
  $('couv-attente').hidden = !enCours;
  const info = props.find((x) => x.fichier === vue);
  $('couv-legende').textContent = vue ? (vue === c.choisie ? 'Couverture choisie' : info && info.importee ? 'Couverture importée' : 'Proposition de l\'IA')
    : 'Image à adapter (sans couverture choisie, les réseaux prennent une image de la vidéo)';
  $('couv-legende').classList.toggle('ok', !!vue && vue === c.choisie);
  $('couv-actions').hidden = !vue;
  if (vue) {
    $('couv-choisir').textContent = vue === c.choisie ? 'Ne plus l\'utiliser' : 'Utiliser comme couverture';
    $('couv-choisir').classList.toggle('principal', vue !== c.choisie);
    $('couv-telecharger').href = urlProposition(vue) + '?telecharger=1';
    $('couv-choisir').dataset.fichier = vue;
  }
  $('couv-bloc-ia').hidden = !reglagesGlobaux.iaImage;
  $('couv-generer').disabled = enCours || !reglagesGlobaux.exempleCouverture || (c.base === 'image' && !c.image);
  if (c.statut === 'erreur' && reglagesGlobaux.iaImage) { $('couv-message').textContent = `Erreur : ${c.message}`; $('couv-message').classList.add('erreur'); }
  $('couv-propositions').innerHTML = props.map((x) => `
    <button class="proposition ${x.fichier === vue ? 'vue' : ''}" data-proposition="${echap(x.fichier)}">
      <img src="${urlProposition(x.fichier)}" alt="">${x.fichier === c.choisie ? '<span class="badge">Choisie</span>' : ''}
    </button>`).join('');
}
function majCouverture(modif) { clip.couverture = { ...clip.couverture, ...modif }; sauver({ couverture: { ...(enAttente.couverture || {}), ...modif } }); afficherCouverture(); }
$('couv-texte').addEventListener('input', (e) => majCouverture({ texte: e.target.value }));
$('couv-consignes').addEventListener('input', (e) => majCouverture({ consignes: e.target.value }));
$('couv-base').addEventListener('click', (e) => {
  const b = e.target.closest('button'); if (!b) return;
  if (b.dataset.val === 'image' && !cv().image) { $('couv-fichier').click(); return; }
  majCouverture({ base: b.dataset.val });
});
let minuterieCouv = null;
$('couv-temps').addEventListener('input', (e) => {
  $('couv-temps-texte').textContent = horloge(+e.target.value);
  clearTimeout(minuterieCouv);
  minuterieCouv = setTimeout(() => majCouverture({ temps: +e.target.value }), 250);
});
async function envoyerImage(url, fichier, attente) {
  $('couv-message').classList.remove('erreur'); $('couv-message').textContent = attente;
  try { const c = await api(url, { method: 'POST', body: fichier }); return c; }
  catch (err) { $('couv-message').textContent = err.message; $('couv-message').classList.add('erreur'); return null; }
}
$('couv-fichier').addEventListener('change', async (e) => {
  const f = e.target.files[0]; e.target.value = ''; if (!f) return;
  const c = await envoyerImage(`${urlClip()}/couverture/image`, f, 'Envoi de l\'image...');
  if (c) { clip.couverture = c.couverture; propositionVue = null; $('couv-message').textContent = ''; afficherCouverture(); }
});
$('couv-exemple').addEventListener('change', async (e) => {
  const f = e.target.files[0]; e.target.value = ''; if (!f) return;
  const r = await envoyerImage('/api/couverture/exemple', f, 'Envoi de l\'image d\'exemple...');
  if (r) { reglagesGlobaux.exempleCouverture = true; exempleVersion = Date.now(); $('couv-message').textContent = ''; afficherCouverture(); }
});
$('couv-importer').addEventListener('change', async (e) => {
  const f = e.target.files[0]; e.target.value = ''; if (!f) return;
  const c = await envoyerImage(`${urlClip()}/couverture/importer`, f, 'Import de la couverture...');
  if (c) { clip.couverture = c.couverture; propositionVue = c.couverture.choisie; afficherCouverture(); $('couv-message').textContent = 'Couverture importée et choisie pour le brouillon Postiz.'; }
});
$('couv-propositions').addEventListener('click', (e) => {
  const b = e.target.closest('[data-proposition]'); if (!b) return;
  propositionVue = b.dataset.proposition; afficherCouverture();
});
$('couv-choisir').addEventListener('click', async () => {
  const nom = $('couv-choisir').dataset.fichier;
  try {
    const c = await api(`${urlClip()}/couverture/choisir`, json({ fichier: cv().choisie === nom ? null : nom }));
    clip.couverture = c.couverture; propositionVue = nom; afficherCouverture();
  } catch (err) { $('couv-message').textContent = err.message; }
});
$('couv-supprimer').addEventListener('click', async () => {
  const nom = $('couv-choisir').dataset.fichier;
  if (!confirm('Supprimer cette couverture ?')) return;
  try { clip.couverture = (await api(urlProposition(nom), { method: 'DELETE' })).couverture; propositionVue = null; afficherCouverture(); }
  catch (err) { $('couv-message').textContent = err.message; }
});
$('couv-generer').addEventListener('click', async () => {
  await vider();
  try { clip.couverture = (await api(`${urlClip()}/couverture/generer`, { method: 'POST' })).couverture; propositionVue = null; afficherCouverture(); suivre(); }
  catch (err) { $('couv-message').textContent = err.message; $('couv-message').classList.add('erreur'); }
});

// préparer pour Gemini / ChatGPT : les 2 images et la consigne
const ADRESSES_IA = { gemini: 'https://gemini.google.com/app', chatgpt: 'https://chatgpt.com/' };
const NOMS_IA = { gemini: 'Gemini', chatgpt: 'ChatGPT' };
function telecharger(url) { const a = document.createElement('a'); a.href = url; a.download = ''; document.body.appendChild(a); a.click(); a.remove(); }
async function copierTexte(promesse) {
  if (window.ClipboardItem && navigator.clipboard?.write) {
    try { await navigator.clipboard.write([new ClipboardItem({ 'text/plain': promesse.then((t) => new Blob([t], { type: 'text/plain' })) })]); return true; }
    catch (e) { /* méthode simple ci-dessous */ }
  }
  try { await navigator.clipboard.writeText(await promesse); return true; } catch (e) { return false; }
}
const consigneCouverture = async () => (await api(`${urlClip()}/couverture/consigne`)).texte;
document.querySelectorAll('[data-ia]').forEach((bouton) => bouton.addEventListener('click', async () => {
  const ia = bouton.dataset.ia, msg = $('couv-message');
  msg.classList.remove('erreur'); msg.textContent = 'Préparation...';
  const copie = await copierTexte((async () => { await vider(); return consigneCouverture(); })());
  const base = `${urlClip()}/couverture/fichiers/`;
  if (reglagesGlobaux.exempleCouverture) telecharger(base + '1-style.jpg');
  setTimeout(() => telecharger(base + '2-a-modifier.jpg'), 400);
  setTimeout(() => telecharger(base + 'consigne.txt'), 800);
  const onglet = window.open(ADRESSES_IA[ia], '_blank');
  if (onglet) onglet.opener = null;
  msg.innerHTML = 'Images et <code>consigne.txt</code> téléchargées' + (copie ? ', consigne copiée. ' : ' (copie automatique impossible : ouvre « Voir la consigne »). ')
    + (onglet === null ? `Ouvre <a href="${ADRESSES_IA[ia]}" target="_blank" rel="noopener">${NOMS_IA[ia]}</a>, ` : `Dans ${NOMS_IA[ia]} : `)
    + 'glisse les 2 images, ' + (copie ? '<kbd>Ctrl</kbd>+<kbd>V</kbd>' : 'colle la consigne') + ', Entrée.'
    + (reglagesGlobaux.exempleCouverture ? '' : ' (Sans image d\'exemple, seule l\'image à adapter est téléchargée.)');
}));
$('couv-consigne').closest('details').addEventListener('toggle', async (e) => {
  if (e.target.open) { await vider(); try { $('couv-consigne').value = await consigneCouverture(); } catch (err) { /* rien */ } }
});
$('couv-copier-manuel').addEventListener('click', async () => {
  $('couv-consigne').select();
  let ok = false;
  try { await navigator.clipboard.writeText($('couv-consigne').value); ok = true; } catch (e) { ok = document.execCommand('copy'); }
  $('couv-copier-manuel').textContent = ok ? 'Copiée' : 'Sélectionnée : fais Ctrl+C';
  setTimeout(() => { $('couv-copier-manuel').textContent = 'Copier'; }, 2000);
});

// ---------------------------------------------------------------- 6. texte du post et brouillon Postiz
const zoneTextes = TextesIA.init({
  conteneur: $('zone-textes'), pid, n: () => numero, clip: () => clip,
  sauver: (modif) => sauver(modif), vider,
  appliquer: (titre, description, tags) => {
    clip.titre = titre; clip.description = description; clip.tags = tags;
    sauver({ titre, description, tags }); afficherPostiz();
  },
});
function afficherPostiz() {
  if (document.activeElement !== $('p-titre')) $('p-titre').value = clip.titre || '';
  if (document.activeElement !== $('p-description')) $('p-description').value = clip.description || '';
  $('p-tags').textContent = (clip.tags || []).length ? `Tags YouTube : ${clip.tags.join(', ')}` : '';
  const pub = clip.publication || {};
  $('zone-envoi').hidden = clip.statut !== 'pret';
  document.querySelectorAll('[data-reseau]').forEach((c) => { c.checked = (pub.reseaux || []).includes(c.dataset.reseau); });
  if (pub.date && !$('p-date').value) {
    const d = new Date(pub.date);
    $('p-date').value = d.toLocaleDateString('sv-SE'); $('p-heure').value = d.toTimeString().slice(0, 5);
  }
  $('postiz-etat').textContent = clip.statut !== 'pret' ? 'L\'envoi dans Postiz sera possible une fois la vidéo créée.' : (pub.message || '');
  $('postiz-etat').classList.toggle('erreur', pub.statut === 'erreur');
  $('b-postiz').disabled = pub.statut === 'envoi';
  zoneTextes.afficher();
}
$('p-titre').addEventListener('input', (e) => { clip.titre = e.target.value; sauver({ titre: e.target.value }); });
$('p-description').addEventListener('input', (e) => { clip.description = e.target.value; sauver({ description: e.target.value }); });
document.querySelectorAll('[data-reseau]').forEach((c) => c.addEventListener('change', () => {
  const reseaux = [...document.querySelectorAll('[data-reseau]:checked')].map((x) => x.dataset.reseau);
  clip.publication = { ...clip.publication, reseaux }; sauver({ publication: { reseaux } });
}));
$('b-postiz').addEventListener('click', async () => {
  const d = $('p-date').value, h = $('p-heure').value || '18:00';
  const date = d ? new Date(`${d}T${h}`).toISOString() : null;
  await vider();
  try { clip = await api(`${urlClip()}/postiz`, json({ date })); afficherPostiz(); suivre(); }
  catch (err) { $('postiz-etat').textContent = err.message; $('postiz-etat').classList.add('erreur'); }
});

window.addEventListener('resize', dessinerGraphique);
window.addEventListener('beforeunload', (e) => { if (Object.keys(enAttente).length) { vider(); e.preventDefault(); } });
charger().catch((err) => { $('analyse-etat').textContent = err.message; });
