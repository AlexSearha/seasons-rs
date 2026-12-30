"""Stockage : projets (un dossier et un projet.json chacun), réglages par défaut, validation des styles."""
import json
import os
import re
import threading
import unicodedata
from pathlib import Path

from fastapi import HTTPException

import polices
import taches
from config import env

DONNEES = Path(env("DONNEES", "/data")).resolve()
SOURCES = Path(env("SOURCES", "/sources")).resolve()
COPIES = DONNEES / "sources"
EXEMPLE_COUVERTURE = DONNEES / "couvertures" / "exemple.jpg"  # image d'exemple, gardée d'un extrait à l'autre
PROJETS = DONNEES / "projets"
FICHIER_REGLAGES = DONNEES / "reglages.json"
for d in (PROJETS, COPIES, EXEMPLE_COUVERTURE.parent):
    d.mkdir(parents=True, exist_ok=True)
polices.initialiser(DONNEES / "polices")

VERROU = threading.RLock()
LARGEUR, HAUTEUR = 1080, 1920


def dimensions(c: dict) -> tuple[int, int]:
    """Taille de la vidéo finale d'un extrait : 1080 x 1920 (9:16, Reels et Shorts) ou 1920 x 1080 (16:9, YouTube)."""
    return (1920, 1080) if c.get("format") == "16:9" else (LARGEUR, HAUTEUR)

STYLE_SOUS_TITRES = {
    "police": "montserrat", "poids": 800, "taille": 62, "couleur": "#ffffff",
    "contour": 5, "couleurContour": "#141414", "fond": False, "couleurFond": "#000000", "opaciteFond": 0.6,
    "majuscules": False, "y": 0.72,
}


# ---------------------------------------------------------------- validation des styles
def _couleur(v, defaut):
    v = str(v or "").strip()
    return v.lower() if re.fullmatch(r"#[0-9a-fA-F]{6}", v) else defaut


def _nombre(v, defaut, mini, maxi):
    try:
        return max(mini, min(maxi, float(v)))
    except (TypeError, ValueError):
        return defaut


def _police(d: dict, base: dict) -> tuple[str, int]:
    pid = d.get("police", base["police"])
    if not polices.valide(pid):
        pid = base["police"]
    try:
        poids = polices.poids_proche(pid, int(d.get("poids", base["poids"])))
    except (TypeError, ValueError):
        poids = polices.poids_proche(pid, base["poids"])
    return pid, poids


def style_sous_titres(d: dict | None, base: dict | None = None) -> dict:
    base = {**STYLE_SOUS_TITRES, **(base or {})}
    d = {**base, **(d or {})}
    pid, poids = _police(d, base)
    return {
        "police": pid, "poids": poids,
        "taille": round(_nombre(d["taille"], base["taille"], 30, 130)),
        "couleur": _couleur(d["couleur"], base["couleur"]),
        "contour": round(_nombre(d["contour"], base["contour"], 0, 14), 1),
        "couleurContour": _couleur(d["couleurContour"], base["couleurContour"]),
        "fond": bool(d["fond"]),
        "couleurFond": _couleur(d["couleurFond"], base["couleurFond"]),
        "opaciteFond": round(_nombre(d["opaciteFond"], base["opaciteFond"], 0.1, 1), 2),
        "majuscules": bool(d["majuscules"]),
        "y": round(_nombre(d["y"], base["y"], 0.04, 0.97), 4),
    }


# ---------------------------------------------------------------- réglages par défaut
def reglages() -> dict:
    try:
        r = json.loads(FICHIER_REGLAGES.read_text("utf-8"))
    except Exception:
        r = {}
    return {"sousTitres": style_sous_titres(r.get("sousTitres")), "exempleCouverture": r.get("exempleCouverture"),
            "contexteSeasons": str(r.get("contexteSeasons") or ""), "recettesEcran": r.get("recettesEcran") or [],
            "publicationPosts": r.get("publicationPosts") if isinstance(r.get("publicationPosts"), dict) else {}}


def enregistrer_reglage(cle: str, valeur) -> dict:
    with VERROU:
        r = reglages()
        r[cle] = valeur
        tmp = FICHIER_REGLAGES.with_suffix(".tmp")
        tmp.write_text(json.dumps(r, ensure_ascii=False, indent=1), "utf-8")
        tmp.replace(FICHIER_REGLAGES)
        return r


# ---------------------------------------------------------------- projets
def dossier(pid: str) -> Path:
    if not re.fullmatch(r"[a-z0-9-]{6,64}", pid or ""):
        raise HTTPException(404, "Projet inconnu")
    d = PROJETS / pid
    if not (d / "projet.json").exists():
        raise HTTPException(404, "Projet inconnu")
    return d


def lire(pid: str) -> dict:
    with VERROU:
        return _migrer(json.loads((dossier(pid) / "projet.json").read_text("utf-8")))


