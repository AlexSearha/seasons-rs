/* Éditeur de posts : calques, textes, images, formes, slides en panorama, guides magnétiques, annuler / refaire. */
(() => {
  'use strict';
  const M = window.MoteurPost;
  const $ = (id) => document.getElementById(id);
  const E = M.echap;
  const DID = location.pathname.split('/')[2];
  const NOMS_POIDS = { 100: 'Fin', 200: 'Très léger', 300: 'Léger', 400: 'Normal', 500: 'Moyen', 600: 'Demi-gras', 700: 'Gras', 800: 'Très gras', 900: 'Noir' };

  let doc = null;
  let sel = [];          // ids sélectionnés
  let scene = null, tr = null, guides = null, cadres = null;
  let zoom = 0.3, zoomAuto = true;
  const PAD = 36;
  let pageCourante = 0;
  let recadrage = null;  // { id, fantome } pendant le recadrage d'une image
  let medias = { medias: [], clips: [] };

  // ---------------------------------------------------------------- utilitaires
  const W = () => doc.largeur, H = () => doc.hauteur;
  const calque = (id) => doc.calques.find((c) => c.id === id);
  const selection = () => sel.map(calque).filter(Boolean);
  const pageDe = (c) => Math.max(0, Math.min(doc.pages - 1, Math.floor((c.x + c.l / 2) / W())));
  const arrondi = (v, n = 1) => Math.round(v * 10 ** n) / 10 ** n;
  const toast = (t, ms = 3200) => {
    const d = document.createElement('div'); d.className = 'toast'; d.textContent = t; document.body.appendChild(d);
    setTimeout(() => d.remove(), ms);
  };
  const nomCalque = (c) => c.nom || (c.type === 'texte' ? (c.texte || '').replace(/\*/g, '').slice(0, 40) : c.type === 'image' ? 'Image' : { rect: 'Rectangle', ellipse: 'Ellipse', ligne: 'Ligne', chemin: 'Forme' }[c.forme]);
  const icone = (c) => (c.type === 'texte' ? 'T' : c.type === 'image' ? '▣' : c.forme === 'ellipse' ? '◯' : c.forme === 'ligne' ? '╱' : '▭');

  // ---------------------------------------------------------------- annuler / refaire
  const passe = [], futur = [];
  let derniereCle = null, dernierInstant = 0;
  const instantane = () => JSON.stringify({ calques: doc.calques, pages: doc.pages, fond: doc.fond, palette: doc.palette, nom: doc.nom, type: doc.type });
  function noter(cle) {
    const t = Date.now();
    if (cle && cle === derniereCle && t - dernierInstant < 1500) { dernierInstant = t; return; }
    passe.push(instantane()); if (passe.length > 150) passe.shift();
    futur.length = 0; derniereCle = cle; dernierInstant = t;
    majBoutonsHistoire();
  }
  function restaurer(etat) {
    Object.assign(doc, JSON.parse(etat));
    sel = sel.filter((id) => calque(id));
    finRecadrage(false);
    toutRedessiner();
    sauverBientot();
  }
  function annuler() { if (!passe.length) return; futur.push(instantane()); restaurer(passe.pop()); derniereCle = null; majBoutonsHistoire(); }
  function refaire() { if (!futur.length) return; passe.push(instantane()); restaurer(futur.pop()); derniereCle = null; majBoutonsHistoire(); }
  function majBoutonsHistoire() { $('b-annuler').disabled = !passe.length; $('b-refaire').disabled = !futur.length; }

  // ---------------------------------------------------------------- sauvegarde
  let minuteurSauve = null, minuteurMini = null, sauvegardeEnCours = null, conflit = false;
  function etat(t, erreur) { $('etat').textContent = t; $('etat').classList.toggle('erreur', !!erreur); }
  function sauverBientot() {
    if (conflit) return;
    etat('Modifié');
    clearTimeout(minuteurSauve);
    minuteurSauve = setTimeout(sauver, 700);
  }
  async function sauver() {
    clearTimeout(minuteurSauve);
    if (conflit) return;
    if (sauvegardeEnCours) { await sauvegardeEnCours; }
    const corps = { ...doc, calques: doc.calques };
    etat('Enregistrement…');
    sauvegardeEnCours = M.json(`/api/posts/${DID}`, 'PUT', corps).then((rep) => {
      doc.revision = rep.revision;
      etat('Enregistré');
      clearTimeout(minuteurMini); minuteurMini = setTimeout(miniature, 2500);
    }).catch((e) => {
      if (e.status === 409) {
        conflit = true;
        const b = document.createElement('div'); b.className = 'bandeau';
        b.innerHTML = `<span>${E(e.message)}</span><button onclick="location.reload()">Recharger</button>`;
        document.body.appendChild(b);
      }
      etat('Non enregistré', true);
    }).finally(() => { sauvegardeEnCours = null; });
    return sauvegardeEnCours;
  }
  window.addEventListener('beforeunload', (e) => { if ($('etat').textContent === 'Modifié' || sauvegardeEnCours) { sauver(); e.preventDefault(); e.returnValue = ''; } });
  async function miniature() {
    try {
      const b = await M.rendreSlide(doc, 0, { largeur: 360, qualite: 0.8 });
      await fetch(`/api/posts/${DID}/miniature`, { method: 'PUT', headers: { 'Content-Type': 'image/jpeg' }, body: b });
    } catch (_) { /* la miniature n'est qu'un confort */ }
  }

  // ---------------------------------------------------------------- scène
  function creerScene() {
    scene = new M.Scene($('scene'), {
      editable: true,
      surCreation: brancherNoeud,
    });
    scene.contenu.clipFunc(null);
    cadres = new Konva.Layer({ listening: false });
    guides = new Konva.Layer({ listening: false });
    const outils = new Konva.Layer();
    scene.stage.add(cadres, guides, outils);
    tr = new Konva.Transformer({
      rotateEnabled: true, rotationSnaps: [0, 45, 90, 135, 180, 225, 270, 315], rotationSnapTolerance: 3,
      anchorSize: 10, anchorCornerRadius: 2, borderStroke: '#4aa3ff', anchorStroke: '#4aa3ff', anchorFill: '#ffffff',
      ignoreStroke: true, flipEnabled: false, keepRatio: true, shouldOverdrawWholeArea: false,
      boundBoxFunc: (ancien, nouveau) => (Math.abs(nouveau.width) < 6 || Math.abs(nouveau.height) < 6 ? ancien : nouveau),
    });
    outils.add(tr);
    scene.outils = outils;
    tr.on('transform', pendantTransformation);
    tr.on('transformend', finTransformation);
    tr.on('transformstart', debutTransformation);
    brancherSelectionRectangle();
    scene.stage.on('click tap', (e) => {
      if (recadrage) { if (e.target === scene.stage || e.target.getParent() === scene.fond) finRecadrage(true); return; }
      if (e.target === scene.stage) { choisir([]); }
    });
    scene.stage.on('dblclick dbltap', (e) => {
      const n = e.target; const c = n && calque(n.id());
      if (!c) return;
      if (c.type === 'texte') { choisir([c.id]); setTimeout(() => { const t = document.querySelector('#props textarea[data-k="texte"]'); if (t) { t.focus(); t.select(); } }, 30); }
      else if (c.type === 'image' && c.media) { choisir([c.id]); debutRecadrage(c.id); }
      else choisir([c.id]);
    });
  }

  function brancherNoeud(n) {
    n.on('mousedown touchstart', (e) => {
      if (recadrage) return;
      const c = calque(n.id()); if (!c) return;
      const ajout = e.evt.shiftKey || e.evt.ctrlKey || e.evt.metaKey;
      const groupe = c.groupe && !e.evt.altKey ? doc.calques.filter((x) => x.groupe === c.groupe).map((x) => x.id) : [c.id];
      if (ajout) {
        const deja = groupe.every((id) => sel.includes(id));
        choisir(deja ? sel.filter((id) => !groupe.includes(id)) : [...new Set([...sel, ...groupe])]);
      } else if (!sel.includes(c.id)) choisir(groupe);
    });
    n.on('dragstart', () => {
      noter();
      n._depart = selection().map((c) => ({ id: c.id, x: c.x, y: c.y }));
      const c = calque(n.id()); n._origine = { x: n.x(), y: n.y(), cx: c.x, cy: c.y };
    });
    n.on('dragmove', (e) => {
      const c = calque(n.id()); if (!c) return;
      let dx = n.x() - n._origine.x, dy = n.y() - n._origine.y;
      if (!e.evt.altKey) { const s = aimanter(dx, dy, n); dx = s.dx; dy = s.dy; } else guides.destroyChildren();
      for (const d of n._depart || []) {
        const x = calque(d.id); if (!x) continue;
        x.x = d.x + dx; x.y = d.y + dy;
        scene.placer(x);
      }
      majChampsPosition();
      guides.batchDraw();
    });
    n.on('dragend', () => {
      guides.destroyChildren(); guides.batchDraw();
      for (const d of n._depart || []) { const x = calque(d.id); if (x) { x.x = arrondi(x.x); x.y = arrondi(x.y); scene.placer(x); } }
      apresChangement(false);
    });
  }

  // guides magnétiques : bords et centres des slides, marges, autres éléments
  function aimanter(dx, dy, n) {
    guides.destroyChildren();
    const ids = new Set(sel);
    const bloc = boiteDe(n._depart, dx, dy);
    const seuil = 7 / zoom;
    const vx = [], vy = [];
    for (let p = 0; p < doc.pages; p++) {
      const x0 = p * W();
      vx.push(x0, x0 + W() / 2, x0 + W(), x0 + W() * 0.06, x0 + W() * 0.94);
    }
    vy.push(0, H() / 2, H(), H() * 0.06, H() * 0.94);
    for (const c of doc.calques) {
      if (ids.has(c.id) || c.visible === false) continue;
      const b = boiteRotation(c);
      vx.push(b.x, b.x + b.l / 2, b.x + b.l); vy.push(b.y, b.y + b.h / 2, b.y + b.h);
    }
    const choisirLigne = (cands, bords) => {
      let meilleur = null;
      for (const v of cands) for (const b of bords) { const d = v - b; if (Math.abs(d) <= seuil && (!meilleur || Math.abs(d) < Math.abs(meilleur.d))) meilleur = { d, v }; }
      return meilleur;
    };
    const sx = choisirLigne(vx, [bloc.x, bloc.x + bloc.l / 2, bloc.x + bloc.l]);
    const sy = choisirLigne(vy, [bloc.y, bloc.y + bloc.h / 2, bloc.y + bloc.h]);
    const trait = { stroke: '#ff4fa3', strokeWidth: 1 / zoom, dash: [4 / zoom, 3 / zoom] };
    if (sx) { dx += sx.d; guides.add(new Konva.Line({ points: [sx.v, -2000, sx.v, H() + 2000], ...trait })); }
    if (sy) { dy += sy.d; guides.add(new Konva.Line({ points: [-2000, sy.v, W() * doc.pages + 2000, sy.v], ...trait })); }
    return { dx, dy };
  }
  function boiteRotation(c) {
    const h = M.hauteurAffichee(c);
    const a = (c.rotation || 0) * Math.PI / 180;
    if (!a) return { x: c.x, y: c.y, l: c.l, h };
    const cx = c.x + c.l / 2, cy = c.y + h / 2, co = Math.abs(Math.cos(a)), si = Math.abs(Math.sin(a));
    const l2 = c.l * co + h * si, h2 = c.l * si + h * co;
    return { x: cx - l2 / 2, y: cy - h2 / 2, l: l2, h: h2 };
  }
  function boiteDe(depart, dx, dy) {
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const d of depart || []) {
      const c = calque(d.id); if (!c) continue;
      const b = boiteRotation({ ...c, x: d.x + dx, y: d.y + dy });
      x0 = Math.min(x0, b.x); y0 = Math.min(y0, b.y); x1 = Math.max(x1, b.x + b.l); y1 = Math.max(y1, b.y + b.h);
    }
    return { x: x0, y: y0, l: x1 - x0, h: y1 - y0 };
  }

  // ---------------------------------------------------------------- redimensionner, tourner
  function debutTransformation() {
    noter();
    for (const n of tr.nodes()) {
      const c = calque(n.id()); if (!c) continue;
      n._avant = { l: c.l, h: M.hauteurAffichee(c), taille: c.taille, rec: c.recadrage && { ...c.recadrage } };
    }
  }
  const coin = (a) => ['top-left', 'top-right', 'bottom-left', 'bottom-right'].includes(a);
  function pendantTransformation() {
    const ancre = tr.getActiveAnchor();
    if (ancre === 'rotater') { majChampsPosition(); return; }
    for (const n of tr.nodes()) {
      const c = calque(n.id()); if (!c || !n._avant) continue;
      // côtés d'un texte : on change la largeur et le texte se recoupe tout de suite (sans l'étirer)
      if (c.type === 'texte' && !coin(ancre)) {
        if (ancre === 'middle-left' || ancre === 'middle-right') {
          c.l = Math.max(10, n.width() * n.scaleX());
        } else {
          c.hauteurFixe = true; c.h = Math.max(10, n.height() * n.scaleY());
        }
        c.x = n.x() - c.l / 2; c.y = n.y() - M.hauteurAffichee(c) / 2; c.rotation = n.rotation();
        scene.placer(c);
      } else if (c.type === 'image' && !coin(ancre) && c.media) {
        const e = M.image(c.media);
        const l1 = Math.max(10, n.width() * n.scaleX()), h1 = Math.max(10, n.height() * n.scaleY());
        if (e && e.ok) c.recadrage = M.recadrageApresRedim(n._avant.rec, e.img.naturalWidth, e.img.naturalHeight, n._avant.l, n._avant.h, l1, h1);
        c.l = l1; c.h = h1; c.x = n.x() - l1 / 2; c.y = n.y() - h1 / 2; c.rotation = n.rotation();
        scene.placer(c);
      }
    }
    majChampsPosition();
  }
  function finTransformation() {
    const ancre = tr.getActiveAnchor();
    for (const n of tr.nodes()) {
      const c = calque(n.id()); if (!c) continue;
      const sx = n.scaleX(), sy = n.scaleY();
      if (c.type === 'texte') {
        if (Math.abs(sx - 1) > 1e-4 || Math.abs(sy - 1) > 1e-4) {  // coin : tout le texte grandit
          const k = sx;
          c.taille = arrondi(c.taille * k, 2); c.l = c.l * k; c.espacement = arrondi((c.espacement || 0) * k, 2);
          if (c.hauteurFixe) c.h = c.h * k;
          if (c.contour) c.contour.epaisseur = arrondi(c.contour.epaisseur * k, 2);
          if (c.ombre) { c.ombre.flou *= k; c.ombre.dx *= k; c.ombre.dy *= k; }
        }
      } else {
        c.l = Math.max(2, n.width() * sx); c.h = Math.max(1, n.height() * sy);
      }
      c.rotation = arrondi(n.rotation(), 2);
      c.x = arrondi(n.x() - c.l / 2); c.y = arrondi(n.y() - M.hauteurAffichee(c) / 2);
      c.l = arrondi(c.l); if (c.type !== 'texte' || c.hauteurFixe) c.h = arrondi(c.h);
      n._avant = null;
      scene.placer(c);
    }
    if (ancre) { /* rien */ }
    apresChangement(true);
  }

  // ---------------------------------------------------------------- sélection par rectangle
  function brancherSelectionRectangle() {
    const rect = new Konva.Rect({ fill: 'rgba(74,163,255,.12)', stroke: '#4aa3ff', strokeWidth: 1, visible: false, listening: false });
    let depart = null;
    scene.stage.on('mousedown', (e) => {
      if (e.target !== scene.stage && e.target.getParent() !== scene.fond) return;
      if (recadrage) return;
      const p = scene.contenu.getRelativePointerPosition();
      depart = p; rect.setAttrs({ x: p.x, y: p.y, width: 0, height: 0, visible: true, strokeWidth: 1 / zoom });
      if (!rect.getParent()) scene.outils.add(rect);
    });
    scene.stage.on('mousemove', () => {
      if (!depart) return;
      const p = scene.contenu.getRelativePointerPosition();
      rect.setAttrs({ x: Math.min(p.x, depart.x), y: Math.min(p.y, depart.y), width: Math.abs(p.x - depart.x), height: Math.abs(p.y - depart.y) });
      scene.outils.batchDraw();
    });
    window.addEventListener('mouseup', () => {
      if (!depart) return;
      const b = rect.getClientRect({ relativeTo: scene.contenu });
      depart = null; rect.visible(false); scene.outils.batchDraw();
      if (b.width < 4 && b.height < 4) return;
      const pris = doc.calques.filter((c) => c.visible !== false && !c.verrou).filter((c) => {
        const r = boiteRotation(c); return r.x >= b.x && r.y >= b.y && r.x + r.l <= b.x + b.width && r.y + r.h <= b.y + b.height;
      });
      choisir(pris.map((c) => c.id));
    });
  }

  // ---------------------------------------------------------------- affichage
  function majZoom() {
    const z = $('zone-scene');
    if (zoomAuto) {
      const zl = (z.clientWidth - 2 * PAD - 10) / (W() * doc.pages), zh = (z.clientHeight - 2 * PAD - 10) / H();
      zoom = Math.max(0.05, Math.min(zh, Math.max(zl, Math.min(zh, 0.2)), 1));
    }
    scene.stage.size({ width: W() * doc.pages * zoom + 2 * PAD, height: H() * zoom + 2 * PAD });
    scene.stage.scale({ x: zoom, y: zoom });
    scene.stage.position({ x: PAD, y: PAD });
    $('scene').style.width = scene.stage.width() + 'px';
    tr.anchorSize(10); tr.borderStrokeWidth(1);
    dessinerCadres();
    scene.dessiner(); scene.outils.batchDraw();
  }
  function dessinerCadres() {
    cadres.destroyChildren();
    const L = W() * doc.pages;
    // zones hors du post assombries (les éléments qui dépassent restent visibles, en transparence)
    const sombre = 'rgba(12,11,10,.72)';
    cadres.add(new Konva.Rect({ x: -5000, y: -5000, width: L + 10000, height: 5000, fill: sombre }));
    cadres.add(new Konva.Rect({ x: -5000, y: H(), width: L + 10000, height: 5000, fill: sombre }));
    cadres.add(new Konva.Rect({ x: -5000, y: 0, width: 5000, height: H(), fill: sombre }));
    cadres.add(new Konva.Rect({ x: L, y: 0, width: 5000, height: H(), fill: sombre }));
    for (let p = 1; p < doc.pages; p++) cadres.add(new Konva.Line({ points: [p * W(), 0, p * W(), H()], stroke: 'rgba(255,255,255,.55)', strokeWidth: 1 / zoom, dash: [6 / zoom, 5 / zoom] }));
    for (let p = 0; p < doc.pages; p++) cadres.add(new Konva.Text({ x: p * W(), y: -22 / zoom, text: `Slide ${p + 1} / ${doc.pages}`, fontSize: 12 / zoom, fill: '#9c9a92' }));
    cadres.batchDraw();
  }

  function toutRedessiner() {
    scene.synchroniser(doc);
    majZoom();
    majTransformer();
    listeCalques();
    proprietes();
    barrePages();
    entete();
  }
  function apresChangement(panneau = true) {
    scene.synchroniser(doc);
    majTransformer();
    listeCalques();
    if (panneau) proprietes(); else majChampsPosition();
    sauverBientot();
  }

  function majTransformer() {
    const noeuds = sel.map((id) => scene.noeud(id)).filter((n) => n && n.visible());
    const cs = selection();
    tr.nodes(noeuds);
    const verrou = cs.some((c) => c.verrou);
    tr.resizeEnabled(!verrou); tr.rotateEnabled(!verrou);
    const seul = cs.length === 1 ? cs[0] : null;
    tr.keepRatio(!seul || seul.type !== 'forme');
    tr.enabledAnchors(seul && seul.forme === 'ligne' ? ['middle-left', 'middle-right'] :
      ['top-left', 'top-center', 'top-right', 'middle-right', 'middle-left', 'bottom-left', 'bottom-center', 'bottom-right']);
    scene.outils.batchDraw();
  }
  function choisir(ids) {
    if (recadrage) finRecadrage(true);
    sel = ids.filter((id) => calque(id));
    majTransformer(); listeCalques(); proprietes();
  }

  // ---------------------------------------------------------------- panneau des calques
  function listeCalques() {
    const z = $('liste-calques');
    const liste = [...doc.calques].reverse();
    let groupePrec = null;
    z.innerHTML = liste.map((c) => {
      const debut = c.groupe && c.groupe !== groupePrec; groupePrec = c.groupe;
      return `<div class="calque-ligne${sel.includes(c.id) ? ' sel' : ''}${c.visible === false ? ' cache' : ''}${debut ? ' groupe-debut' : ''}" draggable="true" data-id="${c.id}">
        <span class="ic">${icone(c)}</span><span class="nm">${E(nomCalque(c))}</span>
        ${c.zone ? '<span class="badge">à remplir</span>' : ''}${c.groupe ? '<span class="grp" title="Groupe">⛓</span>' : ''}
        ${c.page != null ? `<span class="grp" title="Limité à la slide ${c.page + 1}">S${c.page + 1}</span>` : ''}
        <button class="bt" data-oeil title="${c.visible === false ? 'Afficher' : 'Masquer'}">${c.visible === false ? '◌' : '●'}</button>
        <button class="bt" data-verrou title="${c.verrou ? 'Déverrouiller' : 'Verrouiller'}">${c.verrou ? '🔒︎' : '🔓︎'}</button></div>`;
    }).join('') || '<p class="aide">Aucun calque : ajoute un texte, une image ou un élément.</p>';
  }
  $('liste-calques').addEventListener('click', (e) => {
    const l = e.target.closest('.calque-ligne'); if (!l) return;
    const c = calque(l.dataset.id); if (!c) return;
    if (e.target.closest('[data-oeil]')) { noter(); c.visible = c.visible === false; apresChangement(); return; }
    if (e.target.closest('[data-verrou]')) { noter(); c.verrou = !c.verrou; apresChangement(); return; }
    if (e.shiftKey || e.ctrlKey || e.metaKey) choisir(sel.includes(c.id) ? sel.filter((x) => x !== c.id) : [...sel, c.id]);
    else choisir([c.id]);
  });
  $('liste-calques').addEventListener('dblclick', (e) => {
    const l = e.target.closest('.calque-ligne'); if (!l) return;
    const c = calque(l.dataset.id);
    const n = prompt('Nom du calque', nomCalque(c));
    if (n !== null) { noter(); c.nom = n.trim().slice(0, 80); apresChangement(); }
  });
  let glisse = null;
  $('liste-calques').addEventListener('dragstart', (e) => { const l = e.target.closest('.calque-ligne'); if (!l) return; glisse = l.dataset.id; e.dataTransfer.effectAllowed = 'move'; });
  $('liste-calques').addEventListener('dragover', (e) => {
    if (!glisse) return; e.preventDefault();
    document.querySelectorAll('.calque-ligne.cible').forEach((x) => x.classList.remove('cible'));
    const l = e.target.closest('.calque-ligne'); if (l) l.classList.add('cible');
  });
  $('liste-calques').addEventListener('drop', (e) => {
    e.preventDefault();
    const l = e.target.closest('.calque-ligne');
    document.querySelectorAll('.calque-ligne.cible').forEach((x) => x.classList.remove('cible'));
    if (!glisse || !l || l.dataset.id === glisse) { glisse = null; return; }
    noter();
    const deplaces = sel.includes(glisse) ? selection() : [calque(glisse)];
    const ids = new Set(deplaces.map((c) => c.id));
    doc.calques = doc.calques.filter((c) => !ids.has(c.id));
    // la ligne cible est au-dessus dans la liste : les calques passent juste devant elle
    const i = doc.calques.findIndex((c) => c.id === l.dataset.id);
    doc.calques.splice(i + 1, 0, ...deplaces);
    glisse = null;
    apresChangement();
  });

  // ---------------------------------------------------------------- panneau des propriétés
  const champsPolices = () => {
    const droites = M.catalogue.filter((p) => !p.droite);
    const groupes = {};
    for (const p of droites) (groupes[p.categorie] = groupes[p.categorie] || []).push(p);
    return Object.entries(groupes).map(([cat, ps]) => `<optgroup label="${E(cat)}">${ps.map((p) => `<option value="${p.id}">${E(p.nom)}</option>`).join('')}</optgroup>`).join('');
  };
  const droite = (id) => (M.catalogue.find((p) => p.id === id)?.droite) || id;
  const optionsPoids = (id, v) => (M.catalogue.find((p) => p.id === id)?.poids || [400]).map((p) => `<option value="${p}"${p === v ? ' selected' : ''}>${NOMS_POIDS[p] || p}</option>`).join('');
  const nuancier = (k, v) => `<div class="nuancier"><input type="color" data-k="${k}" value="${v || '#ffffff'}">${(doc.palette || []).map((c) => `<button class="pastille-c" style="background:${c}" data-couleur="${k}" data-v="${c}" title="${c}"></button>`).join('')}</div>`;
  const rang = (lib, k, v, min, max, pas, unite = '') => `<div class="rang"><span>${lib}</span><input type="range" data-k="${k}" data-n min="${min}" max="${max}" step="${pas}" value="${v}"><span class="v" data-v-de="${k}">${arrondi(v, 2)}${unite}</span></div>`;
  const nombre = (lib, k, v, pas = 1) => `<label class="ch">${lib}<input type="number" data-k="${k}" data-n step="${pas}" value="${arrondi(v, 2)}"></label>`;
  const caseC = (lib, k, v, extra = '') => `<label class="case"><input type="checkbox" data-k="${k}" data-b${v ? ' checked' : ''} ${extra}> ${lib}</label>`;

  function blocPosition(c) {
    return `<div class="bloc"><div class="titre">Position et taille</div>
      <div class="ligne" style="--n:4">${nombre('X', 'x', c.x)}${nombre('Y', 'y', c.y)}${nombre('Larg.', 'l', c.l)}${nombre('Haut.', 'h', M.hauteurAffichee(c))}</div>
      <div class="ligne">${nombre('Rotation °', 'rotation', c.rotation || 0)}${nombre('Opacité %', 'opacite100', Math.round((c.opacite ?? 1) * 100))}</div>
      ${caseC(`Limiter à sa slide (slide ${pageDe(c) + 1})`, 'limite', c.page != null)}
      <div class="boutons"><button data-act="devant">Devant</button><button data-act="derriere">Derrière</button><button data-act="premier">Tout devant</button><button data-act="fond">Tout derrière</button></div>
      <div class="boutons"><button data-act="aligner-page-h">Centrer dans la slide ↔</button><button data-act="aligner-page-v">↕</button><button data-act="miroirH">Miroir ↔</button><button data-act="miroirV">Miroir ↕</button></div>
      <div class="boutons"><button data-act="dupliquer">Dupliquer</button><button data-act="verrou">${c.verrou ? 'Déverrouiller' : 'Verrouiller'}</button><button data-act="supprimer" class="rouge">Supprimer</button></div></div>`;
  }
  function blocOmbre(c) {
    const o = c.ombre;
    return `<div class="bloc"><div class="titre">Ombre ${caseC('', 'aOmbre', !!o)}</div>${o ? `${nuancier('ombre.couleur', o.couleur)}
      ${rang('Flou', 'ombre.flou', o.flou, 0, 120, 1)}${rang('Décalage X', 'ombre.dx', o.dx, -80, 80, 1)}${rang('Décalage Y', 'ombre.dy', o.dy, -80, 80, 1)}${rang('Opacité', 'ombre.opacite', o.opacite, 0, 1, 0.05)}` : ''}</div>`;
  }
  function blocContour(c, lib = 'Contour') {
    const o = c.contour;
    return `<div class="bloc"><div class="titre">${lib} ${caseC('', 'aContour', !!o)}</div>${o ? `${nuancier('contour.couleur', o.couleur)}${rang('Épaisseur', 'contour.epaisseur', o.epaisseur, 0, 40, 0.5)}` : ''}</div>`;
  }
  function blocZone(c) {
    if (c.type === 'forme') return '';
    const z = c.zone;
    return `<div class="bloc zone-remplir">${caseC('<b>Zone à remplir dans le modèle</b>', 'aZone', !!z)}
      ${z ? `<label class="ch">Nom du champ<input type="text" data-k="zone.libelle" value="${E(z.libelle)}" maxlength="60"></label>
      <label class="ch">Aide affichée (facultatif)<input type="text" data-k="zone.aide" value="${E(z.aide || '')}" maxlength="160" placeholder="ex. un prénom, 10 lettres maxi"></label>
      ${c.type === 'texte' ? caseC('Réduire la taille si le texte est trop long', 'ajuster', c.ajuster) : '<span class="aide">La photo choisie remplit le cadre ; on peut la recadrer.</span>'}` : '<span class="aide">Coche pour que ce texte ou cette image se remplisse depuis un formulaire (pratique sur téléphone).</span>'}</div>`;
  }

  function propsTexte(c) {
    const italique = M.catalogue.find((p) => p.id === droite(c.police))?.italique;
    const estItal = !!M.catalogue.find((p) => p.id === c.police)?.droite;
    return `<h3>Texte <small>${E(nomCalque(c))}</small></h3>
      <div class="bloc"><textarea data-k="texte" rows="4">${E(c.texte)}</textarea><span class="aide">Entoure des mots d'*étoiles* pour les mettre en avant.</span></div>
      <div class="bloc"><div class="titre">Police</div>
        <select data-k="policeDroite" style="font-family:'${M.famille(c.police, c.poids)}'">${champsPolices()}</select>
        <div class="ligne"><label class="ch">Graisse<select data-k="poids" data-n>${optionsPoids(c.police, c.poids)}</select></label>
          <label class="ch">&nbsp;<button data-act="italique" class="${estItal ? 'actif' : ''}" ${italique || estItal ? '' : 'disabled title="Pas d\'italique pour cette police"'}><i>Italique</i></button></label></div>
        <div class="ligne" style="--n:3">${nombre('Taille', 'taille', c.taille, 0.5)}${nombre('Interligne', 'interligne', c.interligne, 0.05)}${nombre('Espacement', 'espacement', c.espacement, 0.5)}</div>
        <div class="seg">${['gauche', 'centre', 'droite', 'justifie'].map((a) => `<button data-align="${a}" class="${c.align === a ? 'actif' : ''}">${{ gauche: 'Gauche', centre: 'Centre', droite: 'Droite', justifie: 'Justifié' }[a]}</button>`).join('')}</div>
        ${caseC('Majuscules', 'majuscules', c.majuscules)}
        ${caseC('Hauteur fixe (le texte se cale dans le cadre)', 'hauteurFixe', c.hauteurFixe)}
        ${c.hauteurFixe ? `<div class="seg">${['haut', 'milieu', 'bas'].map((a) => `<button data-vertical="${a}" class="${c.vertical === a ? 'actif' : ''}">${{ haut: 'En haut', milieu: 'Au milieu', bas: 'En bas' }[a]}</button>`).join('')}</div>` : ''}
      </div>
      <div class="bloc"><div class="titre">Couleur</div>${nuancier('couleur', c.couleur)}</div>
      <div class="bloc"><div class="titre">Mots *mis en avant*</div>${nuancier('accent.couleur', c.accent.couleur)}
        <div class="ligne"><label class="ch">Police<select data-k="accent.police"><option value="">Même police</option>${champsPolices().replace(`value="${c.accent.police}"`, `value="${c.accent.police}" selected`)}</select></label>
        <label class="ch">Graisse<select data-k="accent.poids" data-n><option value="">Même graisse</option>${optionsPoids(c.accent.police || c.police, c.accent.poids)}</select></label></div></div>
      ${blocContour(c)}${blocOmbre(c)}
      <div class="bloc"><div class="titre">Texture</div><div class="seg">${[['', 'Aucune'], ['encre', 'Encre usée'], ['grain', 'Grain']].map(([v, l]) => `<button data-texture="${v}" class="${(c.texture || '') === v ? 'actif' : ''}">${l}</button>`).join('')}</div>
        ${c.texture ? rang('Intensité', 'intensite', c.intensite, 0, 1, 0.05) : ''}</div>
      ${blocZone(c)}${blocPosition(c)}`;
  }
  function propsImage(c) {
    const f = c.filtres;
    const e = c.media && M.image(c.media);
    const z = e && e.ok ? M.zoomDe(c.recadrage, e.img.naturalWidth, e.img.naturalHeight, c.l, c.h) : 1;
    return `<h3>Image <small>${E(nomCalque(c))}</small></h3>
      <div class="bloc"><div class="boutons"><button data-act="remplacer">${c.media ? "Remplacer l'image" : 'Choisir une image'}</button>
        ${c.media ? `<button data-act="recadrer" class="${recadrage ? 'actif' : ''}">${recadrage ? 'Terminer le recadrage' : 'Recadrer'}</button>` : ''}</div>
        ${c.media ? `${rang('Zoom', 'zoomImage', arrondi(z, 2), 1, 5, 0.01)}<div class="boutons"><button data-act="couvrir">Remplir le cadre</button><button data-act="adapter">Cadre aux proportions de l'image</button></div>
        <span class="aide">Double-clic sur l'image pour la déplacer dans son cadre.</span>` : ''}</div>
      <div class="bloc"><div class="titre">Filtres</div>
        <div class="boutons"><button data-filtre="aucun">Aucun</button><button data-filtre="archive">Archive</button><button data-filtre="nb">Noir et blanc</button><button data-filtre="nuit">Nuit</button></div>
        ${rang('Sépia', 'filtres.sepia', f.sepia, 0, 1, 0.05)}${rang('Noir et blanc', 'filtres.gris', f.gris, 0, 1, 0.05)}
        ${rang('Luminosité', 'filtres.luminosite', f.luminosite, -1, 1, 0.05)}${rang('Contraste', 'filtres.contraste', f.contraste, -1, 1, 0.05)}
        ${rang('Saturation', 'filtres.saturation', f.saturation, -1, 1, 0.05)}${rang('Flou', 'filtres.flou', f.flou, 0, 40, 0.5)}</div>
      <div class="bloc"><div class="titre">Forme du cadre</div><div class="seg">
        <button data-masque="" class="${!c.masque ? 'actif' : ''}">Droit</button><button data-masque="rect" class="${c.masque?.type === 'rect' ? 'actif' : ''}">Arrondi</button>
        <button data-masque="ellipse" class="${c.masque?.type === 'ellipse' ? 'actif' : ''}">Rond</button>${c.masque?.type === 'chemin' ? '<button class="actif">Libre</button>' : ''}</div>
        ${c.masque?.type === 'rect' ? rang('Arrondi', 'masque.rayon', c.masque.rayon, 0, Math.round(Math.min(c.l, c.h) / 2), 1) : ''}</div>
      ${blocContour(c)}${blocOmbre(c)}${blocZone(c)}${blocPosition(c)}`;
  }
  function propsForme(c) {
    return `<h3>Forme <small>${E(nomCalque(c))}</small></h3>
      <div class="bloc"><div class="seg">${[['rect', 'Rectangle'], ['ellipse', 'Ellipse'], ['ligne', 'Ligne']].map(([v, l]) => `<button data-forme="${v}" class="${c.forme === v ? 'actif' : ''}">${l}</button>`).join('')}${c.forme === 'chemin' ? '<button class="actif">Libre</button>' : ''}</div>
        ${c.forme === 'rect' ? rang('Arrondi', 'rayon', c.rayon || 0, 0, Math.round(Math.min(c.l, c.h) / 2), 1) : ''}</div>
      ${c.forme !== 'ligne' ? `<div class="bloc"><div class="titre">Remplissage ${caseC('', 'aRemplissage', !!c.remplissage)}</div>${c.remplissage ? nuancier('remplissage', c.remplissage) : ''}</div>` : ''}
      ${blocContour(c, c.forme === 'ligne' ? 'Trait' : 'Contour')}${blocOmbre(c)}${blocPosition(c)}`;
  }
  function propsMulti(cs) {
    const groupe = cs.every((c) => c.groupe && c.groupe === cs[0].groupe);
    return `<h3>${cs.length} éléments</h3>
      <div class="bloc"><div class="titre">Aligner</div>
        <div class="boutons"><button data-aligner="g">Gauches</button><button data-aligner="cx">Centres ↔</button><button data-aligner="d">Droites</button></div>
        <div class="boutons"><button data-aligner="h">Hauts</button><button data-aligner="cy">Milieux ↕</button><button data-aligner="b">Bas</button></div>
        <div class="boutons"><button data-aligner="rx">Répartir ↔</button><button data-aligner="ry">Répartir ↕</button></div></div>
      <div class="bloc"><div class="boutons">${groupe ? '<button data-act="degrouper">Dégrouper</button>' : '<button data-act="grouper">Grouper (Ctrl+G)</button>'}
        <button data-act="dupliquer">Dupliquer</button><button data-act="supprimer" class="rouge">Supprimer</button></div>
        <div class="boutons"><button data-act="devant">Devant</button><button data-act="derriere">Derrière</button></div>
        ${caseC('Limiter chacun à sa slide', 'limite', cs.every((c) => c.page != null))}</div>`;
  }
  function propsDocument() {
    const zones = doc.calques.filter((c) => c.zone).length;
    return `<h3>${doc.type === 'modele' ? 'Modèle' : 'Post'} <small>${doc.largeur} × ${doc.hauteur} · ${doc.pages} slide${doc.pages > 1 ? 's' : ''}</small></h3>
      <div class="bloc"><div class="seg"><button data-type-doc="post" class="${doc.type === 'post' ? 'actif' : ''}">Post</button><button data-type-doc="modele" class="${doc.type === 'modele' ? 'actif' : ''}">Modèle</button></div>
        <span class="aide">${doc.type === 'modele' ? `Un modèle sert de base : « Nouveau post » en fait une copie à remplir (${zones} zone${zones > 1 ? 's' : ''} à remplir).` : 'Un post est prêt à être exporté ou envoyé à Postiz.'}</span>
        <div class="boutons">${doc.type === 'modele' ? '<button data-act="nouveau-post" class="principal">Nouveau post depuis ce modèle</button>' : '<button data-act="en-modele">Enregistrer une copie comme modèle</button>'}</div></div>
      <div class="bloc"><label class="ch">Dossier<input type="text" data-k="docDossier" maxlength="60" value="${E(doc.dossier || '')}" placeholder="ex. 1871, Teasers"></label></div>
      <div class="bloc"><div class="titre">Fond</div>${nuancier('docFond', doc.fond)}</div>
      <div class="bloc"><div class="titre">Palette du post</div>
        <div class="nuancier">${(doc.palette || []).map((c, i) => `<button class="pastille-c" style="background:${c}" data-retirer-couleur="${i}" title="${c} (clic : retirer)"></button>`).join('')}
        <input type="color" id="nouvelle-couleur" value="#e0702f"><button data-act="ajouter-couleur">Ajouter</button></div>
        <span class="aide">Ces couleurs sont proposées partout dans l'éditeur.</span></div>
      <div class="bloc"><div class="titre">Décliner dans un autre format</div>
        <div class="boutons">${['4:5', '1:1', '9:16', '16:9'].filter((f) => f !== formatDoc()).map((f) => `<button data-decliner="${f}">${{ '4:5': 'Carrousel 4:5', '1:1': 'Carré 1:1', '9:16': 'Story 9:16', '16:9': 'Paysage 16:9' }[f]}</button>`).join('')}</div>
        <span class="aide">Crée une copie dans le nouveau format, éléments replacés. Tu la retouches ensuite.</span></div>
      <div class="bloc"><div class="titre">Raccourcis</div><span class="aide">Suppr : supprimer · Ctrl+D : dupliquer · Ctrl+C / Ctrl+V · Ctrl+G : grouper · Flèches : déplacer (Maj : ×10) · Alt en déplaçant : sans aimant · Clic sur un élément groupé + Alt : lui seul · Échap : désélectionner</span></div>`;
  }
  const formatDoc = () => ({ '1080x1350': '4:5', '1080x1080': '1:1', '1080x1920': '9:16', '1920x1080': '16:9' }[`${doc.largeur}x${doc.hauteur}`] || '');

  function proprietes() {
    const cs = selection();
    const z = $('props');
    const actif = document.activeElement;
    const cle = actif && z.contains(actif) ? actif.dataset.k : null;
    if (!cs.length) z.innerHTML = propsDocument();
    else if (cs.length > 1) z.innerHTML = propsMulti(cs);
    else z.innerHTML = cs[0].type === 'texte' ? propsTexte(cs[0]) : cs[0].type === 'image' ? propsImage(cs[0]) : propsForme(cs[0]);
    const sp = z.querySelector('select[data-k="policeDroite"]'); if (sp) sp.value = droite(cs[0].police);
    if (cle) { const x = z.querySelector(`[data-k="${CSS.escape(cle)}"]`); if (x && x.type !== 'range') x.focus(); }
  }
  function majChampsPosition() {
    const cs = selection(); if (cs.length !== 1) return;
    const c = cs[0];
    for (const [k, v] of [['x', c.x], ['y', c.y], ['l', c.l], ['h', M.hauteurAffichee(c)], ['rotation', c.rotation || 0]]) {
      const i = document.querySelector(`#props [data-k="${k}"]`); if (i && document.activeElement !== i) i.value = arrondi(v, 1);
    }
  }

  // modifications depuis le panneau
  function chemin(obj, k, v) {
    const p = k.split('.'); let o = obj;
    for (let i = 0; i < p.length - 1; i++) { if (o[p[i]] == null) o[p[i]] = {}; o = o[p[i]]; }
    o[p[p.length - 1]] = v;
  }
  const lire = (obj, k) => k.split('.').reduce((o, x) => (o == null ? o : o[x]), obj);
  function regler(k, v, cs = selection()) {
    if (k === 'docFond') { doc.fond = v; return; }
    if (k === 'docDossier') { doc.dossier = String(v).slice(0, 60); return; }
    for (const c of cs) {
      if (k === 'opacite100') c.opacite = Math.max(0, Math.min(1, v / 100));
      else if (k === 'h') { if (c.type === 'texte') c.hauteurFixe = true; c.h = Math.max(1, v); }
      else if (k === 'l' && c.type === 'image' && c.media) {
        const e = M.image(c.media);
        if (e && e.ok) c.recadrage = M.recadrageApresRedim(c.recadrage, e.img.naturalWidth, e.img.naturalHeight, c.l, c.h, Math.max(1, v), c.h);
        c.l = Math.max(1, v);
      } else if (k === 'policeDroite') {
        const ital = !!M.catalogue.find((p) => p.id === c.police)?.droite;
        const it = M.catalogue.find((p) => p.id === v)?.italique;
        c.police = ital && it ? it : v; c.poids = M.poidsProche(c.police, c.poids);
      } else if (k === 'poids') c.poids = M.poidsProche(c.police, v);
      else if (k === 'accent.police') { c.accent.police = v || null; if (c.accent.poids) c.accent.poids = M.poidsProche(c.accent.police || c.police, c.accent.poids); }
      else if (k === 'accent.poids') c.accent.poids = v ? M.poidsProche(c.accent.police || c.police, v) : null;
      else if (k === 'zoomImage') {
        const e = M.image(c.media); if (!e || !e.ok) continue;
        const r = c.recadrage;
        c.recadrage = M.recadrageCouvrant(e.img.naturalWidth, e.img.naturalHeight, c.l, c.h, (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2, Math.max(1, v));
      } else if (k === 'aOmbre') c.ombre = v ? { couleur: '#000000', opacite: 0.6, flou: 18, dx: 0, dy: 8 } : null;
      else if (k === 'aContour') c.contour = v ? { couleur: c.type === 'texte' ? '#000000' : '#f1dfba', epaisseur: c.type === 'texte' ? 3 : 2 } : null;
      else if (k === 'aRemplissage') c.remplissage = v ? (doc.palette?.[0] || '#e0702f') : null;
      else if (k === 'aZone') c.zone = v ? { libelle: c.nom || (c.type === 'image' ? 'Photo' : (c.texte || 'Texte').replace(/\*/g, '').slice(0, 30)), aide: '' } : null;
      else if (k === 'limite') c.page = v ? pageDe(c) : null;
      else chemin(c, k, v);
      if (c.type === 'texte' && ['policeDroite', 'poids', 'accent.police', 'accent.poids'].includes(k)) chargerPolicesDe(c);
    }
  }
  function chargerPolicesDe(c) {
    Promise.all([M.chargerPolice(c.police, c.poids), M.chargerPolice(c.accent.police || c.police, c.accent.poids || c.poids)])
      .then(() => { scene.synchroniser(doc); majTransformer(); });
  }
  const STRUCTURELS = new Set(['aOmbre', 'aContour', 'aRemplissage', 'aZone', 'policeDroite', 'hauteurFixe', 'limite', 'accent.police']);
  $('props').addEventListener('input', (e) => {
    const i = e.target; const k = i.dataset.k; if (!k || i.type === 'checkbox') return;
    let v = i.type === 'number' || i.type === 'range' || 'n' in i.dataset ? (i.value === '' ? null : Number(i.value)) : i.value;
    if (v === null && !['accent.poids'].includes(k)) return;
    if (i.tagName === 'SELECT' && k === 'accent.poids' && i.value === '') v = null;
    if (k === 'nom') return;
    noter('p:' + k);
    if (['x', 'y'].includes(k)) { for (const c of selection()) c[k] = v; }
    else if (k === 'rotation') { for (const c of selection()) c.rotation = v; }
    else if (k === 'l' && selection()[0]?.type !== 'image') { for (const c of selection()) c.l = Math.max(1, v); }
    else regler(k, v);
    const aff = document.querySelector(`#props [data-v-de="${CSS.escape(k)}"]`); if (aff) aff.textContent = arrondi(v, 2);
    scene.synchroniser(doc);
    if (recadrage) majFantome(); else majTransformer();
    if (k === 'texte') listeCalques();
    if (i.tagName === 'SELECT' || STRUCTURELS.has(k) || k === 'docFond') proprietes();
    if (k === 'docDossier') { sauverBientot(); return; }
    sauverBientot();
  });
  $('props').addEventListener('change', (e) => {
    const i = e.target; const k = i.dataset.k; if (!k || i.type !== 'checkbox') return;
    noter('c:' + k);
    if (k === 'hauteurFixe') for (const c of selection()) { c.hauteurFixe = i.checked; if (i.checked) c.h = M.hauteurTexte(c); }
    else if (k === 'majuscules' || k === 'ajuster') for (const c of selection()) c[k] = i.checked;
    else regler(k, i.checked);
    apresChangement(true);
  });
  $('props').addEventListener('click', async (e) => {
    const b = e.target.closest('button'); if (!b) return;
    const cs = selection(), c = cs[0];
    if (b.dataset.couleur) { noter('p:' + b.dataset.couleur); regler(b.dataset.couleur, b.dataset.v); apresChangement(true); return; }
    if (b.dataset.align) { noter(); cs.forEach((x) => { x.align = b.dataset.align; }); apresChangement(true); return; }
    if (b.dataset.vertical) { noter(); cs.forEach((x) => { x.vertical = b.dataset.vertical; }); apresChangement(true); return; }
    if (b.dataset.texture !== undefined) { noter(); cs.forEach((x) => { x.texture = b.dataset.texture; }); apresChangement(true); return; }
    if (b.dataset.forme) { noter(); cs.forEach((x) => { x.forme = b.dataset.forme; if (x.forme === 'ligne' && !x.contour) x.contour = { couleur: x.remplissage || '#f1dfba', epaisseur: 4 }; }); apresChangement(true); return; }
    if (b.dataset.masque !== undefined) { noter(); cs.forEach((x) => { x.masque = b.dataset.masque ? { type: b.dataset.masque, rayon: Math.min(x.l, x.h) * 0.08, d: '' } : null; }); apresChangement(true); return; }
    if (b.dataset.filtre) {
      noter();
      const p = { aucun: {}, archive: { sepia: 0.45, contraste: 0.12, luminosite: -0.06, saturation: -0.1 }, nb: { gris: 1, contraste: 0.15 }, nuit: { luminosite: -0.35, saturation: -0.3, contraste: 0.1 } }[b.dataset.filtre];
      cs.forEach((x) => { x.filtres = { sepia: 0, gris: 0, luminosite: 0, contraste: 0, saturation: 0, flou: 0, ...p }; });
      apresChangement(true); return;
    }
    if (b.dataset.aligner) { aligner(b.dataset.aligner); return; }
    if (b.dataset.typeDoc) { noter(); doc.type = b.dataset.typeDoc; apresChangement(true); entete(); return; }
    if (b.dataset.retirerCouleur !== undefined) { noter(); doc.palette.splice(Number(b.dataset.retirerCouleur), 1); apresChangement(true); return; }
    if (b.dataset.decliner) {
      await sauver();
      try { const d = await M.json(`/api/posts/${DID}/decliner`, 'POST', { format: b.dataset.decliner }); location.href = `/posts/${d.id}`; } catch (err) { toast(err.message); }
      return;
    }
    const a = b.dataset.act; if (!a) return;
    if (a === 'supprimer') supprimer();
    else if (a === 'dupliquer') dupliquer();
    else if (a === 'grouper') grouper();
    else if (a === 'degrouper') degrouper();
    else if (['devant', 'derriere', 'premier', 'fond'].includes(a)) ordre(a);
    else if (a === 'verrou') { noter(); cs.forEach((x) => { x.verrou = !x.verrou; }); apresChangement(true); }
    else if (a === 'miroirH' || a === 'miroirV') { noter(); cs.forEach((x) => { x[a] = !x[a]; }); apresChangement(true); }
    else if (a === 'aligner-page-h' || a === 'aligner-page-v') {
      noter();
      for (const x of cs) {
        const b2 = boiteRotation(x), p = pageDe(x);
        if (a === 'aligner-page-h') x.x += p * W() + W() / 2 - (b2.x + b2.l / 2); else x.y += H() / 2 - (b2.y + b2.h / 2);
      }
      apresChangement(true);
    } else if (a === 'italique') {
      noter();
      const id = M.catalogue.find((p) => p.id === c.police);
      c.police = id?.droite || id?.italique || c.police; c.poids = M.poidsProche(c.police, c.poids);
      chargerPolicesDe(c); apresChangement(true);
    } else if (a === 'remplacer') ouvrirMedias((m) => remplacerImage(c, m));
    else if (a === 'recadrer') { recadrage ? finRecadrage(true) : debutRecadrage(c.id); }
    else if (a === 'couvrir' || a === 'adapter') {
      const e2 = M.image(c.media); if (!e2 || !e2.ok) return;
      noter();
      const nw = e2.img.naturalWidth, nh = e2.img.naturalHeight;
      if (a === 'adapter') { const cx = c.x + c.l / 2, cy = c.y + c.h / 2; c.h = c.l * nh / nw; c.x = cx - c.l / 2; c.y = cy - c.h / 2; }
      c.recadrage = M.recadrageCouvrant(nw, nh, c.l, c.h);
      apresChangement(true);
    } else if (a === 'ajouter-couleur') { noter(); doc.palette = [...new Set([...(doc.palette || []), $('nouvelle-couleur').value.toLowerCase()])].slice(0, 16); apresChangement(true); }
    else if (a === 'nouveau-post' || a === 'en-modele') copierEn(a);
  });

  async function copierEn(a) {
    const nom = prompt(a === 'en-modele' ? 'Nom du nouveau modèle' : `Nom du nouveau post (copie de « ${doc.nom} »)`,
      a === 'en-modele' ? `${doc.nom} (modèle)` : '');
    if (nom === null || !nom.trim()) return;
    await sauver();
    try {
      const d = await M.json(`/api/posts/${DID}/dupliquer`, 'POST', { type: a === 'en-modele' ? 'modele' : 'post', nom: nom.trim() });
      location.href = a === 'nouveau-post' && d.calques.some((x) => x.zone) ? `/posts/${d.id}/remplir` : `/posts/${d.id}`;
    } catch (err) { toast(err.message); }
  }
  document.addEventListener('click', (e) => { const b = e.target.closest('[data-act-entete]'); if (b) copierEn(b.dataset.actEntete); });

  // ---------------------------------------------------------------- actions sur la sélection
  function supprimer() {
    const cs = selection(); if (!cs.length) return;
    noter();
    const ids = new Set(cs.map((c) => c.id));
    doc.calques = doc.calques.filter((c) => !ids.has(c.id));
    sel = []; apresChangement(true);
  }
  function cloner(cs, dx = 30, dy = 30) {
    const groupes = {};
    return cs.map((c) => {
      const n = JSON.parse(JSON.stringify(c)); n.id = M.id(); n.x += dx; n.y += dy;
      if (n.groupe) n.groupe = groupes[n.groupe] = groupes[n.groupe] || M.id();
      return n;
    });
  }
  function inserer(nouveaux) {
    // juste au-dessus du calque sélectionné le plus haut, sinon tout en haut
    const idx = Math.max(-1, ...sel.map((id) => doc.calques.findIndex((c) => c.id === id)));
    if (idx >= 0) doc.calques.splice(idx + 1, 0, ...nouveaux); else doc.calques.push(...nouveaux);
    sel = nouveaux.map((c) => c.id);
    nouveaux.forEach((c) => { if (c.type === 'texte') chargerPolicesDe(c); });
    apresChangement(true);
  }
  function dupliquer() { const cs = selection(); if (!cs.length) return; noter(); inserer(cloner(cs)); }
  function grouper() {
    const cs = selection(); if (cs.length < 2) return;
    noter(); const g = M.id(); cs.forEach((c) => { c.groupe = g; });
    // les calques d'un groupe se suivent dans l'ordre d'affichage
    const ids = new Set(cs.map((c) => c.id));
    const haut = Math.max(...cs.map((c) => doc.calques.indexOf(c)));
    const reste = doc.calques.filter((c) => !ids.has(c.id));
    const pos = reste.indexOf(doc.calques.slice(haut + 1).find((c) => !ids.has(c.id)));
    reste.splice(pos < 0 ? reste.length : pos, 0, ...doc.calques.filter((c) => ids.has(c.id)));
    doc.calques = reste;
    apresChangement(true);
  }
  function degrouper() { const cs = selection(); noter(); cs.forEach((c) => { c.groupe = null; }); apresChangement(true); }
  function ordre(a) {
    const cs = selection(); if (!cs.length) return;
    noter();
    const ids = new Set(cs.map((c) => c.id));
    const bloc = doc.calques.filter((c) => ids.has(c.id));
    let reste = doc.calques.filter((c) => !ids.has(c.id));
    if (a === 'premier') reste = [...reste, ...bloc];
    else if (a === 'fond') reste = [...bloc, ...reste];
    else {
      const i0 = doc.calques.indexOf(bloc[0]), i1 = doc.calques.indexOf(bloc[bloc.length - 1]);
      if (a === 'devant') { const suivant = doc.calques.slice(i1 + 1).find((c) => !ids.has(c.id)); const p = suivant ? reste.indexOf(suivant) + 1 : reste.length; reste.splice(p, 0, ...bloc); }
      else { const prec = doc.calques.slice(0, i0).reverse().find((c) => !ids.has(c.id)); const p = prec ? reste.indexOf(prec) : 0; reste.splice(p, 0, ...bloc); }
    }
    doc.calques = reste;
    apresChangement(true);
  }
  function aligner(a) {
    const cs = selection(); if (cs.length < 2) return;
    noter();
    const bs = cs.map((c) => ({ c, b: boiteRotation(c) }));
    const x0 = Math.min(...bs.map((o) => o.b.x)), x1 = Math.max(...bs.map((o) => o.b.x + o.b.l));
    const y0 = Math.min(...bs.map((o) => o.b.y)), y1 = Math.max(...bs.map((o) => o.b.y + o.b.h));
    for (const { c, b } of bs) {
      if (a === 'g') c.x += x0 - b.x; if (a === 'd') c.x += x1 - (b.x + b.l); if (a === 'cx') c.x += (x0 + x1) / 2 - (b.x + b.l / 2);
      if (a === 'h') c.y += y0 - b.y; if (a === 'b') c.y += y1 - (b.y + b.h); if (a === 'cy') c.y += (y0 + y1) / 2 - (b.y + b.h / 2);
    }
    if (a === 'rx' || a === 'ry') {
      const ax = a === 'rx';
      bs.sort((p, q) => (ax ? p.b.x - q.b.x : p.b.y - q.b.y));
      const total = bs.reduce((s, o) => s + (ax ? o.b.l : o.b.h), 0);
      const vide = ((ax ? x1 - x0 : y1 - y0) - total) / (bs.length - 1);
      let pos = ax ? x0 : y0;
      for (const { c, b } of bs) { if (ax) c.x += pos - b.x; else c.y += pos - b.y; pos += (ax ? b.l : b.h) + vide; }
    }
    apresChangement(true);
  }

  // ---------------------------------------------------------------- ajout d'éléments
  const pal = (i, d) => (doc.palette && doc.palette[i]) || d;
  function texteBase(o) {
    const p = pageCourante;
    return { id: M.id(), type: 'texte', nom: '', texte: 'Votre texte', police: 'ebgaramond', poids: 600, taille: 64, interligne: 1.25, espacement: 0,
      couleur: pal(2, '#f1dfba'), accent: { couleur: pal(1, '#e0702f'), police: null, poids: null }, align: 'gauche', vertical: 'haut',
      majuscules: false, hauteurFixe: false, ajuster: false, contour: null, ombre: null, texture: '', intensite: 0.5,
      x: p * W() + W() * 0.1, y: H() * 0.42, l: W() * 0.8, h: 80, rotation: 0, opacite: 1, visible: true, verrou: false, groupe: null, page: null, zone: null, ...o };
  }
  function forme(o) {
    const p = pageCourante;
    return { id: M.id(), type: 'forme', nom: '', forme: 'rect', d: '', remplissage: pal(1, '#e0702f'), contour: null, rayon: 0, ombre: null,
      x: p * W() + W() * 0.3, y: H() * 0.4, l: W() * 0.4, h: H() * 0.2, rotation: 0, opacite: 1, visible: true, verrou: false, groupe: null, page: null, zone: null, ...o };
  }
  function image(o) {
    const p = pageCourante;
    return { id: M.id(), type: 'image', nom: '', media: null, recadrage: { x0: 0, y0: 0, x1: 1, y1: 1 },
      filtres: { sepia: 0, gris: 0, luminosite: 0, contraste: 0, saturation: 0, flou: 0 }, masque: null, contour: null, ombre: null,
      x: p * W() + W() * 0.15, y: H() * 0.2, l: W() * 0.7, h: H() * 0.5, rotation: 0, opacite: 1, visible: true, verrou: false, groupe: null, page: null, zone: null, ...o };
  }
  function ajouter(quoi) {
    const p = pageCourante, x0 = p * W();
    noter();
    let l;
    if (quoi === 'texte') l = [texteBase({})];
    else if (quoi === 'titre') l = [texteBase({ texte: 'TITRE', police: 'abrilfatface', poids: 400, taille: 180, interligne: 1, y: H() * 0.7, nom: 'Titre' })];
    else if (quoi === 'sous-titre') l = [texteBase({ texte: 'Sous-titre', police: 'ebgaramonditalique', poids: 400, taille: 46, couleur: pal(1, '#e0702f'), y: H() * 0.86, nom: 'Sous-titre' })];
    else if (quoi === 'etiquette') l = [texteBase({ texte: 'ÉTIQUETTE', police: 'archivonarrow', poids: 700, taille: 28, espacement: 8, majuscules: true, couleur: pal(1, '#e0702f'), y: H() * 0.06, nom: 'Étiquette' })];
    else if (quoi === 'paragraphe') l = [texteBase({ texte: '*1870* : écris ici ton texte. Les mots entre *étoiles* passent dans la couleur mise en avant.', police: 'ebgaramond', poids: 400, taille: 40, interligne: 1.55, couleur: pal(0, '#d6c19c'), accent: { couleur: pal(1, '#e0702f'), police: null, poids: 600 }, y: H() * 0.12, nom: 'Paragraphe' })];
    else if (quoi === 'repere') {
      const g = M.id(), x = x0 + W() * 0.45, y = H() * 0.55;
      l = [forme({ forme: 'ellipse', remplissage: '#d2442a', contour: { couleur: '#f6e6c6', epaisseur: 2 }, x, y, l: 23, h: 23, groupe: g, nom: 'Point' }),
        texteBase({ texte: 'Lieu', police: 'ebgaramonditalique', poids: 400, taille: 29, interligne: 1.2, couleur: '#f1dfba', x: x + 20, y: y - 27, l: 360, groupe: g, nom: 'Lieu' }),
        texteBase({ texte: 'DATE', police: 'archivonarrow', poids: 700, taille: 19, interligne: 1.2, espacement: 5, majuscules: true, couleur: '#e0702f', x: x + 20, y: y + 8, l: 360, groupe: g, nom: 'Date' })];
    } else if (quoi === 'citation') {
      const g = M.id(), x = x0 + W() * 0.08, y = H() * 0.24;
      l = [forme({ remplissage: '#0d0a09', opacite: 0.65, contour: { couleur: '#f1dfba', epaisseur: 2 }, x, y, l: W() * 0.84, h: 240, groupe: g, nom: 'Cadre citation' }),
        forme({ remplissage: '#c24a2e', x: x + 36, y: y + 40, l: 6, h: 160, groupe: g, nom: 'Barre' }),
        texteBase({ texte: '« Votre citation ici. »', police: 'ebgaramonditalique', poids: 400, taille: 42, interligne: 1.45, couleur: '#f1dfba', x: x + 66, y: y + 50, l: W() * 0.84 - 110, groupe: g, nom: 'Citation' })];
    } else if (quoi === 'bandeau') l = [forme({ remplissage: '#0d0a09', opacite: 0.7, x: x0, y: H() * 0.78, l: W(), h: 200, nom: 'Bandeau' })];
    else if (quoi === 'photo') l = [image({ x: x0, y: 0, l: W(), h: H(), nom: 'Photo', zone: { libelle: 'Photo', aide: '' } })];
    else if (quoi === 'rect') l = [forme({ nom: 'Rectangle' })];
    else if (quoi === 'ellipse') l = [forme({ forme: 'ellipse', l: 300, h: 300, x: x0 + W() / 2 - 150, nom: 'Ellipse' })];
    else if (quoi === 'cercle') l = [forme({ forme: 'ellipse', l: 24, h: 24, x: x0 + W() / 2, remplissage: '#d2442a', contour: { couleur: '#f6e6c6', epaisseur: 2 }, nom: 'Point' })];
    else if (quoi === 'ligne') l = [forme({ forme: 'ligne', remplissage: null, contour: { couleur: pal(2, '#f1dfba'), epaisseur: 4 }, h: 10, nom: 'Ligne' })];
    if (!l) return;
    sel = [];
    inserer(l);
  }
  document.addEventListener('click', (e) => { const b = e.target.closest('[data-ajout]'); if (b) ajouter(b.dataset.ajout); });

  function remplacerImage(c, m) {
    noter();
    c.media = m.url;
    const e = M.image(m.url);
    e.pret.then(() => {
      if (!e.ok) return;
      c.recadrage = M.recadrageCouvrant(e.img.naturalWidth, e.img.naturalHeight, c.l, c.h);
      apresChangement(true);
    });
  }
  function ajouterImage(m, centre) {
    const e = M.image(m.url);
    e.pret.then(() => {
      if (!e.ok) { toast('Image illisible'); return; }
      noter();
      const nw = e.img.naturalWidth, nh = e.img.naturalHeight;
      const k = Math.min(W() * 0.7 / nw, H() * 0.7 / nh);
      const l = nw * k, h = nh * k;
      const p = centre ? Math.floor(centre.x / W()) : pageCourante;
      const cx = centre ? centre.x : p * W() + W() / 2, cy = centre ? centre.y : H() / 2;
      sel = [];
      inserer([image({ media: m.url, x: cx - l / 2, y: cy - h / 2, l, h, nom: (m.nom || '').replace(/\.\w+$/, '').slice(0, 40) })]);
    });
  }

  // ---------------------------------------------------------------- recadrage (déplacer l'image dans son cadre)
  function debutRecadrage(id) {
    const c = calque(id); const e = c && M.image(c.media);
    if (!e || !e.ok) return;
    finRecadrage(false);
    noter('recadrer');
    const n = scene.noeud(id);
    n.draggable(false);
    tr.nodes([]);
    const g = new Konva.Group({ x: n.x(), y: n.y(), rotation: n.rotation(), offsetX: c.l / 2, offsetY: c.h / 2 });
    const r = c.recadrage;
    const dw = c.l / (r.x1 - r.x0), dh = c.h / (r.y1 - r.y0);
    const im = new Konva.Image({ image: e.img, x: -r.x0 * dw, y: -r.y0 * dh, width: dw, height: dh, opacity: 0.4, draggable: true, stroke: '#4aa3ff', strokeWidth: 1.5 / zoom });
    const cadre = new Konva.Rect({ x: 0, y: 0, width: c.l, height: c.h, stroke: '#ffffff', strokeWidth: 2 / zoom, dash: [8 / zoom, 6 / zoom], listening: false });
    g.add(im, cadre);
    scene.outils.add(g);
    im.on('dragmove', () => {
      // l'image doit toujours couvrir le cadre
      im.x(Math.min(0, Math.max(c.l - im.width(), im.x()))); im.y(Math.min(0, Math.max(c.h - im.height(), im.y())));
      c.recadrage = { x0: -im.x() / im.width(), y0: -im.y() / im.height(), x1: (-im.x() + c.l) / im.width(), y1: (-im.y() + c.h) / im.height() };
      scene.placer(c); scene.dessiner();
    });
    im.on('wheel', (ev) => {
      ev.evt.preventDefault();
      const z0 = M.zoomDe(c.recadrage, e.img.naturalWidth, e.img.naturalHeight, c.l, c.h);
      const z1 = Math.max(1, Math.min(5, z0 * (ev.evt.deltaY < 0 ? 1.06 : 1 / 1.06)));
      const rr = c.recadrage;
      c.recadrage = M.recadrageCouvrant(e.img.naturalWidth, e.img.naturalHeight, c.l, c.h, (rr.x0 + rr.x1) / 2, (rr.y0 + rr.y1) / 2, z1);
      majFantome(); scene.placer(c); scene.dessiner();
      const zi = document.querySelector('#props [data-k="zoomImage"]'); if (zi) zi.value = z1;
    });
    recadrage = { id, groupe: g, im };
    scene.outils.batchDraw();
    proprietes();
    $('info-outils').textContent = 'Recadrage : fais glisser l\'image, molette pour zoomer, Échap ou clic à côté pour terminer';
  }
  function majFantome() {
    if (!recadrage) return;
    const c = calque(recadrage.id); const r = c.recadrage;
    const dw = c.l / (r.x1 - r.x0), dh = c.h / (r.y1 - r.y0);
    recadrage.im.setAttrs({ x: -r.x0 * dw, y: -r.y0 * dh, width: dw, height: dh });
    scene.outils.batchDraw();
  }
  function finRecadrage(maj) {
    if (!recadrage) return;
    recadrage.groupe.destroy();
    const id = recadrage.id; recadrage = null;
    $('info-outils').textContent = 'Panorama : un élément peut traverser plusieurs slides';
    const n = scene.noeud(id); const c = calque(id);
    if (n && c) n.draggable(!c.verrou);
    if (maj) { majTransformer(); proprietes(); sauverBientot(); }
    scene.outils.batchDraw();
  }

  // ---------------------------------------------------------------- slides
  function barrePages() {
    $('pages').innerHTML = Array.from({ length: doc.pages }, (_, p) => `<span class="page${p === pageCourante ? ' actif' : ''}" data-page="${p}">
      <span data-aller="${p}" style="cursor:pointer">Slide ${p + 1}</span>
      <button data-pg="gauche" data-p="${p}" title="Déplacer à gauche" ${p === 0 ? 'disabled' : ''}>‹</button>
      <button data-pg="droite" data-p="${p}" title="Déplacer à droite" ${p === doc.pages - 1 ? 'disabled' : ''}>›</button>
      <button data-pg="dupliquer" data-p="${p}" title="Dupliquer la slide">⧉</button>
      <button data-pg="supprimer" data-p="${p}" title="Supprimer la slide" ${doc.pages === 1 ? 'disabled' : ''}>✕</button></span>`).join('') +
      `<button data-pg="ajouter">+ Ajouter une slide</button><span class="aide" style="margin-left:auto">${doc.largeur} × ${doc.hauteur} px par slide</span>`;
  }
  $('pages').addEventListener('click', (e) => {
    const a = e.target.closest('[data-aller]');
    if (a) { allerPage(Number(a.dataset.aller)); return; }
    const b = e.target.closest('[data-pg]'); if (!b) return;
    const p = Number(b.dataset.p), action = b.dataset.pg;
    noter();
    const dansPage = (c, i) => pageDe(c) === i;
    const decaler = (depuis, n) => doc.calques.forEach((c) => { if (pageDe(c) >= depuis) { c.x += n * W(); if (c.page != null) c.page += n; } });
    if (action === 'ajouter') { doc.pages = Math.min(20, doc.pages + 1); pageCourante = doc.pages - 1; }
    else if (action === 'dupliquer') {
      if (doc.pages >= 20) return;
      const copies = cloner(doc.calques.filter((c) => dansPage(c, p)), W(), 0);
      copies.forEach((c) => { if (c.page != null) c.page += 1; });
      decaler(p + 1, 1);
      doc.pages += 1;
      doc.calques.push(...copies);
      pageCourante = p + 1;
    } else if (action === 'supprimer') {
      if (doc.pages === 1 || !confirm(`Supprimer la slide ${p + 1} et ses éléments ?`)) { passe.pop(); return; }
      doc.calques = doc.calques.filter((c) => !dansPage(c, p));
      decaler(p + 1, -1);
      doc.pages -= 1; pageCourante = Math.min(pageCourante, doc.pages - 1);
    } else if (action === 'gauche' || action === 'droite') {
      const q = action === 'gauche' ? p - 1 : p + 1;
      const a1 = doc.calques.filter((c) => dansPage(c, p)), a2 = doc.calques.filter((c) => dansPage(c, q));
      a1.forEach((c) => { c.x += (q - p) * W(); if (c.page != null) c.page = q; });
      a2.forEach((c) => { c.x += (p - q) * W(); if (c.page != null) c.page = p; });
      pageCourante = q;
    }
    sel = sel.filter((id) => calque(id));
    toutRedessiner();
    sauverBientot();
    allerPage(pageCourante);
  });
  function allerPage(p) {
    pageCourante = p;
    const z = $('zone-scene');
    z.scrollTo({ left: PAD + p * W() * zoom + W() * zoom / 2 - z.clientWidth / 2, behavior: 'smooth' });
    barrePages();
  }
  $('zone-scene').addEventListener('scroll', () => {
    const z = $('zone-scene');
    const centre = (z.scrollLeft + z.clientWidth / 2 - PAD) / zoom;
    const p = Math.max(0, Math.min(doc.pages - 1, Math.floor(centre / W())));
    if (p !== pageCourante) { pageCourante = p; barrePages(); }
  });

  // ---------------------------------------------------------------- médias
  async function chargerMedias() {
    try { medias = await M.api('/api/medias'); } catch (_) { return; }
    const vignette = (m, sup) => `<button class="media" data-url="${E(m.url)}" data-nom="${E(m.nom || '')}" draggable="true" title="${E(m.nom || '')}"><img src="${E(m.url)}" loading="lazy" alt="">${sup ? `<span class="sup" data-sup="${E(m.fichier)}">✕</span>` : ''}</button>`;
    $('medias-perso').innerHTML = medias.medias.map((m) => vignette(m, true)).join('') || '<span class="aide">Aucune image importée.</span>';
    $('medias-clips').innerHTML = medias.clips.map((m) => vignette(m, false)).join('') || '<span class="aide">Aucune couverture.</span>';
    $('dlg-medias-perso').innerHTML = medias.medias.map((m) => vignette(m, false)).join('') || '<span class="aide">Aucune image importée.</span>';
    $('dlg-medias-clips').innerHTML = medias.clips.map((m) => vignette(m, false)).join('') || '<span class="aide">Aucune couverture.</span>';
  }
  async function televerser(fichiers) {
    const res = [];
    for (const f of fichiers) {
      if (!f.type.startsWith('image/') && !/\.(jpe?g|png|webp|gif|bmp|tiff?)$/i.test(f.name)) continue;
      etat(`Envoi de ${f.name}…`);
      try { res.push(await M.api('/api/medias?nom=' + encodeURIComponent(f.name), { method: 'POST', body: f })); }
      catch (e) { toast(`${f.name} : ${e.message}`); }
    }
    etat('');
    await chargerMedias();
    return res;
  }
  $('b-importer-media').addEventListener('click', () => { choixMedia = null; $('fichier-media').click(); });
  $('b-importer-media2').addEventListener('click', () => $('fichier-media').click());
  $('fichier-media').addEventListener('change', async (e) => {
    const l = await televerser([...e.target.files]); e.target.value = '';
    if (choixMedia && l[0]) { const f = choixMedia; choixMedia = null; $('dlg-medias').close(); f(l[0]); }
  });
  document.querySelectorAll('#medias-perso, #medias-clips').forEach((z) => z.addEventListener('click', async (e) => {
    const s = e.target.closest('[data-sup]');
    if (s) {
      e.stopPropagation();
      if (!confirm('Supprimer cette image de la bibliothèque ?')) return;
      try { await M.api('/api/medias/' + s.dataset.sup, { method: 'DELETE' }); chargerMedias(); } catch (err) { toast(err.message); }
      return;
    }
    const b = e.target.closest('.media'); if (!b) return;
    const c = selection()[0];
    if (c && c.type === 'image' && !c.media) remplacerImage(c, { url: b.dataset.url });
    else ajouterImage({ url: b.dataset.url, nom: b.dataset.nom });
  }));
  let choixMedia = null;
  function ouvrirMedias(f) { choixMedia = f; chargerMedias(); $('dlg-medias').showModal(); }
  $('dlg-medias').addEventListener('click', (e) => {
    if (e.target.closest('[data-fermer]') || e.target === $('dlg-medias')) { $('dlg-medias').close(); return; }
    const b = e.target.closest('.media'); if (!b || !choixMedia) return;
    const f = choixMedia; choixMedia = null; $('dlg-medias').close(); f({ url: b.dataset.url, nom: b.dataset.nom });
  });
  $('b-image').addEventListener('click', () => ouvrirMedias((m) => ajouterImage(m)));
  // glisser une image (bibliothèque ou fichiers) sur le canevas
  document.addEventListener('dragstart', (e) => { const b = e.target.closest?.('.media'); if (b) e.dataTransfer.setData('text/x-media', JSON.stringify({ url: b.dataset.url, nom: b.dataset.nom })); });
  const zs = $('zone-scene');
  zs.addEventListener('dragover', (e) => { if ([...e.dataTransfer.types].some((t) => t === 'Files' || t === 'text/x-media')) { e.preventDefault(); zs.classList.add('depot'); } });
  zs.addEventListener('dragleave', () => zs.classList.remove('depot'));
  zs.addEventListener('drop', async (e) => {
    e.preventDefault(); zs.classList.remove('depot');
    scene.stage.setPointersPositions(e);
    const p = scene.contenu.getRelativePointerPosition();
    let m = null;
    const brut = e.dataTransfer.getData('text/x-media');
    if (brut) m = JSON.parse(brut);
    else if (e.dataTransfer.files.length) { const l = await televerser([...e.dataTransfer.files]); m = l[0]; for (const x of l.slice(1)) ajouterImage(x); }
    if (!m) return;
    const cible = [...doc.calques].reverse().find((c) => c.type === 'image' && c.visible !== false && !c.verrou && p.x >= c.x && p.x <= c.x + c.l && p.y >= c.y && p.y <= c.y + c.h);
    if (cible) { sel = [cible.id]; remplacerImage(cible, m); } else ajouterImage(m, p);
  });

  // ---------------------------------------------------------------- clavier, presse-papiers
  document.addEventListener('keydown', (e) => {
    const t = e.target;
    const saisie = t.closest && t.closest('input:not([type=checkbox]):not([type=radio]):not([type=range]):not([type=color]), textarea, select, [contenteditable]');
    const ctrl = e.ctrlKey || e.metaKey;
    if (ctrl && e.key.toLowerCase() === 'z' && !saisie) { e.preventDefault(); e.shiftKey ? refaire() : annuler(); return; }
    if (ctrl && e.key.toLowerCase() === 'y' && !saisie) { e.preventDefault(); refaire(); return; }
    if (ctrl && e.key.toLowerCase() === 's') { e.preventDefault(); sauver(); return; }
    if (saisie) return;
    if (e.key === 'Escape') { if (recadrage) finRecadrage(true); else choisir([]); return; }
    if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); supprimer(); return; }
    if (ctrl && e.key.toLowerCase() === 'd') { e.preventDefault(); dupliquer(); return; }
    if (ctrl && e.key.toLowerCase() === 'g') { e.preventDefault(); e.shiftKey ? degrouper() : grouper(); return; }
    if (ctrl && e.key.toLowerCase() === 'a') { e.preventDefault(); choisir(doc.calques.filter((c) => !c.verrou && c.visible !== false).map((c) => c.id)); return; }
    if (ctrl && e.key.toLowerCase() === 'c') { const cs = selection(); if (cs.length) { try { localStorage.setItem('atelier-posts-presse', JSON.stringify(cs)); } catch (_) {} toast(`${cs.length} élément(s) copié(s)`, 1400); } return; }
    if (ctrl && e.key.toLowerCase() === 'v') {
      let l = null; try { l = JSON.parse(localStorage.getItem('atelier-posts-presse') || 'null'); } catch (_) {}
      if (Array.isArray(l) && l.length) { noter(); sel = []; inserer(cloner(l)); }
      return;
    }
    const fl = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
    if (fl && sel.length) {
      e.preventDefault(); noter('fleches');
      const pas = e.shiftKey ? 10 : 1;
      selection().forEach((c) => { if (!c.verrou) { c.x += fl[0] * pas; c.y += fl[1] * pas; } });
      apresChangement(false);
    }
  });
  window.addEventListener('paste', async (e) => {
    if (e.target.closest && e.target.closest('input, textarea')) return;
    const fichiers = [...(e.clipboardData?.files || [])].filter((f) => f.type.startsWith('image/'));
    if (!fichiers.length) return;
    e.preventDefault();
    const l = await televerser(fichiers);
    const c = selection()[0];
    if (l[0] && c && c.type === 'image') remplacerImage(c, l[0]); else l.forEach((m) => ajouterImage(m));
  });

  // ---------------------------------------------------------------- en-tête
  function entete() {
    $('nom').value = doc.nom;
    $('type-doc').textContent = doc.type === 'modele' ? 'Modèle' : 'Post';
    document.title = `${doc.nom} · Posts`;
    const zones = doc.calques.some((c) => c.zone);
    $('lien-remplir').hidden = !zones;
    $('lien-remplir').href = `/posts/${DID}/remplir`;
    $('lien-remplir').hidden = !zones || doc.type === 'modele';
    $('bandeau-modele').hidden = doc.type !== 'modele';
    if (scene) majZoom();
  }
  $('nom').addEventListener('input', () => { noter('nom'); doc.nom = $('nom').value.slice(0, 120); document.title = `${doc.nom} · Posts`; sauverBientot(); });
  $('b-annuler').addEventListener('click', annuler);
  $('b-refaire').addEventListener('click', refaire);
  $('zoom').addEventListener('change', () => { zoomAuto = $('zoom').value === 'ajuster'; if (!zoomAuto) zoom = Number($('zoom').value); majZoom(); allerPage(pageCourante); });
  window.addEventListener('resize', () => { if (zoomAuto) majZoom(); });
  document.querySelectorAll('#onglets-g button').forEach((b) => b.addEventListener('click', () => {
    document.querySelectorAll('#onglets-g button').forEach((x) => x.classList.toggle('actif', x === b));
    for (const v of ['calques', 'elements', 'medias']) $('vue-' + v).hidden = b.dataset.vue !== v;
    if (b.dataset.vue === 'medias') chargerMedias();
  }));
  $('b-exporter').addEventListener('click', async () => { await sauver(); window.ExportPost.ouvrir(doc); });
  $('b-publier').addEventListener('click', async () => { await sauver(); window.PublierPost.ouvrir(doc, { sauver }); });

  // ---------------------------------------------------------------- démarrage
  (async () => {
    try {
      await M.chargerCatalogue();
      doc = await M.api(`/api/posts/${DID}`);
    } catch (e) { document.body.innerHTML = `<p class="message erreur" style="padding:20px">${E(e.message)}</p>`; return; }
    creerScene();
    etat('Chargement des polices…');
    await M.pret(doc).catch(() => null);
    etat('');
    toutRedessiner();
    allerPage(0);
    chargerMedias();
    window.__editeur = { doc: () => doc, scene: () => scene, choisir, sauver, selection };
  })();
})();
