"""Posts : éditeur d'images pour les réseaux (carrousels, posts, stories), modèles à remplir et médias.

Un post (ou un modèle) est un document JSON : un format de page (1080×1350 pour un carrousel 4:5),
un nombre de slides posées côte à côte (panorama : un élément peut traverser plusieurs slides)
et une liste de calques (textes, images, formes) du fond vers le premier plan.
Le rendu est fait dans le navigateur (mêmes polices que le reste de l'appli) : le serveur garde
les documents, les médias, les images rendues, et envoie le tout à Postiz.
"""
import hashlib
import io
import json
import re
import secrets
import shutil
import threading
import time
from pathlib import Path

from fastapi import HTTPException
from PIL import Image, ImageOps

import polices
from stockage import DONNEES, PROJETS, VERROU, tous_les_projets

RACINE = DONNEES / "posts"
DOCS = RACINE / "docs"
MEDIAS = RACINE / "medias"
RENDUS = RACINE / "rendus"
MINIATURES = RACINE / "miniatures"
for _d in (DOCS, MEDIAS, RENDUS, MINIATURES):
    _d.mkdir(parents=True, exist_ok=True)

FORMATS = {"4:5": (1080, 1350), "1:1": (1080, 1080), "9:16": (1080, 1920), "16:9": (1920, 1080), "3:4": (1080, 1440)}
PAGES_MAXI = 20
CALQUES_MAXI = 500
TYPES = ("texte", "image", "forme")
ALIGNS = ("gauche", "centre", "droite", "justifie")
FORMES = ("rect", "ellipse", "ligne", "chemin")
TEXTURES = ("", "encre", "grain")
RE_ID = re.compile(r"[a-z0-9]{4,24}")
RE_COULEUR = re.compile(r"#[0-9a-fA-F]{6}")
RE_MEDIA = re.compile(r"/api/(medias/[0-9a-f]{20}\.(?:jpg|png|webp)|projets/[a-z0-9-]{6,64}/clips/\d{1,3}/couverture/propositions/[\w.-]{1,80})")
RE_CHEMIN = re.compile(r"[MLCQZ0-9.\s,-]{1,20000}")


# ---------------------------------------------------------------- petites validations
def _n(v, defaut, mini, maxi):
    try:
        x = float(v)
        if x != x:  # NaN
            return defaut
        return max(mini, min(maxi, x))
    except (TypeError, ValueError):
        return defaut


def _c(v, defaut):
    v = str(v or "").strip()
    return v.lower() if RE_COULEUR.fullmatch(v) else defaut


def _t(v, maxi):
    return str(v if v is not None else "")[:maxi]


def _b(v):
    return bool(v) and v not in ("0", "false")


def _police(v, defaut="inter"):
    return v if isinstance(v, str) and polices.valide(v) else defaut


def _poids(pid, v):
    try:
        return polices.poids_proche(pid, int(v))
    except (TypeError, ValueError):
        return polices.poids_proche(pid, 400)


def _dossier(v) -> str:
    return " ".join(str(v or "").replace("/", " ").split())[:60]


def nouvel_id() -> str:
    return secrets.token_hex(5)


def _ombre(v):
    if not isinstance(v, dict):
        return None
    return {"couleur": _c(v.get("couleur"), "#000000"), "opacite": _n(v.get("opacite"), 0.6, 0, 1),
            "flou": _n(v.get("flou"), 12, 0, 300), "dx": _n(v.get("dx"), 0, -500, 500), "dy": _n(v.get("dy"), 6, -500, 500)}


def _contour(v):
    if not isinstance(v, dict):
        return None
    return {"couleur": _c(v.get("couleur"), "#000000"), "epaisseur": _n(v.get("epaisseur"), 2, 0, 200)}