def nouvelle_couverture(texte: str, duree: float) -> dict:
    return {"texte": str(texte or "")[:120], "base": "video", "temps": round(duree * 0.25, 2), "image": None,
            "consignes": "", "propositions": [], "choisie": None, "statut": None, "message": None}


def _migrer(p: dict) -> dict:
    """Complète les projets créés par l'ancienne version (préparés par n8n)."""
    if p.get("etat") == "analyse":
        p["etat"], p["erreur"] = "erreur", "Projet lancé par l'ancienne version et jamais terminé : clique sur Relancer pour le terminer."
    p.setdefault("segments", [])
    p.setdefault("transcription", None)
    r = None
    for c in p.get("clips", []):
        if "sousTitres" not in c:
            r = r or reglages()
            c["sousTitres"] = style_sous_titres(r["sousTitres"])
        if "plans" not in c:  # cadrage unique des versions précédentes
            c["plans"] = [{"t": None, "cadrage": c.pop("cadrage", p.get("cadrage", "flou")), "x": float(c.pop("decalage", 0) or 0),
                           "y": 0.0, "zoom": 1.0}]
        if "publication" not in c:
            c["publication"] = {"reseaux": c.pop("reseaux", ["instagram", "youtube"]), "date": None, "statut": None, "message": None}
        cv = c.get("couverture") or {}
        if "propositions" not in cv:  # anciennes couvertures (texte posé par l'appli) : on garde le texte et l'image
            temps = cv.get("temps", (c["fin"] - c["debut"]) * 0.25)
            if "style" not in cv and "afficherTitre" in cv:  # format encore plus ancien : instant absolu
                temps = float(temps) - c["debut"]
            c["couverture"] = nouvelle_couverture(cv.get("texte") or cv.get("titre") or c["titre"], c["fin"] - c["debut"])
            c["couverture"].update(temps=round(max(0.0, min(c["fin"] - c["debut"] - 0.05, float(temps))), 2))
            if cv.get("fond") == "image" and cv.get("image"):
                c["couverture"].update(base="image", image=cv["image"])
    return p


def ecrire(p: dict) -> None:
    taches.verifier()  # une tâche annulée s'arrête à sa prochaine écriture, sans rien enregistrer
    with VERROU:
        f = PROJETS / p["id"] / "projet.json"
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(p, ensure_ascii=False, indent=1), "utf-8")
        tmp.replace(f)


def modifier_projet(pid: str, **champs) -> dict:
    with VERROU:
        p = lire(pid)
        p.update(champs)
        ecrire(p)
        return p


def trouver_clip(p: dict, n: int) -> dict:
    for c in p["clips"]:
        if c["n"] == n:
            return c
    raise HTTPException(404, "Extrait inconnu")


def modifier_clip(pid: str, n: int, **champs) -> dict:
    with VERROU:
        p = lire(pid)
        c = trouver_clip(p, n)
        for k, v in champs.items():
            if isinstance(v, dict) and isinstance(c.get(k), dict):
                c[k] = {**c[k], **v}
            else:
                c[k] = v
        ecrire(p)
        return c


def tous_les_projets() -> list[dict]:
    res = []
    for d in sorted(PROJETS.iterdir(), reverse=True):
        try:
            res.append(_migrer(json.loads((d / "projet.json").read_text("utf-8"))))
        except Exception:
            continue
    return res


def chemin_source(p: dict) -> Path:
    """Vidéo d'origine : dossier de MeTube monté sur /sources, sinon copie faite depuis MeTube.
    Pour un projet « écran », l'enregistrement envoyé depuis l'appli, rangé dans le dossier du projet."""
    if p.get("type") == "ecran":
        f = PROJETS / p["id"] / p["fichierEcran"]
        if not f.is_file():
            raise HTTPException(404, "Enregistrement introuvable")
        return f
    if p.get("origine") == "rushes":  # le montage fait dans le studio, à défaut les rushes assemblés
        for f in (PROJETS / p["id"] / "montage.mp4", PROJETS / p["id"] / "rushes" / "rushes.mp4"):
            if f.is_file():
                return f
        raise HTTPException(404, "Rushes pas encore préparés")
    if not p.get("fichier"):
        raise HTTPException(404, "Vidéo pas encore téléchargée")
    for racine in (SOURCES, COPIES):
        f = (racine / p["fichier"]).resolve()
        if racine in f.parents and f.is_file():
            return f
    raise HTTPException(404, f"Vidéo introuvable : {p['fichier']}")


def nom_fichier(t: str) -> str:
    t = unicodedata.normalize("NFD", str(t)).encode("ascii", "ignore").decode()
    t = re.sub(r"[^A-Za-z0-9 _.-]+", "", t).strip()
    return re.sub(r"\s+", " ", t)[:70] or "extrait"
