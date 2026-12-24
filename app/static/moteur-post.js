/* Moteur de rendu des posts (éditeur, mode « remplir », export et envoi à Postiz).
   Un même code dessine l'aperçu à l'écran et les images exportées : ce qu'on voit est ce qui part.
   Les calques sont des formes Konva dessinées à la main (texte riche, image recadrée, forme). */
(function () {
  'use strict';
  const M = {};
  window.MoteurPost = M;

  // ---------------------------------------------------------------- polices
  M.catalogue = [];
  let catalogueCharge = null;
  M.chargerCatalogue = () => (catalogueCharge = catalogueCharge || fetch('/api/polices').then((r) => r.json()).then((l) => { M.catalogue = l; return l; }));
  const nomPolice = (id) => (M.catalogue.find((p) => p.id === id) || { nom: id }).nom;
  M.famille = (id, poids) => `Atelier ${nomPolice(id)} ${poids}`;
  M.poidsProche = (id, poids) => {
    const p = M.catalogue.find((x) => x.id === id);
    if (!p) return poids;
    return p.poids.reduce((a, b) => (Math.abs(b - poids) < Math.abs(a - poids) || (Math.abs(b - poids) === Math.abs(a - poids) && b > a) ? b : a), p.poids[0]);
  };
  const polices = {};
  M.chargerPolice = (id, poids) => {
    const cle = `${id}-${poids}`;
    if (!polices[cle]) {
      const f = new FontFace(M.famille(id, poids), `url(/polices/${id}-${poids}.ttf)`);
      polices[cle] = f.load().then((x) => { document.fonts.add(x); M.mesures.clear(); return x; }).catch(() => null);
    }
    return polices[cle];
  };
  const policesDe = (c) => {
    if (c.type !== 'texte') return [];
    const l = [[c.police, c.poids]];
    if (c.accent && (c.accent.police || c.accent.poids)) l.push([c.accent.police || c.police, c.accent.poids || c.poids]);
    return l;
  };

  // ---------------------------------------------------------------- images
  const images = new Map();
  M.image = (url) => {
    if (!url) return null;
    let e = images.get(url);
    if (!e) {
      const img = new Image();
      e = { img, ok: false, erreur: false };
      e.pret = new Promise((res) => {
        img.onload = () => { e.ok = true; res(e); M.surChargement.forEach((f) => f(url)); };
        img.onerror = () => { e.erreur = true; res(e); M.surChargement.forEach((f) => f(url)); };
      });
      img.src = url;
      images.set(url, e);
    }
    return e;
  };
  M.surChargement = new Set();

  M.pret = async (doc) => {
    await M.chargerCatalogue();
    const attentes = [];
    for (const c of doc.calques) {
      for (const [id, p] of policesDe(c)) attentes.push(M.chargerPolice(id, p));
      if (c.type === 'image' && c.media) attentes.push(M.image(c.media).pret);
    }
    await Promise.all(attentes);
    await document.fonts.ready;
  };

  // ---------------------------------------------------------------- texte : découpage en lignes
  const mesureCtx = document.createElement('canvas').getContext('2d');
  M.mesures = new Map();
  const policeCss = (id, poids, taille) => `${taille}px "${M.famille(id, poids)}", sans-serif`;
  function largeur(ctx, police, t, esp) {
    const cle = police + '\u0001' + t;
    let w = M.mesures.get(cle);
    if (w === undefined) {
      ctx.font = police;
      w = ctx.measureText(t).width;
      if (M.mesures.size > 40000) M.mesures.clear();
      M.mesures.set(cle, w);
    }
    return w + esp * [...t].length;
  }

  // « *mots* » = mis en avant (autre couleur, ou autre police) ; une étoile seule reste une étoile
  M.morceaux = (texte) => {
    const s = String(texte || '');
    const etoiles = (s.match(/\*/g) || []).length;
    const res = [];
    let accent = false, courant = '', vues = 0;
    for (const ch of s) {
      if (ch === '*' && !(etoiles % 2 === 1 && vues === etoiles - 1)) {
        vues++;
        if (courant) res.push({ t: courant, accent });
        courant = ''; accent = !accent;
      } else { if (ch === '*') vues++; courant += ch; }
    }
    if (courant) res.push({ t: courant, accent });
    return res;
  };

  function miseEnPage(c, taille) {
    const esp = (c.espacement || 0) * taille / (c.taille || taille);
    const pBase = policeCss(c.police, c.poids, taille);
    const pAcc = policeCss(c.accent?.police || c.police, c.accent?.poids || c.poids, taille);
    const maj = (t) => (c.majuscules ? t.toLocaleUpperCase('fr-FR') : t);
    const paragraphes = [[]];
    for (const m of M.morceaux(c.texte)) {
      const lignes = maj(m.t).split('\n');
      lignes.forEach((l, i) => { if (i) paragraphes.push([]); if (l) paragraphes[paragraphes.length - 1].push({ t: l, accent: m.accent }); });
    }
    const espace = largeur(mesureCtx, pBase, ' ', esp);
    const lignes = [];
    let tropLarge = false;
    for (const para of paragraphes) {
      // mots : suites de lettres sans espace, chacune faite de fragments normal / mis en avant
      const mots = [];
      let mot = [];
      for (const f of para) {
        const bouts = f.t.split(/( +)/);
        for (const b of bouts) {
          if (!b) continue;
          if (/^ +$/.test(b)) { if (mot.length) mots.push(mot); mot = []; for (let k = 1; k < b.length; k++) mots.push([]); }
          else mot.push({ t: b, accent: f.accent });
        }
      }
      if (mot.length) mots.push(mot);
      const ligne0 = () => ({ mots: [], w: 0, dernier: false });
      let ligne = ligne0();
      for (const m of mots) {
        for (const f of m) f.w = largeur(mesureCtx, f.accent ? pAcc : pBase, f.t, esp);
        const w = m.reduce((s, f) => s + f.w, 0);
        if (w > c.l + 0.5) tropLarge = true;
        const ajout = (ligne.mots.length ? espace : 0) + w;
        if (ligne.mots.length && ligne.w + ajout > c.l + 0.5) { lignes.push(ligne); ligne = ligne0(); ligne.mots.push({ f: m, w }); ligne.w = w; }
        else { ligne.mots.push({ f: m, w }); ligne.w += ajout; }
      }
      ligne.dernier = true;
      lignes.push(ligne);
    }
    const lh = taille * (c.interligne || 1.2);
    return { lignes, lh, hauteur: lignes.length * lh, espace, esp, pBase, pAcc, taille, tropLarge };
  }

  M.miseEnPage = (c) => {
    const cle = JSON.stringify([c.texte, c.police, c.poids, c.taille, c.interligne, c.espacement, c.l, c.h, c.majuscules,
      c.accent?.police, c.accent?.poids, c.hauteurFixe, c.ajuster, document.fonts.size]);
    if (c._mep && c._mep.cle === cle) return c._mep.res;
    let taille = c.taille;
    let res = miseEnPage(c, taille);
    if (c.ajuster) {  // texte trop long pour sa zone : on réduit la taille
      const maxH = c.hauteurFixe ? c.h : Infinity;
      let n = 0;
      while ((res.hauteur > maxH + 0.5 || res.tropLarge) && n < 60 && taille > c.taille * 0.2) {
        taille *= 0.96; res = miseEnPage(c, taille); n++;
      }
    }
    Object.defineProperty(c, '_mep', { value: { cle, res }, enumerable: false, configurable: true, writable: true });
    return res;
  };
  M.hauteurTexte = (c) => M.miseEnPage(c).hauteur;

  const metriques = new Map();
  function ascDesc(police) {
    let m = metriques.get(police);
    if (!m) {
      mesureCtx.font = police;
      const t = mesureCtx.measureText('Hgjé');
      const asc = t.fontBoundingBoxAscent ?? t.actualBoundingBoxAscent;
      const desc = t.fontBoundingBoxDescent ?? t.actualBoundingBoxDescent;
      m = { asc, desc };
      metriques.set(police, m);
    }
    return m;
  }

  const lettreParLettre = !('letterSpacing' in CanvasRenderingContext2D.prototype);
  function ecrire(ctx, t, x, y, esp, trait) {
    if (!esp) { trait ? ctx.strokeText(t, x, y) : ctx.fillText(t, x, y); return; }
    if (!lettreParLettre) {
      ctx.letterSpacing = `${esp}px`;
      trait ? ctx.strokeText(t, x, y) : ctx.fillText(t, x, y);
      ctx.letterSpacing = '0px';
      return;
    }
    for (const ch of t) {
      trait ? ctx.strokeText(ch, x, y) : ctx.fillText(ch, x, y);
      x += ctx.measureText(ch).width + esp;
    }
  }

  function dessinerTexte(ctx, c) {
    const r = M.miseEnPage(c);
    const boite = c.hauteurFixe ? c.h : r.hauteur;
    let y = c.hauteurFixe ? (c.h - r.hauteur) * ({ haut: 0, milieu: 0.5, bas: 1 }[c.vertical] || 0) : 0;
    const accCouleur = c.accent?.couleur || c.couleur;
    const { asc, desc } = ascDesc(r.pBase);
    ctx.textBaseline = 'alphabetic';
    const passes = c.contour && c.contour.epaisseur > 0 ? ['trait', 'plein'] : ['plein'];
    for (const passe of passes) {
      let yy = y;
      if (passe === 'trait') {
        ctx.lineJoin = 'round'; ctx.miterLimit = 2;
        ctx.lineWidth = c.contour.epaisseur * 2 * r.taille / c.taille;
        ctx.strokeStyle = c.contour.couleur;
      }
      for (const ligne of r.lignes) {
        const base = yy + (r.lh - (asc + desc)) / 2 + asc;
        const vides = ligne.mots.length - 1;
        let extra = 0;
        if (c.align === 'justifie' && !ligne.dernier && vides > 0) extra = Math.max(0, (c.l - ligne.w) / vides);
        let x = c.align === 'centre' ? (c.l - ligne.w) / 2 : c.align === 'droite' ? c.l - ligne.w : 0;
        ligne.mots.forEach((m, i) => {
          if (i) x += r.espace + extra;
          for (const f of m.f) {
            ctx.font = f.accent ? r.pAcc : r.pBase;
            if (passe === 'plein') ctx.fillStyle = f.accent ? accCouleur : c.couleur;
            ecrire(ctx, f.t, x, base, r.esp, passe === 'trait');
            x += f.w;
          }
        });
        yy += r.lh;
      }
    }
    return boite;
  }

  // ---------------------------------------------------------------- textures (encre usée, grain)
  const motifs = {};
  function motif(type) {
    if (motifs[type]) return motifs[type];
    const t = 384, cv = document.createElement('canvas');
    cv.width = cv.height = t;
    const g = cv.getContext('2d');
    let graine = type === 'encre' ? 7 : 3;
    const alea = () => { graine = (graine * 16807) % 2147483647; return graine / 2147483647; };
    if (type === 'grain') {
      const im = g.createImageData(t, t);
      for (let i = 0; i < t * t; i++) { const v = alea(); im.data[i * 4 + 3] = v > 0.55 ? Math.round((v - 0.55) * 560) : 0; }
      g.putImageData(im, 0, 0);
    } else {
      g.fillStyle = '#000';
      for (let i = 0; i < 1400; i++) {
        const x = alea() * t, y = alea() * t, r = Math.pow(alea(), 3) * 5 + 0.4;
        g.globalAlpha = 0.35 + alea() * 0.65;
        g.beginPath(); g.ellipse(x, y, r * (0.6 + alea()), r, alea() * 3, 0, Math.PI * 2); g.fill();
      }
      for (let i = 0; i < 60; i++) {  // rayures fines
        const x = alea() * t, y = alea() * t;
        g.globalAlpha = 0.25 + alea() * 0.4; g.lineWidth = 0.6 + alea();
        g.beginPath(); g.moveTo(x, y); g.lineTo(x + (alea() - 0.5) * 60, y + (alea() - 0.5) * 14); g.strokeStyle = '#000'; g.stroke();
      }
    }
    motifs[type] = cv;
    return cv;
  }

  function echelleDe(ctx) {
    const m = ctx.getTransform();
    return Math.hypot(m.a, m.b) || 1;
  }

  function avecOmbre(ctx, c, s, f) {
    if (c.ombre && c.ombre.opacite > 0) {
      const o = c.ombre;
      const a = Math.round(o.opacite * 255).toString(16).padStart(2, '0');
      ctx.shadowColor = o.couleur + a;
      ctx.shadowBlur = o.flou * s;
      // le décalage de l'ombre ne tourne pas avec le canevas : on le tourne à la main
      const ang = (c.rotation || 0) * Math.PI / 180;
      ctx.shadowOffsetX = (o.dx * Math.cos(ang) - o.dy * Math.sin(ang)) * s;
      ctx.shadowOffsetY = (o.dx * Math.sin(ang) + o.dy * Math.cos(ang)) * s;
    }
    f();
    ctx.shadowColor = 'transparent'; ctx.shadowBlur = 0; ctx.shadowOffsetX = 0; ctx.shadowOffsetY = 0;
  }

  function texteAvecTexture(ctx, c) {
    const s = echelleDe(ctx);
    const r = M.miseEnPage(c);
    const h = c.hauteurFixe ? c.h : r.hauteur;
    const marge = (c.contour?.epaisseur || 0) * 2 + r.taille * 0.5;
    const k = Math.min(s, 4096 / Math.max(c.l + 2 * marge, h + 2 * marge));
    const cv = document.createElement('canvas');
    cv.width = Math.max(1, Math.ceil((c.l + 2 * marge) * k)); cv.height = Math.max(1, Math.ceil((h + 2 * marge) * k));
    const g = cv.getContext('2d');
    g.scale(k, k); g.translate(marge, marge);
    dessinerTexte(g, c);
    g.setTransform(1, 0, 0, 1, 0, 0);
    g.globalCompositeOperation = 'destination-out';
    g.globalAlpha = Math.min(1, 0.25 + c.intensite * 0.9);
    const p = g.createPattern(motif(c.texture), 'repeat');
    const taillePattern = c.texture === 'grain' ? 1 : Math.max(0.5, r.taille / 60) * k;
    p.setTransform(new DOMMatrix().scale(taillePattern, taillePattern));
    g.fillStyle = p; g.fillRect(0, 0, cv.width, cv.height);
    avecOmbre(ctx, c, s, () => ctx.drawImage(cv, -marge, -marge, c.l + 2 * marge, h + 2 * marge));
  }

  // ---------------------------------------------------------------- chemins (formes libres en coordonnées 0..1)
  M.chemin = (d, l, h) => {
    const p = new Path2D();
    const re = /([MLCQZ])([^MLCQZ]*)/g;
    let m;
    while ((m = re.exec(d || ''))) {
      const n = m[2].trim().split(/[\s,]+/).filter(Boolean).map(Number);
      const pts = []; for (let i = 0; i + 1 < n.length; i += 2) pts.push([n[i] * l, n[i + 1] * h]);
      if (m[1] === 'M' && pts[0]) p.moveTo(...pts[0]);
      else if (m[1] === 'L') pts.forEach((q) => p.lineTo(...q));
      else if (m[1] === 'C') for (let i = 0; i + 2 < pts.length; i += 3) p.bezierCurveTo(...pts[i], ...pts[i + 1], ...pts[i + 2]);
      else if (m[1] === 'Q') for (let i = 0; i + 1 < pts.length; i += 2) p.quadraticCurveTo(...pts[i], ...pts[i + 1]);
      else if (m[1] === 'Z') p.closePath();
    }
    return p;
  };
  function contourForme(type, l, h, rayon, d) {
    const p = new Path2D();
    if (type === 'ellipse') p.ellipse(l / 2, h / 2, l / 2, h / 2, 0, 0, Math.PI * 2);
    else if (type === 'chemin') return M.chemin(d, l, h);
    else if (rayon > 0 && p.roundRect) p.roundRect(0, 0, l, h, Math.min(rayon, l / 2, h / 2));
    else p.rect(0, 0, l, h);
    return p;
  }

  // ---------------------------------------------------------------- images : recadrage et filtres
  const filtreNatif = 'filter' in CanvasRenderingContext2D.prototype;
  const neutre = (f) => !f || (!f.sepia && !f.gris && !f.luminosite && !f.contraste && !f.saturation && !f.flou);
  function filtreCss(f, s) {
    if (neutre(f)) return 'none';
    const morceaux = [];
    if (f.sepia) morceaux.push(`sepia(${f.sepia})`);
    if (f.gris) morceaux.push(`grayscale(${f.gris})`);
    if (f.luminosite) morceaux.push(`brightness(${1 + f.luminosite})`);
    if (f.contraste) morceaux.push(`contrast(${1 + f.contraste})`);
    if (f.saturation) morceaux.push(`saturate(${1 + f.saturation})`);
    if (f.flou) morceaux.push(`blur(${f.flou * s}px)`);
    return morceaux.join(' ');
  }
  // navigateurs sans filtres de canevas (Safari) : on calcule les pixels une fois par image et par réglage
  const imagesFiltrees = new Map();
  function imageFiltree(e, f) {
    const cle = e.img.src + JSON.stringify(f);
    let cv = imagesFiltrees.get(cle);
    if (cv) return cv;
    cv = document.createElement('canvas');
    const k = Math.min(1, 2048 / Math.max(e.img.naturalWidth, e.img.naturalHeight));
    cv.width = Math.round(e.img.naturalWidth * k); cv.height = Math.round(e.img.naturalHeight * k);
    const g = cv.getContext('2d');
    g.drawImage(e.img, 0, 0, cv.width, cv.height);
    const im = g.getImageData(0, 0, cv.width, cv.height), d = im.data;
    const lum = 1 + (f.luminosite || 0), con = 1 + (f.contraste || 0), sat = 1 + (f.saturation || 0);
    for (let i = 0; i < d.length; i += 4) {
      let r = d[i], v = d[i + 1], b = d[i + 2];
      if (f.sepia) {
        const s = f.sepia;
        const r2 = 0.393 * r + 0.769 * v + 0.189 * b, v2 = 0.349 * r + 0.686 * v + 0.168 * b, b2 = 0.272 * r + 0.534 * v + 0.131 * b;
        r = r + (r2 - r) * s; v = v + (v2 - v) * s; b = b + (b2 - b) * s;
      }
      const gr = 0.2126 * r + 0.7152 * v + 0.0722 * b;
      const gs = Math.max(0, Math.min(1, 1 - (f.gris || 0))) * sat;
      r = gr + (r - gr) * gs; v = gr + (v - gr) * gs; b = gr + (b - gr) * gs;
      r = ((r * lum) - 128) * con + 128; v = ((v * lum) - 128) * con + 128; b = ((b * lum) - 128) * con + 128;
      d[i] = r; d[i + 1] = v; d[i + 2] = b;
    }
    g.putImageData(im, 0, 0);
    if (imagesFiltrees.size > 30) imagesFiltrees.clear();
    imagesFiltrees.set(cle, cv);
    return cv;
  }

  function dessinerImage(ctx, c, options) {
    const s = echelleDe(ctx);
    const e = M.image(c.media);
    const chemin = c.masque ? contourForme(c.masque.type, c.l, c.h, c.masque.rayon, c.masque.d) : contourForme('rect', c.l, c.h, 0);
    if (!e || !e.ok) {
      if (options.vide !== false) {
        ctx.fillStyle = '#2a2622'; ctx.fill(chemin);
        ctx.strokeStyle = '#6b6357'; ctx.lineWidth = 2 / s; ctx.setLineDash([8 / s, 6 / s]); ctx.stroke(chemin); ctx.setLineDash([]);
        const t = c.zone ? c.zone.libelle : (e && e.erreur ? 'Image introuvable' : c.media ? 'Chargement…' : 'Image');
        const taille = Math.max(14, Math.min(c.l, c.h) / 9);
        ctx.font = `600 ${taille}px system-ui, sans-serif`; ctx.fillStyle = '#b9ae9f'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
        ctx.fillText(t, c.l / 2, c.h / 2, c.l * 0.9); ctx.textAlign = 'start'; ctx.textBaseline = 'alphabetic';
      }
      return;
    }
    const nw = e.img.naturalWidth, nh = e.img.naturalHeight, r = c.recadrage || { x0: 0, y0: 0, x1: 1, y1: 1 };
    avecOmbre(ctx, c, s, () => {
      if (c.ombre) { ctx.fillStyle = '#000'; ctx.fill(chemin); }  // l'ombre suit la forme de l'image
    });
    ctx.save();
    ctx.clip(chemin);
    if (c.miroirH || c.miroirV) { ctx.translate(c.miroirH ? c.l : 0, c.miroirV ? c.h : 0); ctx.scale(c.miroirH ? -1 : 1, c.miroirV ? -1 : 1); }
    let source = e.img, sw = nw, sh = nh;
    if (!neutre(c.filtres)) {
      if (filtreNatif) ctx.filter = filtreCss(c.filtres, s);
      else { source = imageFiltree(e, c.filtres); sw = source.width; sh = source.height; }
    }
    // recadrage : la partie (x0,y0)-(x1,y1) de l'image (en fractions) remplit le cadre
    const dx = (0 - r.x0) / (r.x1 - r.x0) * c.l, dy = (0 - r.y0) / (r.y1 - r.y0) * c.h;
    const dw = c.l / (r.x1 - r.x0), dh = c.h / (r.y1 - r.y0);
    ctx.drawImage(source, 0, 0, sw, sh, dx, dy, dw, dh);
    ctx.filter = 'none';
    ctx.restore();
    if (c.contour && c.contour.epaisseur > 0) { ctx.strokeStyle = c.contour.couleur; ctx.lineWidth = c.contour.epaisseur; ctx.stroke(chemin); }
  }

  function dessinerForme(ctx, c) {
    const s = echelleDe(ctx);
    if (c.forme === 'ligne') {
      const p = new Path2D(); p.moveTo(0, c.h / 2); p.lineTo(c.l, c.h / 2);
      ctx.lineCap = 'round';
      avecOmbre(ctx, c, s, () => { ctx.strokeStyle = c.contour?.couleur || '#ffffff'; ctx.lineWidth = c.contour?.epaisseur || 4; ctx.stroke(p); });
      return;
    }
    const p = contourForme(c.forme, c.l, c.h, c.rayon, c.d);
    if (c.miroirH || c.miroirV) { ctx.translate(c.miroirH ? c.l : 0, c.miroirV ? c.h : 0); ctx.scale(c.miroirH ? -1 : 1, c.miroirV ? -1 : 1); }
    if (c.remplissage) avecOmbre(ctx, c, s, () => { ctx.fillStyle = c.remplissage; ctx.fill(p); });
    if (c.contour && c.contour.epaisseur > 0) {
      const f = () => { ctx.strokeStyle = c.contour.couleur; ctx.lineWidth = c.contour.epaisseur; ctx.stroke(p); };
      c.remplissage ? f() : avecOmbre(ctx, c, s, f);
    }
  }

  M.dessiner = function (ctx, c, options = {}) {
    if (c.type === 'texte') {
      if (c.texture) texteAvecTexture(ctx, c);
      else if (c.miroirH || c.miroirV) {
        ctx.save(); ctx.translate(c.miroirH ? c.l : 0, c.miroirV ? c.h : 0); ctx.scale(c.miroirH ? -1 : 1, c.miroirV ? -1 : 1);
        avecOmbre(ctx, c, echelleDe(ctx), () => dessinerTexte(ctx, c)); ctx.restore();
      } else avecOmbre(ctx, c, echelleDe(ctx), () => dessinerTexte(ctx, c));
    } else if (c.type === 'image') dessinerImage(ctx, c, options);
    else dessinerForme(ctx, c);
  };

  // ---------------------------------------------------------------- scène Konva
  M.hauteurAffichee = (c) => (c.type === 'texte' && !c.hauteurFixe ? Math.max(1, M.hauteurTexte(c)) : c.h);

  class Scene {
    constructor(conteneur, options = {}) {
      this.options = options;
      this.stage = new Konva.Stage({ container: conteneur, width: 10, height: 10 });
      this.fond = new Konva.Layer({ listening: false });
      this.contenu = new Konva.Layer();
      this.stage.add(this.fond, this.contenu);
      this.rectFond = new Konva.Rect({ x: 0, y: 0, fill: '#000' });
      this.fond.add(this.rectFond);
      this.noeuds = new Map();
      this.doc = null;
      this._recharger = () => this.dessiner();
      M.surChargement.add(this._recharger);
    }
    detruire() { M.surChargement.delete(this._recharger); this.stage.destroy(); }
    dessiner() { this.fond.batchDraw(); this.contenu.batchDraw(); }
    _creer(c) {
      const scene = this;
      const groupe = new Konva.Group({ id: 'g' + c.id });
      const n = new Konva.Shape({
        id: c.id,
        sceneFunc(ctx) { const cal = n.getAttr('calque'); if (cal) M.dessiner(ctx._context, cal, scene.options); },
        hitFunc(ctx) { ctx.beginPath(); ctx.rect(0, 0, n.width(), n.height()); ctx.closePath(); ctx.fillShape(n); },
        perfectDrawEnabled: false,
      });
      groupe.add(n);
      this.contenu.add(groupe);
      const e = { groupe, n };
      this.noeuds.set(c.id, e);
      if (this.options.surCreation) this.options.surCreation(n, c);
      return e;
    }
    placer(c) {
      const e = this.noeuds.get(c.id) || this._creer(c);
      const h = M.hauteurAffichee(c);
      if (c.type === 'texte' && !c.hauteurFixe) c.h = h;
      e.n.setAttrs({
        calque: c, x: c.x + c.l / 2, y: c.y + h / 2, width: c.l, height: h, offsetX: c.l / 2, offsetY: h / 2,
        rotation: c.rotation || 0, opacity: c.opacite ?? 1, visible: c.visible !== false, scaleX: 1, scaleY: 1,
        draggable: !!this.options.editable && !c.verrou && !this.options.verrouTout,
        listening: this.options.ecoute ? this.options.ecoute(c) : !!this.options.editable,
      });
      const W = this.doc.largeur, H = this.doc.hauteur;
      if (c.page != null) e.groupe.clip({ x: c.page * W, y: 0, width: W, height: H });
      else e.groupe.clip({ x: undefined, y: undefined, width: undefined, height: undefined });
      return e;
    }
    synchroniser(doc) {
      this.doc = doc;
      const W = doc.largeur, H = doc.hauteur;
      this.rectFond.setAttrs({ width: W * doc.pages, height: H, fill: doc.fond || '#000' });
      const ids = new Set(doc.calques.map((c) => c.id));
      for (const [id, e] of this.noeuds) if (!ids.has(id)) { e.groupe.destroy(); this.noeuds.delete(id); }
      doc.calques.forEach((c, i) => { const e = this.placer(c); e.groupe.zIndex(i); });
      this.dessiner();
    }
    noeud(id) { return this.noeuds.get(id)?.n; }
  }
  M.Scene = Scene;

  // ---------------------------------------------------------------- rendu d'une slide en image (export, Postiz)
  M.rendreSlide = async (doc, i, { largeur = doc.largeur, type = 'image/jpeg', qualite = 0.93 } = {}) => {
    await M.pret(doc);
    const div = document.createElement('div');
    const s = new Scene(div, { editable: false, vide: false });
    s.stage.size({ width: doc.largeur, height: doc.hauteur });
    s.synchroniser(doc);
    s.fond.x(-i * doc.largeur); s.contenu.x(-i * doc.largeur);
    const ratio = largeur / doc.largeur;
    const cv = s.stage.toCanvas({ pixelRatio: ratio });
    s.detruire();
    if (type === 'canvas') return cv;
    return new Promise((res) => cv.toBlob(res, type, qualite));
  };

  // ---------------------------------------------------------------- ZIP (sans compression : les images le sont déjà)
  const tableCrc = (() => { const t = new Uint32Array(256); for (let n = 0; n < 256; n++) { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; t[n] = c >>> 0; } return t; })();
  const crc32 = (u8) => { let c = 0xffffffff; for (let i = 0; i < u8.length; i++) c = tableCrc[(c ^ u8[i]) & 0xff] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
  M.zip = async (fichiers) => {
    const morceaux = [], central = [];
    let pos = 0;
    const enc = new TextEncoder();
    for (const f of fichiers) {
      const data = new Uint8Array(await f.blob.arrayBuffer()), nom = enc.encode(f.nom), crc = crc32(data);
      const h = new DataView(new ArrayBuffer(30));
      h.setUint32(0, 0x04034b50, true); h.setUint16(4, 20, true); h.setUint16(6, 0x0800, true); h.setUint16(8, 0, true);
      h.setUint32(14, crc, true); h.setUint32(18, data.length, true); h.setUint32(22, data.length, true); h.setUint16(26, nom.length, true);
      morceaux.push(h.buffer, nom, data);
      const c = new DataView(new ArrayBuffer(46));
      c.setUint32(0, 0x02014b50, true); c.setUint16(4, 20, true); c.setUint16(6, 20, true); c.setUint16(8, 0x0800, true);
      c.setUint32(16, crc, true); c.setUint32(20, data.length, true); c.setUint32(24, data.length, true); c.setUint16(28, nom.length, true);
      c.setUint32(42, pos, true);
      central.push(c.buffer, nom);
      pos += 30 + nom.length + data.length;
    }
    const tailleCentral = central.reduce((s, b) => s + (b.byteLength ?? b.length), 0);
    const fin = new DataView(new ArrayBuffer(22));
    fin.setUint32(0, 0x06054b50, true); fin.setUint16(8, fichiers.length, true); fin.setUint16(10, fichiers.length, true);
    fin.setUint32(12, tailleCentral, true); fin.setUint32(16, pos, true);
    return new Blob([...morceaux, ...central, fin.buffer], { type: 'application/zip' });
  };

  // ---------------------------------------------------------------- utilitaires partagés
  M.api = async (url, options = {}) => {
    const r = await fetch(url, options);
    if (r.status === 401) { location.href = '/connexion?suite=' + encodeURIComponent(location.pathname); throw new Error('Connexion requise'); }
    const rep = await r.json().catch(() => ({}));
    if (!r.ok) { const e = new Error(rep.erreur || `Erreur ${r.status}`); e.status = r.status; throw e; }
    return rep;
  };
  M.json = (url, methode, corps) => M.api(url, { method: methode, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(corps) });
  M.echap = (t) => String(t ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  M.id = () => Array.from(crypto.getRandomValues(new Uint8Array(5)), (b) => b.toString(16).padStart(2, '0')).join('');
  M.nomFichier = (t) => String(t || 'post').normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[^\w -]+/g, '').trim().replace(/\s+/g, '-').slice(0, 60) || 'post';

  // recadrage « couvrir » : l'image remplit le cadre sans déformation, centrée (ou autour d'un point)
  M.recadrageCouvrant = (nw, nh, l, h, cx = 0.5, cy = 0.5, zoom = 1) => {
    const ri = nw / nh, rc = l / h;
    let fw = 1, fh = 1;
    if (ri > rc) fw = rc / ri; else fh = ri / rc;
    fw /= zoom; fh /= zoom;
    const x0 = Math.min(Math.max(cx - fw / 2, 0), 1 - fw), y0 = Math.min(Math.max(cy - fh / 2, 0), 1 - fh);
    return { x0, y0, x1: x0 + fw, y1: y0 + fh };
  };
  // zoom actuel d'un recadrage (1 = l'image remplit juste le cadre)
  M.zoomDe = (r, nw, nh, l, h) => {
    const base = M.recadrageCouvrant(nw, nh, l, h);
    return (base.x1 - base.x0) / Math.max(1e-6, r.x1 - r.x0);
  };
  // le cadre change de proportions : on garde le centre et l'échelle de l'image, en la laissant couvrir le cadre
  M.recadrageApresRedim = (r, nw, nh, l0, h0, l1, h1) => {
    const kx = (r.x1 - r.x0) * nw / l0;  // pixels de l'image par pixel du post
    let fw = kx * l1 / nw, fh = kx * h1 / nh;
    const m = Math.max(fw, fh);
    if (m > 1) { fw /= m; fh /= m; }
    const cx = (r.x0 + r.x1) / 2, cy = (r.y0 + r.y1) / 2;
    const x0 = Math.min(Math.max(cx - fw / 2, 0), 1 - fw), y0 = Math.min(Math.max(cy - fh / 2, 0), 1 - fh);
    return { x0, y0, x1: x0 + fw, y1: y0 + fh };
  };
})();
