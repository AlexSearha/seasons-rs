/* Export (images, ZIP) et envoi d'un post à Postiz, partagés par l'éditeur et le mode « remplir ». */
(() => {
  'use strict';
  const M = window.MoteurPost;
  const E = M.echap;

  function fenetre(titre, corps, pied) {
    const d = document.createElement('dialog');
    d.className = 'fenetre';
    d.innerHTML = `<div class="tete"><h2>${E(titre)}</h2><button class="discret" data-fermer>Fermer</button></div><div class="corps">${corps}</div><div class="pied">${pied}</div>`;
    document.body.appendChild(d);
    d.addEventListener('click', (e) => { if (e.target.closest('[data-fermer]') || e.target === d) d.close(); });
    d.addEventListener('close', () => d.remove());
    d.showModal();
    return d;
  }
  const q = (d, s) => d.querySelector(s);
  const qa = (d, s) => [...d.querySelectorAll(s)];

  async function vigns(doc, zone, avecCase, avecAlt, alts) {
    zone.innerHTML = Array.from({ length: doc.pages }, (_, i) => `<div class="vign" data-p="${i + 1}">
      <canvas width="132" height="${Math.round(132 * doc.hauteur / doc.largeur)}"></canvas>
      ${avecCase ? `<label class="case"><input type="checkbox" data-page="${i + 1}" checked> Slide ${i + 1}</label>` : `<span>Slide ${i + 1}</span>`}
      ${avecAlt ? `<textarea data-alt="${i + 1}" placeholder="Texte alternatif (lu aux personnes malvoyantes)" maxlength="1000">${E(alts[i] || '')}</textarea>` : ''}</div>`).join('');
    for (let i = 0; i < doc.pages; i++) {
      const cv = await M.rendreSlide(doc, i, { largeur: 264, type: 'canvas' });
      const cible = zone.querySelector(`[data-p="${i + 1}"] canvas`);
      if (!cible) return;
      cible.width = cv.width; cible.height = cv.height;
      cible.getContext('2d').drawImage(cv, 0, 0);
    }
  }
  const telecharger = (blob, nom) => {
    const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = nom;
    document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 4000);
  };
  const toast = (t) => { const d = document.createElement('div'); d.className = 'toast'; d.textContent = t; document.body.appendChild(d); setTimeout(() => d.remove(), 3500); };

  // texte visible sur chaque slide, pour les textes alternatifs
  function textesPages(doc) {
    const pages = Array.from({ length: doc.pages }, () => []);
    for (const c of doc.calques) {
      if (c.type !== 'texte' || c.visible === false || !(c.texte || '').trim()) continue;
      const p = c.page != null ? c.page : Math.max(0, Math.min(doc.pages - 1, Math.floor((c.x + c.l / 2) / doc.largeur)));
      pages[p].push([c.y, c.x, c.texte.replace(/\*/g, '').replace(/\s+/g, ' ').trim()]);
    }
    return pages.map((l) => l.sort((a, b) => a[0] - b[0] || a[1] - b[1]).map((x) => x[2]).join(' ').slice(0, 1000));
  }

  // ---------------------------------------------------------------- export
  window.ExportPost = {
    ouvrir(doc) {
      const d = fenetre('Exporter les images', `
        <div class="section-pub"><div class="titre">Slides</div><div class="vigns" id="ex-vigns"></div>
          <span class="aide">Touche une vignette pour télécharger cette image seule.</span></div>
        <div class="section-pub"><div class="titre">Format</div>
          <div class="seg-pub"><button data-fmt="jpg" class="actif">JPEG (le plus léger)</button><button data-fmt="png">PNG (sans perte)</button></div>
          <div class="seg-pub"><button data-taille="1" class="actif">${doc.largeur} × ${doc.hauteur} (Instagram)</button><button data-taille="2">${doc.largeur * 2} × ${doc.hauteur * 2} (haute définition)</button></div></div>`,
        `<span class="message" id="ex-msg"></span><button class="principal" id="ex-zip">Tout télécharger (.zip)</button>`);
      let fmt = 'jpg', k = 1;
      qa(d, '[data-fmt]').forEach((b) => b.addEventListener('click', () => { fmt = b.dataset.fmt; qa(d, '[data-fmt]').forEach((x) => x.classList.toggle('actif', x === b)); }));
      qa(d, '[data-taille]').forEach((b) => b.addEventListener('click', () => { k = Number(b.dataset.taille); qa(d, '[data-taille]').forEach((x) => x.classList.toggle('actif', x === b)); }));
      vigns(doc, q(d, '#ex-vigns'), true, false, []);
      const rendre = (i) => M.rendreSlide(doc, i, { largeur: doc.largeur * k, type: fmt === 'png' ? 'image/png' : 'image/jpeg', qualite: 0.94 });
      const nom = M.nomFichier(doc.nom);
      q(d, '#ex-vigns').addEventListener('click', async (e) => {
        const v = e.target.closest('.vign'); if (!v || e.target.closest('label')) return;
        const p = Number(v.dataset.p);
        telecharger(await rendre(p - 1), `${nom}-${p}.${fmt}`);
      });
      q(d, '#ex-zip').addEventListener('click', async () => {
        const pages = qa(d, '[data-page]').filter((x) => x.checked).map((x) => Number(x.dataset.page));
        if (!pages.length) { q(d, '#ex-msg').textContent = 'Coche au moins une slide.'; return; }
        q(d, '#ex-zip').disabled = true;
        const fichiers = [];
        for (const p of pages) { q(d, '#ex-msg').textContent = `Rendu de la slide ${p}…`; fichiers.push({ nom: `${nom}-${p}.${fmt}`, blob: await rendre(p - 1) }); }
        if (fichiers.length === 1) telecharger(fichiers[0].blob, fichiers[0].nom);
        else telecharger(await M.zip(fichiers), `${nom}.zip`);
        q(d, '#ex-msg').textContent = 'Téléchargé.';
        q(d, '#ex-zip').disabled = false;
      });
    },
  };

  // ---------------------------------------------------------------- envoi à Postiz
  const CONF = { PUBLIC_TO_EVERYONE: 'Tout le monde', MUTUAL_FOLLOW_FRIENDS: 'Amis', FOLLOWER_OF_CREATOR: 'Abonnés', SELF_ONLY: 'Moi seulement' };
  const REP = { everyone: 'Tout le monde', following: 'Comptes que je suis', mentionedUsers: 'Comptes mentionnés', subscribers: 'Abonnés payants', verified: 'Comptes vérifiés' };
  const defaut = { typeInstagram: 'post', collaborateurs: [], ia: false, partenariat: false, confidentialite: 'PUBLIC_TO_EVERYONE', commentaires: true,
    musique: false, envoiTiktok: 'UPLOAD', titre: '', carrousel: true, reponses: 'everyone', texteDifferent: false, texte: '' };

  function reglagesCompte(c, r) {
    const ig = c.reseau.startsWith('instagram');
    const morceaux = [];
    if (ig) {
      morceaux.push(`<label>Type<select data-r="typeInstagram"><option value="post"${r.typeInstagram === 'post' ? ' selected' : ''}>Post (carrousel)</option><option value="story"${r.typeInstagram === 'story' ? ' selected' : ''}>Story</option></select></label>`,
        `<label>Collaborateurs (3 maxi, séparés par des virgules)<input type="text" data-r="collaborateurs" value="${E(r.collaborateurs.join(', '))}" placeholder="@compte1, @compte2"></label>`,
        `<label class="case"><input type="checkbox" data-r="ia"${r.ia ? ' checked' : ''}> Contenu créé avec l'IA</label>`);
      if (c.reseau === 'instagram') morceaux.push(`<label class="case"><input type="checkbox" data-r="partenariat"${r.partenariat ? ' checked' : ''}> Partenariat rémunéré</label>`);
    } else if (c.reseau === 'tiktok') {
      morceaux.push(`<label>Titre du carrousel photo<input type="text" data-r="titre" maxlength="90" value="${E(r.titre)}"></label>`,
        `<label>Visible par<select data-r="confidentialite">${Object.entries(CONF).map(([v, l]) => `<option value="${v}"${r.confidentialite === v ? ' selected' : ''}>${l}</option>`).join('')}</select></label>`,
        `<label>Envoi<select data-r="envoiTiktok"><option value="UPLOAD"${r.envoiTiktok === 'UPLOAD' ? ' selected' : ''}>Dans les brouillons TikTok (tu finis dans l'appli)</option><option value="DIRECT_POST"${r.envoiTiktok === 'DIRECT_POST' ? ' selected' : ''}>Publication directe</option></select></label>`,
        `<label class="case"><input type="checkbox" data-r="commentaires"${r.commentaires ? ' checked' : ''}> Commentaires autorisés</label>`,
        `<label class="case"><input type="checkbox" data-r="musique"${r.musique ? ' checked' : ''}> Musique ajoutée par TikTok</label>`);
    } else if (c.reseau.startsWith('linkedin')) {
      morceaux.push(`<label class="case"><input type="checkbox" data-r="carrousel"${r.carrousel ? ' checked' : ''}> Images en carrousel (document à faire défiler)</label>`);
    } else if (c.reseau === 'x') {
      morceaux.push(`<label>Qui peut répondre<select data-r="reponses">${Object.entries(REP).map(([v, l]) => `<option value="${v}"${r.reponses === v ? ' selected' : ''}>${l}</option>`).join('')}</select></label>`);
    }
    morceaux.push(`<label class="case large"><input type="checkbox" data-r="texteDifferent"${r.texteDifferent ? ' checked' : ''}> Légende différente pour ce compte</label>`,
      `<label class="large" ${r.texteDifferent ? '' : 'hidden'} data-texte-compte><textarea data-r="texte" rows="3">${E(r.texte)}</textarea></label>`,
      `<span class="aide large" data-avert></span>`);
    return morceaux.join('');
  }

  window.PublierPost = {
    async ouvrir(doc, { sauver } = {}) {
      const pub = doc.publication || {};
      const anciennes = pub.options || {};
      const alts = textesPages(doc);
      const ia = doc.textesIA || {};
      const d = fenetre('Envoyer à Postiz', `
        <div id="pub-resultat"></div>
        <div class="section-pub"><div class="titre">Slides envoyées</div><div class="vigns" id="pub-vigns"></div>
          <span class="aide">Le texte sous chaque image est son texte alternatif (accessibilité), prérempli avec le texte de la slide.</span></div>
        <div class="section-pub"><div class="titre">Comptes</div><div class="comptes" id="pub-comptes"><span class="aide">Chargement des comptes Postiz…</span></div></div>
        <div class="section-pub"><div class="titre">Légende</div>
          <textarea id="pub-description" rows="6" placeholder="Accroche, 1 à 3 phrases, une question pour les commentaires, puis 3 à 5 hashtags">${E(anciennes.description || '')}</textarea>
          <div class="compteur" id="pub-compteur"></div>
          <div class="ligne-ia" style="display:flex;gap:6px;flex-wrap:wrap;align-items:center">
            <input type="text" id="pub-contexte" placeholder="Contexte pour l'IA (facultatif) : ex. teaser de l'épisode 2" value="${E(ia.contexte || '')}" style="flex:1;min-width:200px">
            <select id="pub-langue"><option value="fr">Français</option><option value="en">Anglais</option><option value="fr+en">Français + anglais</option></select>
            <button id="pub-gemini">Proposer avec Gemini</button><button id="pub-consigne" class="discret">Copier la consigne (Gemini, ChatGPT)</button></div>
          <div class="props-ia" id="pub-props"></div></div>
        <div class="section-pub"><div class="titre">Premier commentaire (facultatif)</div>
          <textarea id="pub-commentaire" rows="2" placeholder="Publié en commentaire juste après le post (ou en réponse dans le fil sur X, Threads, Bluesky)">${E(anciennes.commentaire || '')}</textarea></div>
        <div class="section-pub"><div class="titre">Quand</div>
          <div class="seg-pub"><button data-mode="draft">Brouillon dans Postiz</button><button data-mode="schedule">Programmer</button><button data-mode="now">Publier maintenant</button></div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center" id="pub-quand">
            <input type="datetime-local" id="pub-date"><button id="pub-creneau" class="discret">Prochain créneau libre</button>
            <span class="aide" id="pub-aide-date"></span></div>
          <label class="case"><input type="checkbox" id="pub-liens"> Raccourcir les liens (Postiz)</label></div>`,
        `<span class="message" id="pub-msg"></span><button class="principal" id="pub-envoyer">Envoyer à Postiz</button>`);

      // date par défaut : la dernière choisie si elle est à venir, sinon demain 18 h
      const enLocal = (dt) => new Date(dt.getTime() - dt.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
      const demain = new Date(); demain.setDate(demain.getDate() + 1); demain.setHours(18, 0, 0, 0);
      const prec = anciennes.date ? new Date(anciennes.date) : null;
      q(d, '#pub-date').value = enLocal(prec && prec > new Date() ? prec : demain);
      q(d, '#pub-langue').value = ia.langue || 'fr';
      let mode = anciennes.mode || 'draft';
      const majMode = () => {
        qa(d, '[data-mode]').forEach((b) => b.classList.toggle('actif', b.dataset.mode === mode));
        q(d, '#pub-quand').hidden = mode === 'now';
        q(d, '#pub-aide-date').textContent = mode === 'draft' ? 'Le brouillon est rangé à cette date dans le calendrier de Postiz.' : mode === 'schedule' ? 'Postiz publiera tout seul à cette date.' : '';
        q(d, '#pub-envoyer').textContent = { draft: 'Créer le brouillon', schedule: 'Programmer', now: 'Publier maintenant' }[mode];
      };
      qa(d, '[data-mode]').forEach((b) => b.addEventListener('click', () => { mode = b.dataset.mode; majMode(); }));
      majMode();

      vigns(doc, q(d, '#pub-vigns'), true, true, anciennes.alts && anciennes.alts.length === doc.pages ? anciennes.alts : alts).then(() => {
        if (anciennes.pages) qa(d, '[data-page]').forEach((x) => { x.checked = anciennes.pages.includes(Number(x.dataset.page)); });
        avertir();
      });
      q(d, '#pub-vigns').addEventListener('change', (e) => { const v = e.target.closest('.vign'); if (v && e.target.dataset.page) v.classList.toggle('off', !e.target.checked); avertir(); });

      // comptes Postiz
      let comptes = [], memoire = {};
      const reglages = {};
      try {
        const r = await M.api('/api/postiz/comptes'); comptes = r.comptes; memoire = r.memoire || {};
      } catch (e) {
        q(d, '#pub-comptes').innerHTML = `<p class="message erreur">${E(e.message)}</p>`;
      }
      const coches = new Set(anciennes.comptes || memoire.comptes || comptes.filter((c) => c.reseau.startsWith('instagram')).map((c) => c.id));
      q(d, '#pub-liens').checked = !!(anciennes.liensCourts ?? memoire.liensCourts);
      for (const c of comptes) reglages[c.id] = { ...defaut, titre: doc.nom.slice(0, 90), ...((memoire.reglages || {})[c.id] || {}), ...((anciennes.reglages || {})[c.id] || {}) };
      const dessinerComptes = () => {
        if (!comptes.length) { if (!q(d, '#pub-comptes .erreur')) q(d, '#pub-comptes').innerHTML = '<p class="aide">Aucun compte dans Postiz. Connecte tes réseaux dans Postiz d\'abord.</p>'; return; }
        q(d, '#pub-comptes').innerHTML = comptes.map((c) => `<div class="compte${c.pris ? '' : ' inactif'}" data-compte="${E(c.id)}">
          <label class="haut">${c.pris ? `<input type="checkbox" data-coche${coches.has(c.id) ? ' checked' : ''}>` : '<input type="checkbox" disabled>'}
            ${c.image ? `<img src="${E(c.image)}" alt="" referrerpolicy="no-referrer">` : '<img alt="">'}
            <span class="qui"><span>${E(c.nom)}</span><small>${E(c.nomReseau)}${c.pris ? '' : ' · ' + E(c.raison)}</small></span></label>
          ${c.pris && coches.has(c.id) ? `<div class="reglages-compte">${reglagesCompte(c, reglages[c.id])}</div>` : ''}</div>`).join('');
        avertir();
      };
      dessinerComptes();
      q(d, '#pub-comptes').addEventListener('change', (e) => {
        const bloc = e.target.closest('[data-compte]'); if (!bloc) return;
        const id = bloc.dataset.compte;
        if ('coche' in e.target.dataset) { e.target.checked ? coches.add(id) : coches.delete(id); dessinerComptes(); return; }
        const k = e.target.dataset.r; if (!k) return;
        const r = reglages[id];
        if (e.target.type === 'checkbox') r[k] = e.target.checked;
        else if (k === 'collaborateurs') r[k] = e.target.value.split(',').map((x) => x.trim().replace(/^@/, '')).filter(Boolean).slice(0, 3);
        else r[k] = e.target.value;
        if (k === 'texteDifferent') { const t = bloc.querySelector('[data-texte-compte]'); t.hidden = !r.texteDifferent; if (r.texteDifferent && !r.texte) { r.texte = q(d, '#pub-description').value; t.querySelector('textarea').value = r.texte; } }
        avertir();
      });
      q(d, '#pub-comptes').addEventListener('input', (e) => {
        const bloc = e.target.closest('[data-compte]'); const k = e.target.dataset.r;
        if (bloc && (k === 'texte' || k === 'titre')) { reglages[bloc.dataset.compte][k] = e.target.value; avertir(); }
      });

      // avertissements : nombre d'images, longueur du texte, story
      function avertir() {
        const pages = qa(d, '[data-page]').filter((x) => x.checked).length;
        const txt = q(d, '#pub-description').value;
        const hashtags = (txt.match(/#[\p{L}\p{N}_]+/gu) || []).length;
        const compteur = q(d, '#pub-compteur');
        compteur.textContent = `${[...txt].length} / 2200 caractères · ${hashtags} hashtag${hashtags > 1 ? 's' : ''}${hashtags > 5 ? ' (3 à 5 suffisent)' : ''}`;
        compteur.classList.toggle('trop', [...txt].length > 2200 || hashtags > 30);
        for (const c of comptes) {
          const z = q(d, `[data-compte="${CSS.escape(c.id)}"] [data-avert]`); if (!z) continue;
          const r = reglages[c.id];
          const t = r.texteDifferent ? r.texte : txt;
          const av = [];
          if (c.maxiImages && pages > c.maxiImages) av.push(`${c.maxiImages} images au maximum : seules les ${c.maxiImages} premières partiront`);
          if (c.limiteTexte && [...t].length > c.limiteTexte) av.push(`légende trop longue (${[...t].length} / ${c.limiteTexte})`);
          if (c.reseau.startsWith('instagram') && r.typeInstagram === 'story' && doc.hauteur / doc.largeur < 1.7) av.push('une story est en 9:16 : décline le post en « Story 9:16 » pour un meilleur rendu');
          if (c.reseau.startsWith('instagram') && r.typeInstagram === 'story' && q(d, '#pub-commentaire').value.trim()) av.push('pas de commentaire sur une story');
          z.textContent = av.join(' · ');
          z.classList.toggle('rouge', av.length > 0);
        }
      }
      q(d, '#pub-description').addEventListener('input', avertir);
      q(d, '#pub-commentaire').addEventListener('input', avertir);

      // textes proposés par Gemini
      const montrerProps = (props) => {
        q(d, '#pub-props').innerHTML = (props || []).map((p, i) => `<button class="prop-ia" data-prop="${i}"><b>${E(p.angle || 'Proposition ' + (i + 1))}</b>${E(p.description)}${p.hashtags?.length ? '\n\n' + E(p.hashtags.join(' ')) : ''}</button>`).join('');
        q(d, '#pub-props').onclick = (e) => {
          const b = e.target.closest('[data-prop]'); if (!b) return;
          const p = props[Number(b.dataset.prop)];
          q(d, '#pub-description').value = p.description + (p.hashtags?.length ? '\n\n' + p.hashtags.join(' ') : '');
          for (const c of comptes) if (c.reseau === 'tiktok' && p.titre) { reglages[c.id].titre = p.titre.slice(0, 90); }
          dessinerComptes(); avertir();
        };
      };
      montrerProps(ia.propositions);
      q(d, '#pub-gemini').addEventListener('click', async () => {
        const b = q(d, '#pub-gemini'); b.disabled = true; b.textContent = 'Gemini réfléchit…';
        try {
          if (sauver) await sauver();
          const r = await M.json(`/api/posts/${doc.id}/textes`, 'POST', { contexte: q(d, '#pub-contexte').value, langue: q(d, '#pub-langue').value });
          doc.textesIA = { contexte: q(d, '#pub-contexte').value, langue: q(d, '#pub-langue').value, propositions: r.propositions };
          montrerProps(r.propositions);
        } catch (e) { toast(e.message); }
        b.disabled = false; b.textContent = 'Proposer avec Gemini';
      });
      q(d, '#pub-consigne').addEventListener('click', async () => {
        try {
          if (sauver) await sauver();
          const r = await M.json(`/api/posts/${doc.id}/textes/consigne`, 'POST', { contexte: q(d, '#pub-contexte').value, langue: q(d, '#pub-langue').value });
          await navigator.clipboard.writeText(r.texte);
          toast('Consigne copiée : colle-la dans Gemini ou ChatGPT, puis colle la réponse choisie dans la légende.');
        } catch (e) { toast(e.message || 'Copie impossible'); }
      });
      q(d, '#pub-creneau').addEventListener('click', async () => {
        const id = [...coches][0];
        if (!id) { toast('Coche d\'abord un compte'); return; }
        try {
          const r = await M.api(`/api/postiz/creneau/${encodeURIComponent(id)}`);
          if (r.date) { q(d, '#pub-date').value = enLocal(new Date(r.date)); if (mode === 'now') { mode = 'schedule'; majMode(); } }
          else toast('Postiz n\'a pas proposé de créneau');
        } catch (e) { toast(e.message); }
      });

      // résultat de l'envoi précédent / en cours
      const resultat = (p) => {
        const z = q(d, '#pub-resultat');
        if (!p || !p.statut) { z.innerHTML = p && p.message ? `<div class="resultat-pub envoi">${E(p.message)}</div>` : ''; return; }
        const quand = p.date ? new Date(p.date).toLocaleString('fr-FR', { dateStyle: 'full', timeStyle: 'short' }) : '';
        z.innerHTML = `<div class="resultat-pub ${p.statut === 'erreur' ? 'erreur' : p.statut === 'envoi' ? 'envoi' : ''}">${E(p.message || '')}
          ${p.statut === 'envoye' && p.mode !== 'now' && quand ? `<br><small>${p.mode === 'schedule' ? 'Publication prévue' : 'Rangé'} le ${E(quand)}.</small>` : ''}
          ${p.statut === 'envoye' && (p.resultat || []).length ? '<div style="margin-top:8px;display:flex;gap:8px;flex-wrap:wrap"><button id="pub-retirer">Retirer de Postiz</button><span class="aide">Un nouvel envoi crée un autre post dans Postiz.</span></div>' : ''}</div>`;
        const r = q(d, '#pub-retirer');
        if (r) r.addEventListener('click', async () => {
          if (!confirm('Supprimer ce post de Postiz (brouillon ou publication programmée) ?')) return;
          try { const x = await M.api(`/api/posts/${doc.id}/publication`, { method: 'DELETE' }); doc.publication = x.publication; resultat(x.publication); } catch (e) { toast(e.message); }
        });
      };
      resultat(pub);

      async function suivre() {
        for (;;) {
          await new Promise((r) => setTimeout(r, 1500));
          let x; try { x = await M.api(`/api/posts/${doc.id}`); } catch (_) { continue; }
          doc.publication = x.publication; doc.revision = x.revision;
          resultat(x.publication);
          q(d, '#pub-msg').textContent = x.publication?.statut === 'envoi' ? x.publication.message : '';
          if (x.publication?.statut !== 'envoi') return x.publication;
        }
      }
      if (pub.statut === 'envoi') suivre();

      q(d, '#pub-envoyer').addEventListener('click', async () => {
        const msg = q(d, '#pub-msg');
        const pages = qa(d, '[data-page]').filter((x) => x.checked).map((x) => Number(x.dataset.page));
        const choisis = [...coches].filter((id) => comptes.find((c) => c.id === id && c.pris));
        if (!pages.length) { msg.textContent = 'Coche au moins une slide.'; return; }
        if (!choisis.length) { msg.textContent = 'Coche au moins un compte.'; return; }
        let date = null;
        if (mode !== 'now') {
          const v = q(d, '#pub-date').value;
          if (!v) { msg.textContent = 'Choisis une date.'; return; }
          date = new Date(v);
          if (mode === 'schedule' && date.getTime() < Date.now() + 120000) { msg.textContent = 'La date doit être dans le futur.'; return; }
        }
        if (mode === 'now' && !confirm('Publier tout de suite sur ' + choisis.map((id) => comptes.find((c) => c.id === id).nomReseau).join(', ') + ' ?')) return;
        const b = q(d, '#pub-envoyer'); b.disabled = true;
        try {
          if (sauver) await sauver();
          for (const p of pages) {
            msg.textContent = `Rendu de la slide ${p} sur ${doc.pages}…`;
            const blob = await M.rendreSlide(doc, p - 1, { largeur: doc.largeur, qualite: 0.93 });
            await M.api(`/api/posts/${doc.id}/slides/${p}`, { method: 'PUT', headers: { 'Content-Type': 'image/jpeg' }, body: blob });
          }
          msg.textContent = 'Envoi à Postiz…';
          const options = {
            comptes: choisis, mode, date: date ? date.toISOString() : null, pages,
            alts: Array.from({ length: doc.pages }, (_, i) => q(d, `[data-alt="${i + 1}"]`)?.value || ''),
            description: q(d, '#pub-description').value, commentaire: q(d, '#pub-commentaire').value,
            liensCourts: q(d, '#pub-liens').checked, reglages: Object.fromEntries(choisis.map((id) => [id, reglages[id]])),
          };
          const x = await M.json(`/api/posts/${doc.id}/publier`, 'POST', options);
          doc.publication = x.publication; doc.revision = x.revision;
          resultat(x.publication);
          const fin = await suivre();
          msg.textContent = fin?.statut === 'envoye' ? 'C\'est fait.' : '';
        } catch (e) { msg.textContent = e.message; }
        b.disabled = false;
      });
    },
  };
})();
