// Zone « Texte du post » : un contexte, puis titre, description, hashtags et tags proposés par l'IA.
// Partagée par la page des vidéos YouTube et celle des vidéos partition / piano roll.
// TextesIA.init({ conteneur, pid, n, clip, sauver, vider, appliquer })
//   n() : numéro de l'extrait ; clip() : l'extrait (objet modifiable) ; sauver(modif) : enregistrement différé ;
//   vider() : enregistre tout de suite ce qui attend ; appliquer(titre, description, tags) : remplit les champs de la page.
window.TextesIA = (() => {
  const ADRESSES = { gemini: 'https://gemini.google.com/app', chatgpt: 'https://chatgpt.com/' };
  const NOMS = { gemini: 'Gemini', chatgpt: 'ChatGPT' };
  const echap = (t) => String(t ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  const GABARIT = `
    <div class="zone-textes">
      <div class="titre-sous-etape">Texte du post proposé par l'IA</div>
      <label class="champ">Contexte de cette vidéo
        <textarea data-t="contexte" rows="3" maxlength="3000" placeholder="Ce que l'IA ne peut pas deviner : l'histoire du morceau, ce qui se passe à ce moment, ce que tu veux mettre en avant (sortie, album, coulisses de l'orchestration...)"></textarea>
      </label>
      <div class="ligne-actions">
        <span class="aide">Langue</span>
        <span class="choix" data-t="langue"><button type="button" data-val="fr">Français</button><button type="button" data-val="en">Anglais</button><button type="button" data-val="fr+en">Les deux</button></span>
      </div>
      <details class="presentation">
        <summary>Présentation de Seasons <span class="aide">(gardée pour toutes les vidéos)</span></summary>
        <textarea data-t="presentation" rows="4" maxlength="4000" placeholder="Qui tu es, ton projet, ton style, ton public, tes liens. Ex. : Seasons, compositeur ; musique orchestrale et métal symphonique autour de la guerre de 1870-1871 ; web-série en préparation."></textarea>
        <div class="aide" data-t="presentation-etat"></div>
      </details>
      <div class="ligne-actions">
        <button type="button" class="principal" data-t="proposer">Proposer 3 textes</button>
        <button type="button" data-ia-texte="gemini">Copier pour Gemini</button>
        <button type="button" data-ia-texte="chatgpt">Copier pour ChatGPT</button>
      </div>
      <details class="voir-consigne"><summary>Voir la consigne</summary>
        <textarea data-t="consigne" readonly rows="10"></textarea>
        <button type="button" class="discret" data-t="copier">Copier</button>
      </details>
      <p class="message" data-t="message"></p>
      <div class="propositions-textes" data-t="propositions"></div>
    </div>`;

  function init(o) {
    o.conteneur.innerHTML = GABARIT;
    const el = (k) => o.conteneur.querySelector(`[data-t="${k}"]`);
    const base = () => `/api/projets/${encodeURIComponent(o.pid)}/clips/${o.n()}/textes`;
    let presentation = '', minuteriePres = null, gemini = true, dernieres = null;

    async function api(url, options = {}) {
      const r = await fetch(url, options);
      if (r.status === 401) { location.href = '/connexion?suite=' + encodeURIComponent(location.pathname); throw new Error('Connexion requise'); }
      const rep = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(rep.erreur || rep.detail || `Erreur ${r.status}`);
      return rep;
    }
    const t = () => { const c = o.clip(); return (c.textesIA = { contexte: '', langue: 'fr', propositions: [], ...(c.textesIA || {}) }); };
    const message = (texte, erreur = false) => { el('message').innerHTML = texte; el('message').classList.toggle('erreur', erreur); };

    const clipPret = () => { try { return !!o.clip(); } catch (e) { return false; } };  // page encore en chargement
    function afficher() {
      if (!clipPret()) return;
      const x = t();
      if (document.activeElement !== el('contexte')) el('contexte').value = x.contexte || '';
      el('langue').querySelectorAll('button').forEach((b) => b.classList.toggle('actif', b.dataset.val === (x.langue || 'fr')));
      if (document.activeElement !== el('presentation')) el('presentation').value = presentation;
      el('proposer').hidden = !gemini;
      el('proposer').disabled = x.statut === 'generation';
      if (el('consigne').closest('details').open) afficherConsigne();
      const props = x.propositions || [];
      const cle = JSON.stringify(props);
      if (cle === dernieres) return;  // ne redessine que si les propositions ont changé (évite de perdre un clic)
      dernieres = cle;
      el('propositions').innerHTML = props.map((p, i) => `
        <article class="proposition-texte">
          <div class="entete-proposition"><span class="angle">${echap(p.angle || `Version ${i + 1}`)}</span>
            <span><button type="button" class="principal" data-utiliser="${i}">Utiliser</button>
            <button type="button" class="discret" data-copier="${i}">Copier</button></span></div>
          <div class="titre-proposition">${echap(p.titre)}</div>
          <p class="description-proposition">${echap(p.description).replace(/\n/g, '<br>')}</p>
          <div class="hashtags">${p.hashtags.map(echap).join(' ')}</div>
          <div class="aide">Tags YouTube : ${p.tags.map(echap).join(', ')}</div>
        </article>`).join('');
    }
    const sauverTextes = () => { const x = t(); o.sauver({ textesIA: { contexte: x.contexte, langue: x.langue } }); };

    el('contexte').addEventListener('input', (e) => { t().contexte = e.target.value; sauverTextes(); });
    el('langue').addEventListener('click', (e) => {
      const b = e.target.closest('button'); if (!b) return;
      t().langue = b.dataset.val; sauverTextes(); afficher();
    });
    el('presentation').addEventListener('input', (e) => {
      presentation = e.target.value; el('presentation-etat').textContent = 'Modifications…';
      clearTimeout(minuteriePres);
      minuteriePres = setTimeout(enregistrerPresentation, 600);
    });
    async function enregistrerPresentation() {
      clearTimeout(minuteriePres);
      try {
        await api('/api/reglages/contexte', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ texte: presentation }) });
        el('presentation-etat').textContent = 'Enregistrée pour toutes les vidéos.';
      } catch (err) { el('presentation-etat').textContent = 'Non enregistrée : ' + err.message; }
    }
    async function avant() { await o.vider(); if (el('presentation-etat').textContent === 'Modifications…') await enregistrerPresentation(); }

    el('proposer').addEventListener('click', async () => {
      await avant();
      t().statut = 'generation'; afficher();
      message('<span class="rond"></span>L\'IA écrit 3 propositions (10 à 30 secondes)...');
      try {
        const c = await api(base(), { method: 'POST' });
        o.clip().textesIA = c.textesIA;
        message('Choisis une version et clique « Utiliser » : tu peux encore la retoucher dans le texte du post.');
      } catch (err) {
        t().statut = 'erreur';
        message(echap(err.message) + ' Tu peux passer par « Copier pour Gemini » à la place.', true);
      }
      afficher();
    });

    async function consigne() { return (await api(base() + '/consigne')).texte; }
    async function afficherConsigne() { try { el('consigne').value = await consigne(); } catch (e) { /* rien */ } }
    el('consigne').closest('details').addEventListener('toggle', async (e) => { if (e.target.open) { await avant(); afficherConsigne(); } });
    el('copier').addEventListener('click', async () => {
      el('consigne').select();
      let ok = false;
      try { await navigator.clipboard.writeText(el('consigne').value); ok = true; } catch (e) { ok = document.execCommand('copy'); }
      el('copier').textContent = ok ? 'Copiée' : 'Sélectionnée : fais Ctrl+C';
      setTimeout(() => { el('copier').textContent = 'Copier'; }, 2000);
    });
    async function copier(promesse) {
      // ClipboardItem accepte une promesse : la copie reste rattachée au clic même si la réponse arrive après.
      if (window.ClipboardItem && navigator.clipboard?.write) {
        try { await navigator.clipboard.write([new ClipboardItem({ 'text/plain': promesse.then((x) => new Blob([x], { type: 'text/plain' })) })]); return true; }
        catch (e) { /* méthode simple ci-dessous */ }
      }
      try { await navigator.clipboard.writeText(await promesse); return true; } catch (e) { return false; }
    }
    o.conteneur.querySelectorAll('[data-ia-texte]').forEach((b) => b.addEventListener('click', async () => {
      const ia = b.dataset.iaTexte;
      const ok = await copier((async () => { await avant(); return consigne(); })());
      const onglet = window.open(ADRESSES[ia], '_blank');
      if (onglet) onglet.opener = null;
      if (!ok) { el('consigne').closest('details').open = true; afficherConsigne(); }
      message((ok ? 'Consigne copiée. ' : 'Copie automatique impossible : copie-la depuis « Voir la consigne ». ')
        + (onglet ? `Dans ${NOMS[ia]} : ` : `Ouvre <a href="${ADRESSES[ia]}" target="_blank" rel="noopener">${NOMS[ia]}</a>, `)
        + '<kbd>Ctrl</kbd>+<kbd>V</kbd>, Entrée, puis recopie la version qui te plaît dans le texte du post.');
    }));

    function texteComplet(p) { return `${p.description}\n\n${p.hashtags.join(' ')}`.trim(); }
    el('propositions').addEventListener('click', async (e) => {
      const u = e.target.closest('[data-utiliser]'), c = e.target.closest('[data-copier]');
      if (u) {
        const p = t().propositions[+u.dataset.utiliser];
        o.appliquer(p.titre, texteComplet(p), p.tags);
        message('Version reprise dans le titre et le texte du post. Les tags iront dans le brouillon YouTube.');
      } else if (c) {
        const p = t().propositions[+c.dataset.copier];
        const ok = await copier(Promise.resolve(`${p.titre}\n\n${texteComplet(p)}\n\nTags : ${p.tags.join(', ')}`));
        c.textContent = ok ? 'Copié' : 'Échec'; setTimeout(() => { c.textContent = 'Copier'; }, 2000);
      }
    });

    api('/api/reglages').then((r) => { presentation = r.contexteSeasons || ''; gemini = !!(r.services || {}).gemini; afficher(); }).catch(() => {});
    afficher();
    return { afficher };
  }
  return { init };
})();
