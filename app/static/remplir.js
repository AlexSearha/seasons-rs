/* Mode « remplir » : un formulaire tiré des zones du modèle, avec l'aperçu au-dessus (pensé pour le téléphone). */
(() => {
  'use strict';
  const M = window.MoteurPost, E = M.echap, $ = (id) => document.getElementById(id);
  const DID = location.pathname.split('/')[2];
  let doc, scene, zoom = 0.3, actif = null, pageVue = 0;

  const calque = (id) => doc.calques.find((c) => c.id === id);
  const pageDe = (c) => Math.max(0, Math.min(doc.pages - 1, Math.floor((c.x + c.l / 2) / doc.largeur)));
  const toast = (t) => { const d = document.createElement('div'); d.className = 'toast'; d.textContent = t; document.body.appendChild(d); setTimeout(() => d.remove(), 3500); };

  // ---------------------------------------------------------------- sauvegarde
  let minuteur = null, enCours = null, conflit = false;
  const etat = (t) => { $('etat').textContent = t; };
  function sauverBientot() { if (conflit) return; etat('Modifié'); clearTimeout(minuteur); minuteur = setTimeout(sauver, 700); }
  async function sauver() {
    clearTimeout(minuteur);
    if (conflit) return;
    if (enCours) await enCours;
    etat('Enregistrement…');
    enCours = M.json(`/api/posts/${DID}`, 'PUT', doc).then(async (r) => {
      doc.revision = r.revision; etat('Enregistré');
      try { const b = await M.rendreSlide(doc, 0, { largeur: 360, qualite: 0.8 }); fetch(`/api/posts/${DID}/miniature`, { method: 'PUT', headers: { 'Content-Type': 'image/jpeg' }, body: b }); } catch (_) {}
    }).catch((e) => {
      if (e.status === 409) { conflit = true; if (confirm(e.message + '\n\nRecharger maintenant ?')) location.reload(); }
      etat('Non enregistré');
    }).finally(() => { enCours = null; });
    return enCours;
  }

  // ---------------------------------------------------------------- aperçu
  function majAperçu() {
    const largeurPage = Math.min(window.innerWidth - 24, 460);
    zoom = largeurPage / doc.largeur;
    scene.stage.size({ width: doc.largeur * doc.pages * zoom, height: doc.hauteur * zoom });
    scene.stage.scale({ x: zoom, y: zoom });
    $('scene-remplir').style.width = scene.stage.width() + 'px';
    const ap = $('apercu');
    ap.querySelectorAll('.cran').forEach((x) => x.remove());
    for (let p = 0; p < doc.pages; p++) {
      const c = document.createElement('div');
      c.className = 'cran';
      Object.assign(c.style, { position: 'absolute', left: `${p * doc.largeur * zoom}px`, top: 0, width: '1px', height: '1px', scrollSnapAlign: 'center' });
      $('scene-remplir').appendChild(c);
    }
    $('scene-remplir').style.position = 'relative';
    ap.style.paddingInline = `${Math.max(12, (ap.clientWidth - largeurPage) / 2)}px`;
    scene.synchroniser(doc);
  }
  function pages() {
    $('pages-remplir').innerHTML = doc.pages > 1 ? Array.from({ length: doc.pages }, (_, p) => `<span class="page${p === pageVue ? ' actif' : ''}" data-aller="${p}" style="padding:4px 12px;cursor:pointer">Slide ${p + 1}</span>`).join('') : '';
  }
  function allerPage(p, doux = true) {
    pageVue = p;
    const ap = $('apercu');
    ap.scrollTo({ left: p * doc.largeur * zoom, behavior: doux ? 'smooth' : 'auto' });
    pages();
  }
  $('pages-remplir').addEventListener('click', (e) => { const s = e.target.closest('[data-aller]'); if (s) allerPage(Number(s.dataset.aller)); });
  $('apercu').addEventListener('scroll', () => {
    const p = Math.round($('apercu').scrollLeft / (doc.largeur * zoom));
    if (p !== pageVue && p >= 0 && p < doc.pages) { pageVue = p; pages(); }
  });

  // déplacer une photo dans son cadre en la faisant glisser sur l'aperçu
  function brancherGlisser(n) {
    let depart = null;
    n.on('pointerdown', (e) => {
      const c = calque(n.id()); if (!c || !c.zone || c.type !== 'image') return;
      activer(c.id, false);
      if (!c.media) { choisirPhoto(c); return; }
      depart = { x: e.evt.clientX, y: e.evt.clientY, r: { ...c.recadrage } };
      e.evt.preventDefault();
    });
    window.addEventListener('pointermove', (e) => {
      if (!depart) return;
      const c = calque(n.id()); const r = depart.r;
      const dw = c.l / (r.x1 - r.x0), dh = c.h / (r.y1 - r.y0);
      const fw = r.x1 - r.x0, fh = r.y1 - r.y0;
      // rotation de l'élément : on ramène le geste dans son repère
      const a = -(c.rotation || 0) * Math.PI / 180;
      const gx = (e.clientX - depart.x) / zoom, gy = (e.clientY - depart.y) / zoom;
      const dx = gx * Math.cos(a) - gy * Math.sin(a), dy = gx * Math.sin(a) + gy * Math.cos(a);
      let x0 = r.x0 - dx / dw, y0 = r.y0 - dy / dh;
      x0 = Math.min(Math.max(x0, Math.min(0, 1 - fw)), Math.max(0, 1 - fw));
      y0 = Math.min(Math.max(y0, Math.min(0, 1 - fh)), Math.max(0, 1 - fh));
      c.recadrage = { x0, y0, x1: x0 + fw, y1: y0 + fh };
      scene.placer(c); scene.dessiner();
    });
    window.addEventListener('pointerup', () => { if (depart) { depart = null; sauverBientot(); } });
  }

  // ---------------------------------------------------------------- formulaire
  const zones = () => doc.calques.filter((c) => c.zone && (c.type === 'texte' || c.type === 'image'))
    .sort((a, b) => pageDe(a) - pageDe(b) || a.y - b.y || a.x - b.x);
  function zoomDe(c) {
    const e = c.media && M.image(c.media);
    return e && e.ok ? M.zoomDe(c.recadrage, e.img.naturalWidth, e.img.naturalHeight, c.l, c.h) : 1;
  }
  function formulaire() {
    const z = zones();
    if (!z.length) {
      $('form').innerHTML = `<div class="vide">Ce post n'a pas de zone à remplir. Ouvre-le dans l'éditeur et coche « Zone à remplir » sur les textes et les photos à changer à chaque post.</div>`;
      $('aide-apercu').hidden = true;
      return;
    }
    $('aide-apercu').hidden = !z.some((c) => c.type === 'image');
    $('form').innerHTML = z.map((c) => {
      const aide = c.zone.aide ? `<small class="aide">${E(c.zone.aide)}</small>` : '';
      const p = doc.pages > 1 ? ` <small class="aide">· slide ${pageDe(c) + 1}</small>` : '';
      if (c.type === 'image') {
        return `<div class="zone-photo${actif === c.id ? ' actif' : ''}" data-zone="${c.id}">
          <div class="haut">${c.media ? `<img src="${E(c.media)}" alt="">` : '<span class="vide-photo"></span>'}
            <span class="qui"><strong>${E(c.zone.libelle)}${p}</strong><small>${c.media ? 'Glisse la photo sur l\'aperçu pour la placer' : 'Aucune photo choisie'}</small>${aide}</span>
            <button type="button" data-photo="${c.id}">${c.media ? 'Changer' : 'Choisir'}</button></div>
          ${c.media ? `<div class="rang" style="display:flex;gap:8px;align-items:center;font-size:12.5px;color:var(--doux)"><span>Zoom</span>
            <input type="range" min="1" max="4" step="0.01" value="${zoomDe(c)}" data-zoom="${c.id}" style="flex:1;accent-color:var(--accent)"></div>` : ''}
        </div>`;
      }
      const long = (c.texte || '').includes('\n') || (c.texte || '').length > 60;
      const champ = long ? `<textarea data-texte="${c.id}" rows="${Math.min(10, Math.max(3, Math.ceil((c.texte || '').length / 45)))}">${E(c.texte)}</textarea>`
        : `<input type="text" data-texte="${c.id}" value="${E(c.texte)}">`;
      return `<label class="ch${actif === c.id ? ' actif' : ''}" data-zone="${c.id}"><span>${E(c.zone.libelle)}${p}</span>${champ}${aide}${(c.texte || '').includes('*') ? '<small class="aide">Les mots entre *étoiles* sont mis en avant.</small>' : ''}</label>`;
    }).join('');
  }
  function activer(id, defiler = true) {
    actif = id;
    document.querySelectorAll('[data-zone]').forEach((x) => x.classList.toggle('actif', x.dataset.zone === id));
    const c = calque(id); if (!c) return;
    const p = pageDe(c);
    if (defiler && p !== pageVue) allerPage(p);
  }
  $('form').addEventListener('focusin', (e) => { const z = e.target.closest('[data-zone]'); if (z) activer(z.dataset.zone); });
  $('form').addEventListener('input', (e) => {
    const t = e.target;
    if (t.dataset.texte) {
      const c = calque(t.dataset.texte); c.texte = t.value;
      scene.synchroniser(doc); sauverBientot();
    } else if (t.dataset.zoom) {
      const c = calque(t.dataset.zoom); const e2 = M.image(c.media); if (!e2 || !e2.ok) return;
      const r = c.recadrage;
      c.recadrage = M.recadrageCouvrant(e2.img.naturalWidth, e2.img.naturalHeight, c.l, c.h, (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2, Number(t.value));
      activer(c.id);
      scene.placer(c); scene.dessiner(); sauverBientot();
    }
  });
  let cible = null;
  function choisirPhoto(c) { cible = c.id; activer(c.id); $('fichier-photo').click(); }
  $('form').addEventListener('click', (e) => {
    const b = e.target.closest('[data-photo]'); if (b) { choisirPhoto(calque(b.dataset.photo)); return; }
    const z = e.target.closest('.zone-photo'); if (z) activer(z.dataset.zone);
  });
  $('fichier-photo').addEventListener('change', async (e) => {
    const f = e.target.files[0]; e.target.value = '';
    if (!f || !cible) return;
    const c = calque(cible);
    etat('Envoi de la photo…');
    try {
      const m = await M.api('/api/medias?nom=' + encodeURIComponent(f.name), { method: 'POST', body: f });
      const im = M.image(m.url); await im.pret;
      c.media = m.url;
      c.recadrage = M.recadrageCouvrant(im.img.naturalWidth, im.img.naturalHeight, c.l, c.h);
      scene.synchroniser(doc); formulaire(); activer(c.id); sauverBientot();
    } catch (err) { toast(err.message); etat(''); }
  });

  $('nom').addEventListener('input', () => { doc.nom = $('nom').value; sauverBientot(); });
  $('b-exporter').addEventListener('click', async () => { await sauver(); window.ExportPost.ouvrir(doc); });
  $('b-publier').addEventListener('click', async () => { await sauver(); window.PublierPost.ouvrir(doc, { sauver }); });
  window.addEventListener('resize', () => { if (scene) { majAperçu(); allerPage(pageVue, false); } });

  (async () => {
    try { await M.chargerCatalogue(); doc = await M.api(`/api/posts/${DID}`); }
    catch (e) { document.body.innerHTML = `<p class="message erreur" style="padding:20px">${E(e.message)}</p>`; return; }
    $('nom').value = doc.nom; document.title = `${doc.nom} · Remplir`;
    $('lien-editer').href = `/posts/${DID}`;
    scene = new M.Scene($('scene-remplir'), {
      editable: false, vide: true,
      ecoute: (c) => !!(c.zone && c.type === 'image'),
      surCreation: brancherGlisser,
    });
    etat('Chargement…');
    await M.pret(doc).catch(() => null);
    etat('');
    majAperçu(); pages(); formulaire();
    window.__remplir = { doc: () => doc, scene: () => scene };
  })();
})();
