"""Stickers : GIF transparents de GIPHY (recherche dans l'appli) ou GIF / PNG importés, posés sur la vidéo.

GIPHY demande une clé (gratuite, « beta » : 100 appels par heure) et la mention « Powered by GIPHY » là où la
recherche est affichée. Les résultats sont gardés 10 minutes pour économiser les appels.
"""
import hashlib
import io
import json
import threading
import time
import urllib.parse
import urllib.request

from fastapi import HTTPException
from PIL import Image

import rendu
from config import env

CLE = env("GIPHY_CLE", "").strip()
API = env("GIPHY_URL", "https://api.giphy.com").rstrip("/")
TAILLE_MAXI = 12 * 1024 * 1024
_CACHE: dict = {}
_VERROU = threading.Lock()


def _appel(chemin: str, params: dict) -> dict:
    if not CLE:
        raise HTTPException(422, "Pas de clé GIPHY : crée-en une gratuite sur developers.giphy.com et mets-la dans "
                                 "ATELIER_GIPHY_CLE (fichier .env de la stack). Tu peux aussi importer tes propres GIF ou PNG.")
    url = f"{API}{chemin}?" + urllib.parse.urlencode({**params, "api_key": CLE})
    cle = url
    with _VERROU:
        x = _CACHE.get(cle)
        if x and time.time() - x[0] < 600:
            return x[1]
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Seasons-Atelier"}), timeout=20) as r:
            rep = json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise HTTPException(429, "GIPHY : trop de recherches cette heure-ci (100 par heure avec une clé gratuite). Réessaie plus tard.")
        if e.code in (401, 403):
            raise HTTPException(502, "GIPHY refuse la clé : vérifie ATELIER_GIPHY_CLE.")
        raise HTTPException(502, f"GIPHY ne répond pas correctement ({e.code}).")
    except (urllib.error.URLError, TimeoutError, ValueError):
        raise HTTPException(502, "GIPHY injoignable pour le moment.")
    with _VERROU:
        if len(_CACHE) > 300:
            _CACHE.clear()
        _CACHE[cle] = (time.time(), rep)
    return rep


def rechercher(q: str, decalage: int) -> dict:
    q = " ".join(str(q or "").split())[:50]
    params = {"limit": 24, "offset": max(0, min(4999, int(decalage))), "rating": "pg-13"}
    rep = _appel("/v1/stickers/search", {**params, "q": q, "lang": "fr"}) if q else _appel("/v1/stickers/trending", params)
    res = []
    for g in rep.get("data") or []:
        im = g.get("images") or {}
        ap = im.get("fixed_width") or im.get("fixed_width_downsampled") or im.get("original") or {}
        if not ap.get("url") or not g.get("id"):
            continue
        res.append({"id": str(g["id"]), "titre": str(g.get("title") or "")[:80], "apercu": ap["url"],
                    "l": int(ap.get("width") or 200), "h": int(ap.get("height") or 200)})
    pag = rep.get("pagination") or {}
    return {"resultats": res, "suite": int(pag.get("offset", 0)) + int(pag.get("count", len(res))),
            "total": int(pag.get("total_count", len(res)))}


def _garder(pid: str, octets: bytes, titre: str) -> dict:
    if len(octets) > TAILLE_MAXI:
        raise HTTPException(422, "Image trop lourde (12 Mo au plus)")
    try:
        im = Image.open(io.BytesIO(octets))
        im.load()
    except Exception:
        raise HTTPException(422, "Ce fichier n'est pas une image GIF ou PNG lisible")
    fmt = (im.format or "").upper()
    if fmt == "GIF":
        ext, donnees = "gif", octets
    elif fmt == "PNG" and not getattr(im, "is_animated", False):
        ext, donnees = "png", octets
    else:  # WebP, JPEG… : converti en PNG (image fixe)
        b = io.BytesIO()
        im.convert("RGBA").save(b, "PNG")
        ext, donnees = "png", b.getvalue()
    nom = f"{hashlib.sha256(donnees).hexdigest()[:20]}.{ext}"
    f = rendu.dossier_stickers(pid) / nom
    if not f.exists():
        f.write_bytes(donnees)
    l, h = im.size
    return {"fichier": nom, "titre": titre[:80], "ratio": round(h / max(1, l), 4), "anime": bool(getattr(im, "is_animated", False))}


def depuis_giphy(pid: str, gid: str) -> dict:
    gid = "".join(ch for ch in str(gid) if ch.isalnum())[:40]
    if not gid:
        raise HTTPException(422, "Sticker inconnu")
    g = (_appel(f"/v1/gifs/{gid}", {}).get("data") or {})
    im = g.get("images") or {}
    choix = None
    for nom in ("original", "downsized_large", "downsized_medium", "fixed_width"):
        x = im.get(nom) or {}
        if x.get("url") and int(x.get("size") or 0) <= TAILLE_MAXI:
            choix = x["url"]
            break
    if not choix:
        raise HTTPException(422, "Ce sticker est trop lourd")
    try:
        with urllib.request.urlopen(urllib.request.Request(choix, headers={"User-Agent": "Seasons-Atelier"}), timeout=30) as r:
            octets = r.read(TAILLE_MAXI + 1)
    except (urllib.error.URLError, TimeoutError):
        raise HTTPException(502, "Téléchargement du sticker impossible pour le moment")
    return _garder(pid, octets, str(g.get("title") or "Sticker GIPHY"))


def importer(pid: str, octets: bytes, nom: str) -> dict:
    return _garder(pid, octets, nom.rsplit(".", 1)[0] or "Sticker")