def _calque(v: dict, ids: set) -> dict | None:
    if not isinstance(v, dict) or v.get("type") not in TYPES:
        return None
    i = str(v.get("id") or "")
    if not RE_ID.fullmatch(i) or i in ids:
        i = nouvel_id()
    ids.add(i)
    t = v["type"]
    c = {"id": i, "type": t, "nom": _t(v.get("nom"), 80),
         "x": _n(v.get("x"), 0, -50000, 50000), "y": _n(v.get("y"), 0, -50000, 50000),
         "l": _n(v.get("l"), 100, 1, 50000), "h": _n(v.get("h"), 100, 1, 50000),
         "rotation": _n(v.get("rotation"), 0, -3600, 3600), "opacite": _n(v.get("opacite"), 1, 0, 1),
         "visible": v.get("visible", True) is not False, "verrou": _b(v.get("verrou")),
         "groupe": str(v["groupe"]) if isinstance(v.get("groupe"), str) and RE_ID.fullmatch(v["groupe"]) else None,
         "page": int(_n(v.get("page"), 0, 0, PAGES_MAXI - 1)) if v.get("page") is not None else None,
         "miroirH": _b(v.get("miroirH")), "miroirV": _b(v.get("miroirV")),
         "ombre": _ombre(v.get("ombre")), "zone": None}
    z = v.get("zone")
    if isinstance(z, dict):
        c["zone"] = {"libelle": _t(z.get("libelle"), 60) or c["nom"] or ("Photo" if t == "image" else "Texte"),
                     "aide": _t(z.get("aide"), 160)}
    if t == "texte":
        pid = _police(v.get("police"))
        a = v.get("accent") if isinstance(v.get("accent"), dict) else {}
        apid = a.get("police") if isinstance(a.get("police"), str) and polices.valide(a.get("police")) else None
        c.update(texte=_t(v.get("texte"), 8000), police=pid, poids=_poids(pid, v.get("poids", 400)),
                 taille=_n(v.get("taille"), 60, 2, 3000), interligne=_n(v.get("interligne"), 1.2, 0.5, 5),
                 espacement=_n(v.get("espacement"), 0, -100, 1000), couleur=_c(v.get("couleur"), "#ffffff"),
                 accent={"couleur": _c(a.get("couleur"), "#e0702f"), "police": apid,
                         "poids": _poids(apid or pid, a["poids"]) if a.get("poids") else None},
                 align=v.get("align") if v.get("align") in ALIGNS else "gauche",
                 vertical=v.get("vertical") if v.get("vertical") in ("haut", "milieu", "bas") else "haut",
                 majuscules=_b(v.get("majuscules")), hauteurFixe=_b(v.get("hauteurFixe")), ajuster=_b(v.get("ajuster")),
                 contour=_contour(v.get("contour")),
                 texture=v.get("texture") if v.get("texture") in TEXTURES else "",
                 intensite=_n(v.get("intensite"), 0.5, 0, 1))
    elif t == "image":
        media = str(v.get("media") or "")
        r = v.get("recadrage") if isinstance(v.get("recadrage"), dict) else {}
        f = v.get("filtres") if isinstance(v.get("filtres"), dict) else {}
        m = v.get("masque") if isinstance(v.get("masque"), dict) else {}
        masque = None
        if m.get("type") in ("rect", "ellipse", "chemin"):
            masque = {"type": m["type"], "rayon": _n(m.get("rayon"), 0, 0, 5000),
                      "d": _t(m.get("d"), 20000) if m["type"] == "chemin" and RE_CHEMIN.fullmatch(str(m.get("d") or "")) else ""}
            if masque["type"] == "chemin" and not masque["d"]:
                masque = None
        c.update(media=media if RE_MEDIA.fullmatch(media) else None,
                 recadrage={k: _n(r.get(k), d, -3, 4) for k, d in (("x0", 0), ("y0", 0), ("x1", 1), ("y1", 1))},
                 filtres={"sepia": _n(f.get("sepia"), 0, 0, 1), "gris": _n(f.get("gris"), 0, 0, 1),
                          "luminosite": _n(f.get("luminosite"), 0, -1, 1), "contraste": _n(f.get("contraste"), 0, -1, 1),
                          "saturation": _n(f.get("saturation"), 0, -1, 1), "flou": _n(f.get("flou"), 0, 0, 100)},
                 masque=masque, contour=_contour(v.get("contour")))
        if c["recadrage"]["x1"] - c["recadrage"]["x0"] < 0.001 or c["recadrage"]["y1"] - c["recadrage"]["y0"] < 0.001:
            c["recadrage"] = {"x0": 0, "y0": 0, "x1": 1, "y1": 1}
    else:
        forme = v.get("forme") if v.get("forme") in FORMES else "rect"
        d = _t(v.get("d"), 20000) if forme == "chemin" and RE_CHEMIN.fullmatch(str(v.get("d") or "")) else ""
        c.update(forme="rect" if forme == "chemin" and not d else forme, d=d,
                 remplissage=_c(v.get("remplissage"), None) if v.get("remplissage") else None,
                 contour=_contour(v.get("contour")), rayon=_n(v.get("rayon"), 0, 0, 5000))
    return c


def nettoyer(doc: dict, ancien: dict | None = None) -> dict:
    if not isinstance(doc, dict):
        raise HTTPException(422, "Document illisible")
    base = ancien or {}
    l, h = int(_n(doc.get("largeur", base.get("largeur")), 1080, 200, 4000)), int(_n(doc.get("hauteur", base.get("hauteur")), 1350, 200, 4000))
    ids: set = set()
    calques = [c for c in (_calque(x, ids) for x in (doc.get("calques") or [])[:CALQUES_MAXI]) if c]
    palette = [x.lower() for x in (doc.get("palette") or []) if isinstance(x, str) and RE_COULEUR.fullmatch(x)][:16]
    return {**base,
            "id": base.get("id") or doc.get("id"),
            "type": "modele" if doc.get("type", base.get("type")) == "modele" else "post",
            "nom": _t(doc.get("nom", base.get("nom")), 120).strip() or "Sans titre",
            "largeur": l, "hauteur": h, "pages": int(_n(doc.get("pages"), 1, 1, PAGES_MAXI)),
            "fond": _c(doc.get("fond"), "#0d0a09"), "palette": palette, "calques": calques,
            "dossier": _dossier(doc.get("dossier", base.get("dossier"))),
            "modeleId": base.get("modeleId"), "creeLe": base.get("creeLe") or time.time(),
            "modifieLe": time.time(), "revision": int(base.get("revision") or 0) + 1}


# ---------------------------------------------------------------- documents
def _fichier(did: str) -> Path:
    if not RE_ID.fullmatch(str(did or "")):
        raise HTTPException(404, "Post inconnu")
    return DOCS / f"{did}.json"


def lire(did: str) -> dict:
    f = _fichier(did)
    if not f.exists():
        raise HTTPException(404, "Post inconnu")
    with VERROU:
        return json.loads(f.read_text("utf-8"))


def ecrire(doc: dict) -> dict:
    f = _fichier(doc["id"])
    with VERROU:
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False), "utf-8")
        tmp.replace(f)
    return doc


def tous() -> list[dict]:
    res = []
    for f in DOCS.glob("*.json"):
        try:
            res.append(json.loads(f.read_text("utf-8")))
        except Exception:
            continue
    return sorted(res, key=lambda d: -float(d.get("modifieLe") or 0))


def resume(d: dict) -> dict:
    pub = d.get("publication") or {}
    return {"id": d["id"], "type": d["type"], "nom": d["nom"], "largeur": d["largeur"], "hauteur": d["hauteur"],
            "pages": d["pages"], "modifieLe": d.get("modifieLe"), "creeLe": d.get("creeLe"), "modeleId": d.get("modeleId"),
            "dossier": d.get("dossier") or "",
            "zones": sum(1 for c in d.get("calques", []) if c.get("zone")),
            "miniature": (MINIATURES / f"{d['id']}.jpg").exists(), "revision": d.get("revision"),
            "publication": {k: pub.get(k) for k in ("statut", "message", "mode", "date", "envoyeLe")} if pub else None}


def creer(nom: str, type_: str, format_: str, pages: int, dossier: str = "") -> dict:
    l, h = FORMATS.get(format_, FORMATS["4:5"])
    doc = nettoyer({"nom": nom or "Nouveau post", "type": type_, "largeur": l, "hauteur": h, "pages": pages, "calques": [],
                    "dossier": dossier})
    doc["id"] = nouvel_id()
    doc["revision"] = 1
    return ecrire(doc)


def enregistrer(did: str, corps: dict) -> dict:
    with VERROU:
        ancien = lire(did)
        rev = corps.get("revision")
        if rev is not None and int(rev) != int(ancien.get("revision") or 0):
            raise HTTPException(409, "Ce post a été modifié ailleurs (sur un autre appareil). Recharge la page pour récupérer la dernière version.")
        doc = nettoyer(corps, ancien)
        return ecrire(doc)


def copier(did: str, type_: str | None = None, nom: str | None = None, dossier: str | None = None) -> dict:
    src = lire(did)
    doc = json.loads(json.dumps(src))
    doc.pop("publication", None)
    doc.pop("textesIA", None)
    doc["id"] = nouvel_id()
    doc["type"] = type_ if type_ in ("post", "modele") else src["type"]
    doc["nom"] = (nom or (src["nom"] if doc["type"] != src["type"] else src["nom"] + " (copie)"))[:120]
    doc["modeleId"] = src["id"] if src["type"] == "modele" and doc["type"] == "post" else src.get("modeleId")
    if dossier is not None:
        doc["dossier"] = _dossier(dossier)
    doc["creeLe"] = doc["modifieLe"] = time.time()
    doc["revision"] = 1
    if (MINIATURES / f"{did}.jpg").exists():
        shutil.copyfile(MINIATURES / f"{did}.jpg", MINIATURES / f"{doc['id']}.jpg")
    return ecrire(doc)


def supprimer(did: str) -> None:
    f = _fichier(did)
    f.unlink(missing_ok=True)
    (MINIATURES / f"{did}.jpg").unlink(missing_ok=True)
    shutil.rmtree(RENDUS / did, ignore_errors=True)


def modifier(did: str, **champs) -> dict:
    with VERROU:
        d = lire(did)
        for k, v in champs.items():
            if isinstance(v, dict) and isinstance(d.get(k), dict):
                d[k] = {**d[k], **v}
            else:
                d[k] = v
        return ecrire(d)


# ---------------------------------------------------------------- déclinaison dans un autre format
def _recadrage_couvrant(r: dict, l0: float, h0: float, l1: float, h1: float) -> dict:
    """Garde le centre et l'échelle du recadrage d'une image pleine page quand le cadre change de proportions."""
    cx, cy = (r["x0"] + r["x1"]) / 2, (r["y0"] + r["y1"]) / 2
    sw, sh = r["x1"] - r["x0"], r["y1"] - r["y0"]
    # largeur et hauteur relatives du recadrage pour le nouveau cadre, à « zoom » constant
    nw, nh = sw / l0 * l1, sh / h0 * h1
    m = max(nw, nh, 1e-6)
    if m > 1:  # le nouveau cadre demande plus que l'image : on zoome juste assez
        nw, nh = nw / m, nh / m
    x0 = min(max(cx - nw / 2, 0), 1 - nw)
    y0 = min(max(cy - nh / 2, 0), 1 - nh)
    return {"x0": round(x0, 5), "y0": round(y0, 5), "x1": round(x0 + nw, 5), "y1": round(y0 + nh, 5)}


def decliner(did: str, format_: str) -> dict:
    if format_ not in FORMATS:
        raise HTTPException(422, "Format inconnu")
    src = lire(did)
    W, H = src["largeur"], src["hauteur"]
    W2, H2 = FORMATS[format_]
    if (W2, H2) == (W, H):
        raise HTTPException(422, "Le post est déjà dans ce format")
    s = min(W2 / W, H2 / H)
    doc = copier(did, nom=f"{src['nom']} ({format_})")
    doc["largeur"], doc["hauteur"] = W2, H2
    for c in doc["calques"]:
        cx, cy = c["x"] + c["l"] / 2, c["y"] + c["h"] / 2
        p = max(0, min(doc["pages"] - 1, int(cx // W)))
        plein = (c["x"] <= p * W + W * 0.03 and c["x"] + c["l"] >= (p + 1) * W - W * 0.03
                 and c["y"] <= H * 0.03 and c["y"] + c["h"] >= H * 0.97 and abs(c.get("rotation") or 0) < 0.5)
        if plein:  # fond ou image pleine page : il remplit la nouvelle page
            l0, h0 = c["l"], c["h"]
            c["x"], c["y"], c["l"], c["h"] = p * W2 + (c["x"] - p * W) * W2 / W, c["y"] * H2 / H, l0 * W2 / W, h0 * H2 / H
            if c["type"] == "image":
                c["recadrage"] = _recadrage_couvrant(c["recadrage"], l0, h0, c["l"], c["h"])
            continue
        nl, nh = c["l"] * s, c["h"] * s
        ncx = cx * W2 / W
        ncy = cy * H2 / H
        c["x"], c["y"], c["l"], c["h"] = ncx - nl / 2, ncy - nh / 2, nl, nh
        if c["type"] == "texte":
            c["taille"] *= s
            c["espacement"] *= s
            if c.get("contour"):
                c["contour"]["epaisseur"] *= s
        if c.get("ombre"):
            for k in ("flou", "dx", "dy"):
                c["ombre"][k] *= s
    for c in doc["calques"]:
        for k in ("x", "y", "l", "h"):
            c[k] = round(c[k], 2)
    (MINIATURES / f"{doc['id']}.jpg").unlink(missing_ok=True)
    return ecrire(doc)


# ---------------------------------------------------------------- médias
FICHIER_INDEX = MEDIAS / "index.json"


def _index() -> list[dict]:
    try:
        return json.loads(FICHIER_INDEX.read_text("utf-8"))
    except Exception:
        return []


def _ecrire_index(ix: list[dict]) -> None:
    tmp = FICHIER_INDEX.with_suffix(".tmp")
    tmp.write_text(json.dumps(ix, ensure_ascii=False), "utf-8")
    tmp.replace(FICHIER_INDEX)


def ajouter_media(octets: bytes, nom: str, origine: str = "import") -> dict:
    """Garde une image (JPEG, PNG, WebP, ou tout format lisible converti en PNG). Les doublons sont reconnus."""
    try:
        im = Image.open(io.BytesIO(octets))
        im.load()
    except Exception:
        raise HTTPException(422, "Ce fichier n'est pas une image lisible (JPEG, PNG, WebP, HEIC non pris en charge).")
    fmt = (im.format or "").upper()
    tourne = im.getexif().get(0x0112, 1) not in (0, 1)
    im = ImageOps.exif_transpose(im)
    trop = max(im.size) > 6000
    if fmt in ("JPEG", "PNG", "WEBP") and not tourne and not trop:
        ext = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}[fmt]
        donnees = octets
    else:
        if trop:
            im.thumbnail((6000, 6000))
        alpha = im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info)
        b = io.BytesIO()
        if alpha:
            im.convert("RGBA").save(b, "PNG")
            ext = "png"
        else:
            im.convert("RGB").save(b, "JPEG", quality=93)
            ext = "jpg"
        donnees = b.getvalue()
    empreinte = hashlib.sha256(donnees).hexdigest()[:20]
    fichier = f"{empreinte}.{ext}"
    with VERROU:
        (MEDIAS / fichier).write_bytes(donnees)
        ix = [m for m in _index() if m["fichier"] != fichier]
        m = {"fichier": fichier, "nom": _t(nom, 120) or fichier, "l": im.size[0], "h": im.size[1],
             "ajouteLe": time.time(), "origine": origine}
        ix.insert(0, m)
        _ecrire_index(ix[:3000])
    return {**m, "url": f"/api/medias/{fichier}"}


def medias() -> dict:
    perso = [{**m, "url": f"/api/medias/{m['fichier']}"} for m in _index() if (MEDIAS / m["fichier"]).exists()]
    clips = []
    for p in tous_les_projets():
        for c in p.get("clips", []):
            for prop in (c.get("couverture") or {}).get("propositions", [])[:6]:
                f = PROJETS / p["id"] / "couvertures" / prop["fichier"]
                if f.exists():
                    clips.append({"nom": f"{c.get('titre') or p['titre']}", "url":
                                  f"/api/projets/{p['id']}/clips/{c['n']}/couverture/propositions/{prop['fichier']}",
                                  "ajouteLe": prop.get("creeLe")})
    clips.sort(key=lambda m: -float(m.get("ajouteLe") or 0))
    return {"medias": perso, "clips": clips[:120]}


def fichier_media(nom: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{20}\.(jpg|png|webp)", nom or ""):
        raise HTTPException(404)
    f = MEDIAS / nom
    if not f.exists():
        raise HTTPException(404)
    return f


def supprimer_media(nom: str) -> None:
    fichier_media(nom)
    url = f"/api/medias/{nom}"
    utilise = [d["nom"] for d in tous() if any(c.get("media") == url for c in d.get("calques", []))]
    if utilise:
        raise HTTPException(409, "Image utilisée dans : " + ", ".join(utilise[:5]))
    with VERROU:
        (MEDIAS / nom).unlink(missing_ok=True)
        _ecrire_index([m for m in _index() if m["fichier"] != nom])


# ---------------------------------------------------------------- images rendues (pour Postiz) et miniatures
def dossier_rendus(did: str) -> Path:
    _fichier(did)
    d = RENDUS / did
    d.mkdir(exist_ok=True)
    return d


def verifier_jpeg(octets: bytes, maxi=(8000, 8000)) -> tuple[int, int]:
    try:
        im = Image.open(io.BytesIO(octets))
        if im.format not in ("JPEG", "PNG"):
            raise ValueError
        if im.size[0] > maxi[0] or im.size[1] > maxi[1]:
            raise ValueError
        return im.size
    except Exception:
        raise HTTPException(422, "Image rendue illisible")


def textes_des_pages(doc: dict) -> list[str]:
    """Le texte visible sur chaque slide (dans l'ordre de lecture), sans le balisage des mots mis en avant."""
    W = doc["largeur"]
    pages = [[] for _ in range(doc["pages"])]
    for c in doc["calques"]:
        if c["type"] != "texte" or not c.get("visible", True) or not c.get("texte", "").strip():
            continue
        p = c["page"] if c.get("page") is not None else max(0, min(doc["pages"] - 1, int((c["x"] + c["l"] / 2) // W)))
        pages[min(p, doc["pages"] - 1)].append((c["y"], c["x"], c["texte"].replace("*", "").strip()))
    return [" ".join(" ".join(t.split()) for _, _, t in sorted(p)) for p in pages]


VERROU_PUBLI = threading.Lock()


def ranger(did: str, nom: str | None, dossier: str | None) -> dict:
    """Renommer ou changer de dossier depuis la liste (la révision avance : un éditeur ouvert ailleurs le saura)."""
    with VERROU:
        d = lire(did)
        if nom is not None and nom.strip():
            d["nom"] = nom.strip()[:120]
        if dossier is not None:
            d["dossier"] = _dossier(dossier)
        d["revision"] = int(d.get("revision") or 0) + 1
        d["modifieLe"] = time.time()
        return ecrire(d)
