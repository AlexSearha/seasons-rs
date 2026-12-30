"""Seasons Atelier : extraits verticaux (Shorts / Reels) à partir d'une vidéo YouTube.

Lien YouTube → MeTube télécharge → Whisper transcrit → Gemini nettoie, traduit et propose des passages
→ relecture dans la page d'édition (sous-titres, style, cadrage) → vidéo 9:16 → couverture → brouillon Postiz daté.
"""
import base64
import hashlib
import hmac
import json
import os
import queue
import re
import asyncio
import secrets
import shutil
import threading
import time
import urllib.parse
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse

import numpy as np

from config import env
import analyse
import couverture
import ecran
import recettes
import scenes
import icones
import textes
import polices
import posts
import posts_import
import posts_publication
import passages
import stickers
import studio
import taches
import publication
import rendu
import services
from stockage import (COPIES, DONNEES, EXEMPLE_COUVERTURE, PROJETS, VERROU, chemin_source, dossier, ecrire, enregistrer_reglage, lire,
                      modifier_clip, modifier_projet, nom_fichier, nouvelle_couverture, reglages, style_sous_titres, tous_les_projets,
                      trouver_clip)

STATIQUE = Path(__file__).parent / "static"
UTILISATEUR = env("UTILISATEUR", "")
MOT_DE_PASSE = env("MOT_DE_PASSE", "")
URL_PUBLIQUE = analyse.URL_PUBLIQUE
DUREE_SESSION = 30 * 86400
COOKIE = "atelier_session"

from contextlib import asynccontextmanager


@asynccontextmanager
async def cycle_de_vie(_app):
    demarrage()
    yield


app = FastAPI(title="Seasons Atelier", docs_url=None, redoc_url=None, openapi_url=None, lifespan=cycle_de_vie)


# ---------------------------------------------------------------- connexion
def _secret() -> bytes:
    f = DONNEES / ".secret"
    if not f.exists():
        f.write_text(secrets.token_hex(32))
        f.chmod(0o600)
    return f.read_text().strip().encode()


SECRET = _secret()
EMPREINTE_MDP = hashlib.sha256(f"{UTILISATEUR}:{MOT_DE_PASSE}".encode()).hexdigest()[:16]
ECHECS: dict[str, list[float]] = {}


def _jeton(expire: int) -> str:
    msg = f"{expire}:{EMPREINTE_MDP}"
    sig = hmac.new(SECRET, msg.encode(), hashlib.sha256).hexdigest()
    return f"{expire}.{sig}"


def _jeton_valide(j: str | None) -> bool:
    try:
        expire, sig = str(j).split(".", 1)
        return int(expire) > time.time() and hmac.compare_digest(sig, _jeton(int(expire)).split(".", 1)[1])
    except Exception:
        return False


def _identifiants_ok(u: str, p: str) -> bool:
    return bool(UTILISATEUR and MOT_DE_PASSE) and secrets.compare_digest(u.encode(), UTILISATEUR.encode()) \
        and secrets.compare_digest(p.encode(), MOT_DE_PASSE.encode())


def _basic_ok(entete: str) -> bool:
    if not entete.lower().startswith("basic "):
        return False
    try:
        u, _, p = base64.b64decode(entete[6:]).decode().partition(":")
        return _identifiants_ok(u, p)
    except Exception:
        return False


PUBLIC = {"/connexion", "/sante", "/favicon.ico", "/apple-touch-icon.png", "/static/style.css", "/static/favicon.svg"}


@app.middleware("http")
async def authentification(request: Request, call_next):
    chemin = request.url.path
    if chemin in PUBLIC:
        return await call_next(request)
    if not UTILISATEUR or not MOT_DE_PASSE:
        return Response("ATELIER_UTILISATEUR et ATELIER_MOT_DE_PASSE doivent être définis.", 500)
    connecte = _jeton_valide(request.cookies.get(COOKIE)) or _basic_ok(request.headers.get("authorization", ""))
    if not connecte:
        if chemin.startswith(("/api/", "/polices/")):
            return JSONResponse({"erreur": "Connexion requise"}, 401)
        return RedirectResponse("/connexion?suite=" + urllib.parse.quote(chemin), 303)
    if request.method not in ("GET", "HEAD"):  # refuse les requêtes venant d'un autre site
        origine = request.headers.get("origin")
        if origine and urllib.parse.urlparse(origine).netloc != request.headers.get("host"):
            return JSONResponse({"erreur": "Origine refusée"}, 403)
    return await call_next(request)


@app.get("/connexion", response_class=HTMLResponse)
def page_connexion():
    return HTMLResponse((STATIQUE / "connexion.html").read_text("utf-8"))


@app.post("/connexion")
async def se_connecter(request: Request):
    ip = request.client.host if request.client else "?"
    recents = [t for t in ECHECS.get(ip, []) if t > time.time() - 600]
    champs = urllib.parse.parse_qs((await request.body()).decode("utf-8", "replace"))
    suite = champs.get("suite", ["/"])[0]
    if not suite.startswith("/") or suite.startswith("//"):
        suite = "/"
    if len(recents) >= 6:
        return RedirectResponse("/connexion?erreur=attente&suite=" + urllib.parse.quote(suite), 303)
    if not _identifiants_ok(champs.get("utilisateur", [""])[0], champs.get("mot_de_passe", [""])[0]):
        ECHECS[ip] = recents + [time.time()]
        return RedirectResponse("/connexion?erreur=1&suite=" + urllib.parse.quote(suite), 303)
    ECHECS.pop(ip, None)
    rep = RedirectResponse(suite, 303)
    garder = "rester" in champs
    rep.set_cookie(COOKIE, _jeton(int(time.time()) + DUREE_SESSION), max_age=DUREE_SESSION if garder else None,
                   httponly=True, samesite="lax", secure=request.url.scheme == "https", path="/")
    return rep


@app.post("/deconnexion")
def se_deconnecter():
    rep = RedirectResponse("/connexion", 303)
    rep.delete_cookie(COOKIE, path="/")
    return rep


# ---------------------------------------------------------------- rendu des vidéos (une à la fois)
FILE_RENDU: "queue.Queue[tuple[str, int]]" = queue.Queue()


def cle_rendu(pid: str, n: int) -> str:
    return f"rendu:{pid}:{n}"


def ouvrier_rendu() -> None:
    while True:
        pid, n = FILE_RENDU.get()
        try:
            if trouver_clip(lire(pid), n).get("statut") != "en_file":
                continue  # annulé pendant qu'il attendait, ou supprimé
        except Exception:
            continue
        with taches.tache(cle_rendu(pid, n)):
            erreur = None
            try:
                modifier_clip(pid, n, statut="rendu", progression=0, erreur=None, annule=False)
                (ecran.rendre if lire(pid).get("type") == "ecran" else rendu.rendre)(pid, n)
                modifier_clip(pid, n, statut="pret", progression=1, message="Vidéo prête.", renduLe=time.time())
            except Exception as e:
                erreur = e
            annule = taches.annulee()
        if annule or erreur is None:
            continue  # annulé : la route d'annulation a déjà remis l'extrait en état
        try:
            detail = str(erreur.detail) if isinstance(erreur, HTTPException) else str(erreur)[-800:]
            modifier_clip(pid, n, statut="erreur", erreur=detail)
        except Exception:
            pass


def demarrage():
    taches.installer()  # avant tout ouvrier : leurs programmes (ffmpeg…) deviennent annulables
    for p in tous_les_projets():  # rendus interrompus par un redémarrage : on les relance
        for c in p.get("clips", []):
            if c.get("statut") in ("en_file", "rendu"):
                FILE_RENDU.put((p["id"], c["n"]))
            if (c.get("publication") or {}).get("statut") == "envoi":
                modifier_clip(p["id"], c["n"], publication={"statut": "erreur", "message": "Envoi interrompu, relance-le."})
            if (c.get("couverture") or {}).get("statut") == "generation":
                modifier_clip(p["id"], c["n"], couverture={"statut": "erreur", "message": "Génération interrompue, relance-la."})
    for d in posts.tous():
        if (d.get("publication") or {}).get("statut") == "envoi":
            posts.modifier(d["id"], publication={"statut": "erreur", "message": "Envoi interrompu, relance-le."})
    threading.Thread(target=ouvrier_rendu, daemon=True).start()
    analyse.demarrer()
    ecran.demarrer()
    r = reglages()
    threading.Thread(target=polices.precharger, args=([(r["sousTitres"]["police"], r["sousTitres"]["poids"])],),
                     daemon=True).start()


# ---------------------------------------------------------------- pages
def _page(nom: str) -> HTMLResponse:
    return HTMLResponse((STATIQUE / nom).read_text("utf-8"), headers={"Cache-Control": "no-cache"})


@app.get("/", response_class=HTMLResponse)
def accueil():
    return _page("accueil.html")


@app.get("/projet/{pid}", response_class=HTMLResponse)
def page_projet(pid: str):
    dossier(pid)
    p = lire(pid)
    if p.get("type") == "ecran":
        return _page("ecran.html")
    if p.get("origine") == "rushes" and not p.get("montage"):  # pas encore de montage : le studio
        return RedirectResponse(f"/projet/{pid}/studio", 303)
    return _page("editeur.html")


@app.get("/projet/{pid}/studio", response_class=HTMLResponse)
def page_studio(pid: str):
    if lire(pid).get("origine") != "rushes":
        raise HTTPException(404)
    return _page("studio.html")


@app.get("/static/{nom}")
def statique(nom: str):
    f = (STATIQUE / nom).resolve()
    if f.parent != STATIQUE.resolve() or not f.is_file():
        raise HTTPException(404)
    types = {".js": "text/javascript", ".css": "text/css", ".html": "text/html", ".svg": "image/svg+xml"}
    return FileResponse(f, media_type=types.get(f.suffix, "application/octet-stream"), headers={"Cache-Control": "no-cache"})


@app.get("/favicon.ico")
def favicon():
    return Response(icones.FAVICON_ICO, media_type="image/x-icon", headers={"Cache-Control": "max-age=604800"})


@app.get("/apple-touch-icon.png")
def icone_apple():
    return Response(icones.ICONE_APPLE, media_type="image/png", headers={"Cache-Control": "max-age=604800"})


@app.get("/sante")
def sante():
    return {"ok": True}


# ---------------------------------------------------------------- polices et réglages
@app.get("/api/polices")
def liste_polices():
    return polices.liste()


@app.get("/polices/{nom}")
def fichier_police(nom: str):
    m = re.fullmatch(r"([a-z]+)-(\d{3})\.ttf", nom)
    if not m or not polices.valide(m.group(1)):
        raise HTTPException(404)
    try:
        f = polices.fichier(m.group(1), int(m.group(2)))
    except Exception as e:
        raise HTTPException(502, f"Police indisponible : {e}")
    return FileResponse(f, media_type="font/ttf", headers={"Cache-Control": "public, max-age=31536000"})


@app.get("/api/polices/{pid}/{poids}")
def metriques_police(pid: str, poids: int):
    if not polices.valide(pid):
        raise HTTPException(404)
    return {"ratio": polices.ratio_ligne(pid, poids)}


@app.get("/api/reglages")
def voir_reglages():
    return {**reglages(), "exempleCouverture": EXEMPLE_COUVERTURE.exists(), "services": services.etat(),
            "iaImage": bool(services.GEMINI_IMAGE_CLE), "version": env("VERSION", "dev")}


@app.put("/api/reglages/{cle}")
def modifier_reglages(cle: str, corps: dict = Body(...)):
    if cle == "sous-titres":
        return enregistrer_reglage("sousTitres", style_sous_titres(corps))
    if cle == "contexte":
        return enregistrer_reglage("contexteSeasons", str(corps.get("texte") or "")[:4000])
    if cle == "publication-posts":
        o = posts_publication.nettoyer_options({**corps, "mode": "draft"}, {"pages": 1}) if corps.get("comptes") else {"comptes": [], "reglages": {}}
        return enregistrer_reglage("publicationPosts", {"comptes": o["comptes"], "reglages": o["reglages"],
                                                        "liensCourts": o.get("liensCourts", False)})
    raise HTTPException(404)


# ---------------------------------------------------------------- projets
@app.get("/api/projets")
def liste_projets():
    res = []
    for p in tous_les_projets():
        cl = p.get("clips", [])
        res.append({"id": p["id"], "titre": p["titre"], "creeLe": p["creeLe"], "etat": p.get("etat"),
                    "etape": analyse.ETAPES.get(p.get("etat")), "avancement": p.get("avancement"), "erreur": p.get("erreur"),
                    "type": p["type"], "lien": p.get("lien"), "clips": len(cl), "origine": p.get("origine"),
                    "analyseEcran": (p.get("analyseEcran") or {}).get("statut"),
                    "vueEcran": ((cl[0].get("ecran") or {}).get("vue") if cl and p["type"] == "ecran" else None),
                    "prets": sum(c["statut"] == "pret" for c in cl), "aRelire": sum(c["statut"] == "a_relire" for c in cl),
                    "envoyes": sum((c.get("publication") or {}).get("statut") == "envoye" for c in cl)})
    return res


@app.post("/api/projets")
def creer_projet(corps: dict = Body(...)):
    lien = str(corps.get("lien") or "").strip()
    id_video = services.id_youtube(lien)
    if not id_video:
        raise HTTPException(422, "Lien YouTube non reconnu")
    pid = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)
    (PROJETS / pid).mkdir()
    p = {
        "id": pid, "creeLe": time.time(), "titre": lien, "lien": f"https://www.youtube.com/watch?v={id_video}",
        "idVideo": id_video, "langue": "en" if corps.get("langue") == "en" else "fr",
        "type": "musique" if corps.get("type") == "musique" else "parole",
        "cadrage": "centre" if corps.get("cadrage") == "centre" else "flou",
        "nombre": max(1, min(10, int(corps.get("nombre") or 5))),
        "dureeMorceau": max(10, min(90, int(corps.get("dureeMorceau") or 30))),
        "etat": "attente", "segments": [], "transcription": None, "clips": [],
    }
    p["titre"] = p["lien"]
    ecrire(p)
    analyse.lancer(pid)
    return {"id": pid}


@app.post("/api/projets/{pid}/annuler")
def annuler_preparation(pid: str):
    """Arrête la préparation d'un projet (téléchargement, transcription, rushes, montage…), en file ou en cours."""
    p = lire(pid)
    if p.get("etat") not in analyse.ETAPES_ANNULABLES:
        raise HTTPException(409, "Rien n'est en cours sur ce projet")
    analyse.annuler(pid)
    return {"ok": True, "enCours": False}


@app.post("/api/projets/{pid}/clips/{n}/annuler")
def annuler_rendu(pid: str, n: int):
    """Arrête la création d'une vidéo (en file ou en cours) ; l'extrait et ses réglages restent intacts."""
    with VERROU:
        c = trouver_clip(lire(pid), n)
        if c.get("statut") not in ("en_file", "rendu"):
            raise HTTPException(409, "Cette vidéo n'est pas en cours de création")
        taches.annuler(cle_rendu(pid, n))
        return modifier_clip(pid, n, statut="a_relire", progression=0, erreur=None, message="Création annulée.", annule=True)


@app.post("/api/projets/{pid}/ecran/annuler")
def annuler_analyse_ecran(pid: str):
    """Arrête l'analyse d'un enregistrement d'écran ; « Relancer l'analyse » la reprend."""
    with VERROU:
        p = _projet_ecran(pid)
        if (p.get("analyseEcran") or {}).get("statut") not in ("attente", "analyse"):
            raise HTTPException(409, "Aucune analyse en cours")
        taches.annuler(ecran.cle(pid))
        p["analyseEcran"].update(statut="erreur", message="Analyse annulée.", progression=0)
        ecrire(p)
    return p["analyseEcran"]


@app.post("/api/projets/{pid}/relancer")
def relancer(pid: str):
    p = lire(pid)
    if p.get("etat") != "erreur":
        raise HTTPException(409, "Ce projet n'est pas en erreur")
    analyse.lancer(pid)
    return {"ok": True}


@app.get("/api/projets/{pid}")
def voir_projet(pid: str):
    p = lire(pid)
    p.pop("segments", None)
    p.pop("transcription", None)
    p.pop("transcriptionPartielle", None)
    p["etape"] = analyse.ETAPES.get(p.get("etat"))
    p["services"] = {**services.etat(), "giphy": bool(stickers.CLE)}
    return p


@app.delete("/api/projets/{pid}")
def supprimer_projet(pid: str):
    p = lire(pid)
    if p.get("etat") in analyse.ETAPES and p.get("etat") not in analyse.ETAPES_INACTIVES:
        raise HTTPException(409, "Ce projet est en cours de préparation, attends la fin ou une erreur")
    fichier = p.get("fichier")
    shutil.rmtree(dossier(pid))
    if fichier:  # supprime aussi la copie de la vidéo si plus aucun projet ne s'en sert
        copie = (COPIES / fichier).resolve()
        if COPIES in copie.parents and copie.is_file() and not any(x.get("fichier") == fichier for x in tous_les_projets()):
            copie.unlink(missing_ok=True)
    return {"ok": True}


@app.get("/api/projets/{pid}/video")
def video_source(pid: str, request: Request):
    return _video_par_morceaux(chemin_source(lire(pid)), request)


def _video_par_morceaux(f: Path, request: Request):
    """Lecture par morceaux, pour pouvoir avancer dans la vidéo."""
    taille = f.stat().st_size
    m = re.match(r"bytes=(\d*)-(\d*)", request.headers.get("range", ""))
    type_ = "video/webm" if f.suffix.lower() == ".webm" else "video/mp4"
    if not m or (not m.group(1) and not m.group(2)):
        return FileResponse(f, media_type=type_, headers={"Accept-Ranges": "bytes"})
    if m.group(1):
        debut = int(m.group(1))
        fin = int(m.group(2)) if m.group(2) else taille - 1
    else:
        debut, fin = taille - int(m.group(2)), taille - 1
    fin = min(fin, taille - 1, debut + 8 * 1024 * 1024 - 1)
    if debut >= taille or debut > fin:
        return Response(status_code=416, headers={"Content-Range": f"bytes */{taille}"})

    def lire_morceau():
        with open(f, "rb") as h:
            h.seek(debut)
            reste = fin - debut + 1
            while reste > 0:
                bout = h.read(min(256 * 1024, reste))
                if not bout:
                    break
                reste -= len(bout)
                yield bout

    return StreamingResponse(lire_morceau(), 206, media_type=type_, headers={
        "Content-Range": f"bytes {debut}-{fin}/{taille}", "Accept-Ranges": "bytes", "Content-Length": str(fin - debut + 1)})


# ---------------------------------------------------------------- extraits
CHAMPS = {"titre", "description", "tags", "debut", "fin", "passages", "plans", "langueIncrustee", "lignes", "sousTitres",
          "couverture", "publication", "ecran", "textesIA", "volume", "ambiance", "stickers", "lignesRetirees",
          "format", "propositionsPlans"}
CHAMPS_VIDEO = {"debut", "fin", "passages", "plans", "langueIncrustee", "lignes", "sousTitres", "ecran", "volume",
                "ambiance", "stickers", "format"}  # à recréer si modifiés
RE_STICKER = re.compile(r"[a-z0-9-]{4,60}\.(?:gif|png)")


def _nombre(x, defaut, mini, maxi):
    try:
        v = float(x)
        return defaut if v != v else max(mini, min(maxi, v))
    except (TypeError, ValueError):
        return defaut


def _nettoyer_ambiance(v) -> dict:
    v = v if isinstance(v, dict) else {}
    return {"preset": v.get("preset") if v.get("preset") in rendu.AMBIANCES else "aucune",
            "intensite": round(_nombre(v.get("intensite"), 0.7, 0, 1), 3),
            "grain": round(_nombre(v.get("grain"), 0, 0, 1), 3), "vignette": round(_nombre(v.get("vignette"), 0, 0, 1), 3)}


def _nettoyer_stickers(v, total: float) -> list[dict]:
    res = []
    for s in (v if isinstance(v, list) else [])[:30]:
        if not isinstance(s, dict) or not RE_STICKER.fullmatch(str(s.get("fichier") or "")):
            continue
        d = round(_nombre(s.get("debut"), 0, 0, total), 3)
        f = round(_nombre(s.get("fin"), min(total, d + 3), 0, total), 3)
        if f - d < 0.1:
            continue
        res.append({"id": re.sub(r"[^a-z0-9]", "", str(s.get("id") or ""))[:16] or secrets.token_hex(4),
                    "fichier": s["fichier"], "titre": str(s.get("titre") or "")[:80],
                    "x": round(_nombre(s.get("x"), 0.5, -0.5, 1.5), 4), "y": round(_nombre(s.get("y"), 0.5, -0.5, 1.5), 4),
                    "l": round(_nombre(s.get("l"), 0.35, 0.03, 1.5), 4), "ratio": round(_nombre(s.get("ratio"), 1, 0.05, 20), 4),
                    "debut": d, "fin": f})
    return res


def _nettoyer_plans(v) -> list[dict]:
    """Plans de cadrage : le premier sans coupe (début de l'extrait), puis un par coupe, triés et espacés d'au moins 0,3 s."""
    def nombre(x, defaut, mini, maxi):
        try:
            return round(max(mini, min(maxi, float(x))), 4)
        except (TypeError, ValueError):
            return defaut
    res = []
    for i, pl in enumerate(v if isinstance(v, list) else []):
        if not isinstance(pl, dict):
            continue
        plan = {"t": None if i == 0 else nombre(pl.get("t"), None, 0, 1e7),
                "cadrage": "centre" if pl.get("cadrage") == "centre" else "flou",
                "x": nombre(pl.get("x"), 0.0, -1, 1), "y": nombre(pl.get("y"), 0.0, -1, 1), "zoom": nombre(pl.get("zoom"), 1.0, 1, 3)}
        if i and plan["t"] is None:
            continue
        res.append(plan)
    if not res:
        raise HTTPException(422, "Il faut au moins un plan")
    suite = sorted(res[1:], key=lambda pl: pl["t"])
    gardes = []
    for pl in suite:
        if not gardes or pl["t"] - gardes[-1]["t"] >= 0.3:
            gardes.append(pl)
    return [res[0]] + gardes


def _nettoyer_couverture(v: dict, c: dict, duree_clip: float) -> dict:
    res = dict(c.get("couverture") or {})
    if v.get("base") in ("video", "image"):
        res["base"] = v["base"]
    if "temps" in v:
        res["temps"] = round(max(0.0, min(duree_clip - 0.05, float(v["temps"]))), 2)
    if "texte" in v:
        res["texte"] = str(v["texte"])[:120]
    if "consignes" in v:
        res["consignes"] = str(v["consignes"])[:500]
    return res


@app.put("/api/projets/{pid}/clips/{n}")
def enregistrer_clip(pid: str, n: int, corps: dict = Body(...)):
    with VERROU:
        p = lire(pid)
        c = trouver_clip(p, n)
        en_cours = c["statut"] in ("en_file", "rendu")
        if en_cours and CHAMPS_VIDEO & set(corps):
            raise HTTPException(409, "Cet extrait est en cours de création")
        if "passages" in corps:
            ps = passages.nettoyer(corps["passages"], p["duree"])
            if not ps:
                raise HTTPException(422, "Passages illisibles")
            passages.appliquer(c, ps)
        for k, v in corps.items():
            if k not in CHAMPS or k == "passages":
                continue
            if k in ("debut", "fin"):
                v = round(max(0.0, min(p["duree"], float(v))), 3)
                if passages.multiple(c):  # début du premier passage, fin du dernier
                    ps = passages.liste(c)
                    ps[0 if k == "debut" else -1][k] = v
                    passages.appliquer(c, passages.nettoyer(ps, p["duree"]))
                    continue
            elif k == "ambiance":
                v = _nettoyer_ambiance(v)
            elif k == "format":
                if v not in ("9:16", "16:9"):
                    continue
            elif k == "propositionsPlans":
                v = v if isinstance(v, dict) else {}
            elif k == "lignesRetirees":  # zones vidées à la main : la transcription ne les remplit plus
                v = [[round(_nombre(a, 0, 0, 1e6), 3), round(_nombre(b, 0, 0, 1e6), 3)]
                     for a, b in (x for x in (v if isinstance(v, list) else []) if isinstance(x, (list, tuple)) and len(x) == 2)
                     ][-200:]
            elif k == "stickers":
                v = _nettoyer_stickers(v, passages.duree(c))
            elif k == "plans":
                v = _nettoyer_plans(v)
            elif k == "langueIncrustee" and v not in ("fr", "en", "aucune"):
                continue
            elif k == "volume" and v not in ("harmonise", "original"):
                continue
            elif k == "titre":
                v = str(v)[:100]
            elif k == "description":
                v = str(v)[:5000]
            elif k == "tags":
                v = textes.nettoyer_tags(v)
            elif k == "textesIA":
                if not isinstance(v, dict):
                    continue
                v = textes.nettoyer(v, c.get("textesIA"))
            elif k == "sousTitres":
                v = style_sous_titres(v, c.get("sousTitres"))
            elif k == "ecran":
                if p.get("type") != "ecran" or not isinstance(v, dict):
                    continue
                v = ecran.nettoyer_reglages(v, c.get("ecran") or ecran.reglages_par_defaut(c["titre"]))
            elif k == "couverture":
                v = _nettoyer_couverture(v, c, passages.duree(c))
            elif k == "publication":
                pub = dict(c.get("publication") or {})
                if "reseaux" in v:
                    pub["reseaux"] = [r for r in v["reseaux"] if r in ("instagram", "youtube", "tiktok")]
                if "date" in v:
                    pub["date"] = str(v["date"])[:40] if v["date"] else None
                v = pub
            elif k == "lignes":
                v = {lg: sorted(({"debut": round(float(l["debut"]), 3), "fin": round(float(l["fin"]), 3),
                                  "texte": str(l.get("texte", ""))[:300]} for l in v.get(lg, []) if float(l["fin"]) > float(l["debut"])),
                                key=lambda l: l["debut"]) for lg in ("fr", "en")}
            c[k] = v
        if passages.duree(c) < passages.DUREE_MINI_EXTRAIT:
            raise HTTPException(422, "Un extrait doit durer au moins 3 secondes")
        if c.get("stickers"):  # passages raccourcis : les stickers restent dans la vidéo
            c["stickers"] = _nettoyer_stickers(c["stickers"], passages.duree(c))
        if "debut" in corps or "fin" in corps or "passages" in corps:
            completer_lignes(p, c)
        if CHAMPS_VIDEO & set(corps) and c["statut"] in ("pret", "erreur"):
            c["statut"] = "a_relire"  # modifié après création : à recréer
        ecrire(p)
    return c


def completer_lignes(p: dict, c: dict) -> None:
    """Ajoute les sous-titres de la transcription sur la partie élargie de l'extrait, sans toucher aux lignes corrigées."""
    for lg in ("fr", "en"):
        existantes = c["lignes"].setdefault(lg, [])
        retirees = c.get("lignesRetirees") or []
        for l in rendu.lignes_depuis_segments(p.get("segments", []), c["debut"], c["fin"], lg):
            if any(min(l["fin"], b) - max(l["debut"], a) > 0.1 for a, b in retirees):
                continue
            if all(l["fin"] - 0.1 <= e["debut"] or l["debut"] + 0.1 >= e["fin"] for e in existantes):
                existantes.append(l)
        existantes.sort(key=lambda l: l["debut"])


@app.post("/api/projets/{pid}/sous-titres-pour-tous")
def style_pour_tous(pid: str, corps: dict = Body(...)):
    """Applique un style de sous-titres à tous les extraits du projet qui ne sont pas en cours de création."""
    st = style_sous_titres(corps)
    with VERROU:
        p = lire(pid)
        for c in p["clips"]:
            if c["statut"] in ("en_file", "rendu"):
                continue
            c["sousTitres"] = st
            if c["statut"] in ("pret", "erreur"):
                c["statut"] = "a_relire"
        ecrire(p)
    return {"ok": True}


@app.post("/api/projets/{pid}/clips")
def ajouter_clip(pid: str, corps: dict = Body(...)):
    """Extrait choisi à la main, à partir d'un instant de la vidéo."""
    with VERROU:
        p = lire(pid)
        debut = max(0.0, min(float(corps.get("debut", 0)), p["duree"] - 3))
        fin = min(p["duree"], debut + max(3.0, min(180.0, float(corps.get("duree", 30)))))
        segs = p.get("segments", [])
        if segs:  # cale sur un début / une fin de phrase proche (2 s au plus)
            d = min(segs, key=lambda x: abs(x["debut"] - debut))["debut"]
            f = min(segs, key=lambda x: abs(x["fin"] - fin))["fin"]
            debut = d if abs(d - debut) <= 2 else debut
            fin = f if abs(f - fin) <= 2 and f - debut >= 3 else fin
        n = _numero_libre(p)
        c = analyse.nouveau_clip(n, {"debut": debut, "fin": fin, "titre": f"Extrait {n}", "raison": "Choisi à la main."}, p)
        c["manuel"] = True
        p["clips"].append(c)
        ecrire(p)
    return c


def _numero_libre(p: dict) -> int:
    return max([c["n"] for c in p["clips"]] + [c["n"] for c in p.get("corbeille", [])], default=0) + 1


@app.delete("/api/projets/{pid}/clips/{n}")
def supprimer_clip(pid: str, n: int):
    """L'extrait part dans la corbeille du projet (les 30 derniers), d'où « Annuler » peut le ressortir."""
    with VERROU:
        p = lire(pid)
        c = trouver_clip(p, n)
        if c["statut"] in ("en_file", "rendu"):
            raise HTTPException(409, "Cet extrait est en cours de création")
        p["clips"] = [x for x in p["clips"] if x["n"] != n]
        corbeille = [*p.get("corbeille", []), {**c, "supprimeLe": time.time()}]
        p["corbeille"] = corbeille[-30:]
        purges = [x["n"] for x in corbeille[:-30]]
        ecrire(p)
    for m in purges:  # sortis de la corbeille : leurs fichiers aussi
        for f in (PROJETS / pid).glob(f"*/extrait-{m}[.-]*"):
            f.unlink(missing_ok=True)
    return {"ok": True}


@app.post("/api/projets/{pid}/clips/{n}/retablir")
def retablir_clip(pid: str, n: int):
    with VERROU:
        p = lire(pid)
        c = next((x for x in p.get("corbeille", []) if x["n"] == n), None)
        if not c:
            raise HTTPException(404, "Extrait introuvable dans la corbeille")
        p["corbeille"] = [x for x in p["corbeille"] if x["n"] != n]
        c.pop("supprimeLe", None)
        p["clips"].append(c)
        p["clips"].sort(key=lambda x: x["n"])
        ecrire(p)
    return c


@app.post("/api/projets/{pid}/clips/reunir")
def reunir_clips(pid: str, corps: dict = Body(...)):
    """Un nouvel extrait fait des passages de plusieurs extraits, dans l'ordre de la vidéo (les originaux restent)."""
    with VERROU:
        p = lire(pid)
        if p.get("type") == "ecran":
            raise HTTPException(422, "Réunir des extraits n'est possible que pour les vidéos YouTube")
        sources = sorted((trouver_clip(p, int(x)) for x in dict.fromkeys(corps.get("ns") or [])), key=lambda c: c["debut"])
        if len(sources) < 2:
            raise HTTPException(422, "Choisis au moins deux extraits à réunir")
        ps = passages.nettoyer([pa for c in sources for pa in passages.liste(c)], p["duree"])
        n = _numero_libre(p)
        premier = sources[0]
        c = analyse.nouveau_clip(n, {"debut": ps[0]["debut"], "fin": ps[-1]["fin"],
                                     "titre": " + ".join(x["titre"] for x in sources)[:100],
                                     "raison": "Réuni à partir de " + ", ".join(f"« {x['titre']} »" for x in sources) + "."}, p)
        passages.appliquer(c, ps)
        # cadrages : chaque passage garde celui de son extrait d'origine
        plans = []
        for i, src in enumerate(sources):
            debut_src = passages.liste(src)[0]["debut"]
            for j, pl in enumerate(rendu.plans_de(src)):
                t = None if (i == 0 and j == 0) else (debut_src if j == 0 else pl["t"])
                if t is not None and plans and t <= (plans[-1]["t"] or -1) + 0.3:
                    continue
                plans.append({**pl, "t": t})
        c["plans"] = _nettoyer_plans(plans)
        # sous-titres : les lignes (éventuellement corrigées) de chaque extrait, sur ses passages
        for lg in ("fr", "en"):
            lignes = []
            for src in sources:
                for l in src["lignes"].get(lg, []):
                    if any(l["fin"] > pa["debut"] and l["debut"] < pa["fin"] for pa in passages.liste(src)):
                        if not any(l["debut"] < x["fin"] - 0.05 and l["fin"] > x["debut"] + 0.05 for x in lignes):
                            lignes.append(dict(l))
            c["lignes"][lg] = sorted(lignes, key=lambda l: l["debut"])
        for k in ("sousTitres", "langueIncrustee", "volume", "ambiance"):
            if k in premier:
                c[k] = json.loads(json.dumps(premier[k]))
        c["manuel"] = True
        c["couverture"] = nouvelle_couverture(c["titre"], passages.duree(c))
        p["clips"].append(c)
        ecrire(p)
    return c


SYSTEME_PLANS = """Tu montes une vidéo face caméra (Seasons : musique orchestrale, ciné-concert sur la guerre, tutos de composition).
Pour la rendre plus dynamique sans couper la parole, tu places des changements de cadre au début de certaines lignes :
- "resserrer" : on se rapproche du visage (insistance, chute, mot fort, émotion, question au public) ;
- "elargir" : on revient au cadre large (nouvelle idée, transition, énumération qui commence, retour au calme).
Règles : alterne resserrer et elargir ; vise un changement toutes les 3 à 7 secondes environ ; jamais deux à moins de
2 secondes ; pas de changement sur la toute première ligne. Donne une raison de 3 à 8 mots en français."""


@app.post("/api/projets/{pid}/clips/{n}/plans/proposer")
def proposer_plans(pid: str, n: int):
    """Changements de cadre proposés aux bons endroits du texte (cuts visuels, sans retirer de temps)."""
    p = lire(pid)
    if p.get("type") == "ecran":
        raise HTTPException(422, "Réservé aux vidéos parlées")
    c = trouver_clip(p, n)
    lg = c.get("langueIncrustee") if c.get("langueIncrustee") in ("fr", "en") else p.get("langue", "fr")
    ps = passages.liste(c)
    lignes = [l for l in c["lignes"].get(lg, []) if l.get("texte", "").strip()
              and any(pa["debut"] <= l["debut"] < pa["fin"] - 1 for pa in ps)]
    if len(lignes) < 3:
        raise HTTPException(422, "Il faut des sous-titres dans l'extrait pour savoir où placer les cuts")
    choix = []
    if services.GEMINI_CLE:
        texte = "\n".join(f"{i}|{passages.vers_sortie(c, l['debut']) or 0:.1f}s|{l['texte']}" for i, l in enumerate(lignes))
        schema = {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
            "i": {"type": "INTEGER"}, "type": {"type": "STRING", "enum": ["resserrer", "elargir"]}, "raison": {"type": "STRING"}},
            "required": ["i", "type", "raison"]}}
        try:
            rep = services.gemini_json({"systemInstruction": {"parts": [{"text": SYSTEME_PLANS}]},
                                        "contents": [{"role": "user", "parts": [{"text": texte}]}],
                                        "generationConfig": {"temperature": 0.3, "responseMimeType": "application/json",
                                                             "responseSchema": schema}})
            choix = [(int(r["i"]), r["type"], str(r.get("raison") or "")[:80]) for r in rep
                     if isinstance(r, dict) and 0 < int(r.get("i", 0)) < len(lignes) and r.get("type") in ("resserrer", "elargir")]
        except (services.ErreurService, ValueError, TypeError):
            choix = []
    if not choix:  # sans Gemini : une fin de phrase sur deux, toutes les 4 secondes au moins
        dernier, etat = lignes[0]["debut"], "elargir"
        for i, l in enumerate(lignes[1:], 1):
            if l["debut"] - dernier >= 4 and re.search(r"[.!?…]$", lignes[i - 1]["texte"].strip()):
                etat = "resserrer" if etat == "elargir" else "elargir"
                choix.append((i, etat, "fin de phrase"))
                dernier = l["debut"]
    existants = [pl["t"] for pl in rendu.plans_de(c)[1:]]
    props, vus = [], []
    for i, type_, raison in sorted(choix):
        t = round(lignes[i]["debut"], 3)
        if any(abs(t - x) < 2 for x in existants + vus):
            continue
        vus.append(t)
        props.append({"id": secrets.token_hex(3), "t": t, "type": type_, "raison": raison})
    return modifier_clip(pid, n, propositionsPlans={"liste": props, "faitLe": time.time()})


@app.get("/api/giphy")
def recherche_giphy(q: str = "", suite: int = 0):
    return stickers.rechercher(q, suite)


@app.post("/api/projets/{pid}/stickers/giphy")
def sticker_giphy(pid: str, corps: dict = Body(...)):
    lire(pid)
    return stickers.depuis_giphy(pid, str(corps.get("id") or ""))


@app.post("/api/projets/{pid}/stickers/fichier")
async def sticker_fichier(pid: str, request: Request, nom: str = ""):
    lire(pid)
    octets = await _lire_corps(request, stickers.TAILLE_MAXI + 1)
    return await asyncio.to_thread(stickers.importer, pid, octets, nom)


@app.get("/api/projets/{pid}/stickers/{fichier}")
def voir_sticker(pid: str, fichier: str):
    lire(pid)
    if not RE_STICKER.fullmatch(fichier):
        raise HTTPException(404)
    f = rendu.dossier_stickers(pid) / fichier
    if not f.exists():
        raise HTTPException(404)
    return FileResponse(f, media_type="image/gif" if fichier.endswith(".gif") else "image/png",
                        headers={"Cache-Control": "public, max-age=31536000, immutable"})


@app.get("/api/projets/{pid}/clips/{n}/apercu.jpg")
def apercu_exact(pid: str, n: int, t: float = 0):
    """Image exacte de la vidéo finale à t (cadrage + ambiance) : la même que le rendu, sans les textes."""
    import cv2
    p = lire(pid)
    if p.get("type") == "ecran":
        raise HTTPException(422, "Réservé aux vidéos YouTube")
    c = trouver_clip(p, n)
    img = rendu.image_apercu(pid, c, max(0.0, min(passages.duree(c) - 0.05, t)))
    img = cv2.resize(img, (540, int(round(540 * img.shape[0] / img.shape[1]))), interpolation=cv2.INTER_AREA)
    ok, jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 88])
    return Response(jpg.tobytes(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.post("/api/projets/{pid}/clips/{n}/valider")
def valider(pid: str, n: int):
    with VERROU:
        p = lire(pid)
        c = trouver_clip(p, n)
        if c["statut"] in ("en_file", "rendu"):
            return c
        if p.get("type") == "ecran" and (p.get("analyseEcran") or {}).get("statut") != "pret":
            raise HTTPException(409, "Attends la fin de l'analyse de l'écran")
        c.update(statut="en_file", progression=0, erreur=None, message=None)
        ecrire(p)
    FILE_RENDU.put((pid, n))
    return c


@app.post("/api/projets/{pid}/clips/{n}/ecarter")
def ecarter(pid: str, n: int):
    return modifier_clip(pid, n, statut="ecarte")


@app.post("/api/projets/{pid}/clips/{n}/restaurer")
def restaurer(pid: str, n: int):
    return modifier_clip(pid, n, statut="a_relire")


@app.get("/api/projets/{pid}/clips/{n}/final.mp4")
def final(pid: str, n: int, request: Request, telecharger: int = 0):
    c = trouver_clip(lire(pid), n)
    f = rendu.video_finale(pid, n)
    if not f.exists():
        raise HTTPException(404, "Vidéo pas encore créée")
    if telecharger:
        return FileResponse(f, media_type="video/mp4", filename=f"{nom_fichier(c['titre'])}.mp4")
    return _video_par_morceaux(f, request)


@app.get("/api/projets/{pid}/clips/{n}/{langue}.srt")
def srt(pid: str, n: int, langue: str):
    if langue not in ("fr", "en"):
        raise HTTPException(404)
    c = trouver_clip(lire(pid), n)
    return Response(rendu.fichier_srt(c, langue), media_type="application/x-subrip; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{nom_fichier(c["titre"])}.{langue}.srt"'})


# ---------------------------------------------------------------- couverture (bundle manuel, ou IA si clé payante)
async def _lire_corps(request: Request, maxi: int) -> bytes:
    data = await request.body()
    if not data:
        raise HTTPException(400, "Fichier vide")
    if len(data) > maxi:
        raise HTTPException(413, "Fichier trop gros")
    return data


def _dossier(pid: str, nom: str) -> Path:
    d = PROJETS / pid / nom
    d.mkdir(exist_ok=True)
    return d


def _fichier_dans(dossier_: Path, nom: str) -> Path:
    f = (dossier_ / nom).resolve()
    if f.parent != dossier_.resolve() or not f.is_file():
        raise HTTPException(404)
    return f


@app.post("/api/couverture/exemple")
async def importer_exemple(request: Request):
    """Image d'exemple (le style à imiter), gardée pour tous les extraits jusqu'à ce que tu en changes."""
    data = await _lire_corps(request, 30 * 1024 * 1024)
    try:
        couverture.enregistrer_image(data, EXEMPLE_COUVERTURE, 1600)
    except Exception:
        raise HTTPException(422, "Image illisible (JPEG, PNG ou WebP)")
    return {"ok": True, "version": time.time()}


@app.get("/api/couverture/exemple.jpg")
def voir_exemple():
    if not EXEMPLE_COUVERTURE.exists():
        raise HTTPException(404, "Pas encore d'image d'exemple")
    return FileResponse(EXEMPLE_COUVERTURE, media_type="image/jpeg", headers={"Cache-Control": "no-cache"})


@app.post("/api/projets/{pid}/clips/{n}/couverture/image")
async def importer_base(pid: str, n: int, request: Request):
    """Image à adapter, importée (à la place d'une image de l'extrait)."""
    data = await _lire_corps(request, 30 * 1024 * 1024)
    nom = f"base-{n}-{secrets.token_hex(3)}.jpg"
    try:
        couverture.enregistrer_image(data, _dossier(pid, "images") / nom)
    except Exception:
        raise HTTPException(422, "Image illisible (JPEG, PNG ou WebP)")
    with VERROU:
        p = lire(pid)
        c = trouver_clip(p, n)
        ancienne = c["couverture"].get("image")
        c["couverture"].update(base="image", image=nom)
        ecrire(p)
    if ancienne:
        (_dossier(pid, "images") / ancienne).unlink(missing_ok=True)
    return c


@app.get("/api/projets/{pid}/images/{nom}")
def voir_image(pid: str, nom: str):
    return FileResponse(_fichier_dans(_dossier(pid, "images"), nom), media_type="image/jpeg",
                        headers={"Cache-Control": "max-age=86400"})


def _image_extrait(pid: str, c: dict, t: float):
    """Image de l'extrait à t secondes de son début : même cadrage que la vidéo, sans les sous-titres."""
    p = lire(pid)
    t = max(0.0, min(passages.duree(c) - 0.05, t))
    if p.get("type") == "ecran":
        if not rendu.video_finale(pid, c["n"]).exists():
            raise HTTPException(409, "Crée d'abord la vidéo")
        return ecran.image_finale(pid, t, c["n"])
    s = passages.vers_source(c, t)
    return rendu.image_video(chemin_source(p), s, rendu.filtre_image(p, c, s))


@app.get("/api/projets/{pid}/clips/{n}/couverture/fond.jpg")
def apercu_fond(pid: str, n: int, t: float = 0):
    import cv2
    c = trouver_clip(lire(pid), n)
    img = _image_extrait(pid, c, t)
    img = cv2.resize(img, (540, int(round(540 * img.shape[0] / img.shape[1]))), interpolation=cv2.INTER_AREA)
    ok, jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return Response(jpg.tobytes(), media_type="image/jpeg", headers={"Cache-Control": "max-age=3600"})


def _image_a_adapter(pid: str, c: dict) -> bytes:
    """L'image à adapter en JPEG : l'image importée, sinon l'image choisie dans l'extrait (1080 x 1920, sans sous-titres)."""
    import cv2
    cv = c["couverture"]
    if cv.get("base") == "image":
        if not cv.get("image"):
            raise HTTPException(422, "Importe d'abord l'image à adapter")
        return _fichier_dans(_dossier(pid, "images"), cv["image"]).read_bytes()
    return cv2.imencode(".jpg", _image_extrait(pid, c, float(cv.get("temps") or 0)), [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes()


def _ajouter_proposition(pid: str, n: int, jpg: bytes, texte: str, importee: bool = False, choisir: bool = False) -> dict:
    nom = f"{'import' if importee else 'proposition'}-{n}-{secrets.token_hex(3)}.jpg"
    (_dossier(pid, "couvertures") / nom).write_bytes(jpg)
    if choisir:
        shutil.copyfile(_dossier(pid, "couvertures") / nom, rendu.dossier_rendus(pid) / f"extrait-{n}-couverture.jpg")
    with VERROU:
        p = lire(pid)
        c = trouver_clip(p, n)
        c["couverture"]["propositions"] = [{"fichier": nom, "texte": texte, "creeLe": time.time(), "importee": importee}] + \
            c["couverture"].get("propositions", [])
        if choisir:
            c["couverture"]["choisie"] = nom
        if not importee:
            c["couverture"].update(statut=None, message=None)
        ecrire(p)
    return c


def format_couverture(p: dict, c: dict) -> str:
    """Couverture au format de la vidéo : 16:9 pour une vidéo partition / piano roll en paysage, sinon 9:16."""
    if p.get("type") == "ecran":
        return "16:9" if (c.get("ecran") or {}).get("format") == "16:9" else "9:16"
    return "16:9" if c.get("format") == "16:9" else "9:16"


def _consigne_clip(c: dict, avec_exemple: bool, p: dict | None = None) -> str:
    cv = c["couverture"]
    return couverture.consigne(cv.get("texte") or "", cv.get("consignes") or "", avec_exemple, c.get("titre") or "",
                               format_couverture(p, c) if p else "9:16")


@app.get("/api/projets/{pid}/clips/{n}/couverture/consigne")
def voir_consigne(pid: str, n: int):
    """La consigne à coller dans Gemini ou ChatGPT (la même que dans le bundle)."""
    p = lire(pid)
    c = trouver_clip(p, n)
    return {"texte": _consigne_clip(c, EXEMPLE_COUVERTURE.exists(), p)}


@app.get("/api/projets/{pid}/clips/{n}/couverture/fichiers/{nom}")
def telecharger_fichier_couverture(pid: str, n: int, nom: str):
    """Les deux images à joindre dans Gemini ou ChatGPT, téléchargées une par une (ils n'ouvrent pas les zip)."""
    from urllib.parse import quote
    p = lire(pid)
    c = trouver_clip(p, n)
    if nom == "1-style.jpg":
        if not EXEMPLE_COUVERTURE.exists():
            raise HTTPException(404, "Pas d'image d'exemple")
        data = EXEMPLE_COUVERTURE.read_bytes()
    elif nom == "2-a-modifier.jpg":
        data = _image_a_adapter(pid, c)
    elif nom == "consigne.txt":
        data = (_consigne_clip(c, EXEMPLE_COUVERTURE.exists(), p) + "\n").encode("utf-8")
    else:
        raise HTTPException(404)
    titre = f"{nom_fichier(c['titre'])} - {nom}"
    type_ = "text/plain; charset=utf-8" if nom.endswith(".txt") else "image/jpeg"
    return Response(data, media_type=type_, headers={
        "Content-Disposition": f"attachment; filename=\"{nom}\"; filename*=UTF-8''{quote(titre)}", "Cache-Control": "no-store"})


@app.post("/api/projets/{pid}/clips/{n}/couverture/importer")
async def importer_couverture(pid: str, n: int, request: Request):
    """Couverture faite à la main : recadrée en 9:16, ajoutée aux propositions et choisie pour Postiz."""
    data = await _lire_corps(request, 30 * 1024 * 1024)
    p = lire(pid)
    c = trouver_clip(p, n)
    try:
        jpg = couverture.en_couverture(data, format_couverture(p, c))
    except Exception:
        raise HTTPException(422, "Image illisible (JPEG, PNG ou WebP)")
    return _ajouter_proposition(pid, n, jpg, c["couverture"].get("texte") or "", importee=True, choisir=True)


@app.post("/api/projets/{pid}/clips/{n}/couverture/telle-quelle")
def couverture_telle_quelle(pid: str, n: int):
    """« Mon image » est déjà une couverture finie : elle est recadrée au format de la vidéo et choisie pour Postiz."""
    p = lire(pid)
    c = trouver_clip(p, n)
    cv = c["couverture"]
    if cv.get("base") != "image" or not cv.get("image"):
        raise HTTPException(422, "Importe d'abord ton image (« Mon image »)")
    data = _fichier_dans(_dossier(pid, "images"), cv["image"]).read_bytes()
    try:
        jpg = couverture.en_couverture(data, format_couverture(p, c))
    except Exception:
        raise HTTPException(422, "Image illisible (JPEG, PNG ou WebP)")
    return _ajouter_proposition(pid, n, jpg, cv.get("texte") or "", importee=True, choisir=True)


def _generer(pid: str, n: int) -> None:
    try:
        p = lire(pid)
        c = trouver_clip(p, n)
        cv = c["couverture"]
        base = _image_a_adapter(pid, c)
        jpg = couverture.generer(EXEMPLE_COUVERTURE.read_bytes(), base, cv.get("texte") or "", cv.get("consignes") or "",
                                 format_couverture(p, c), c.get("titre") or "")
        _ajouter_proposition(pid, n, jpg, cv.get("texte") or "")
    except Exception as e:
        message = e.detail if isinstance(e, HTTPException) else str(e)
        modifier_clip(pid, n, couverture={"statut": "erreur", "message": str(message)[:600]})


@app.post("/api/projets/{pid}/clips/{n}/couverture/generer")
def generer_couverture(pid: str, n: int):
    if not EXEMPLE_COUVERTURE.exists():
        raise HTTPException(422, "Ajoute d'abord une image d'exemple")
    if not services.GEMINI_IMAGE_CLE:
        raise HTTPException(422, "Génération automatique désactivée : utilise « Préparer le bundle » puis « Importer ma "
                                 "couverture » (ou renseigne ATELIER_GEMINI_IMAGE_CLE, une clé Gemini payante).")
    with VERROU:
        p = lire(pid)
        c = trouver_clip(p, n)
        if c["couverture"].get("statut") == "generation":
            raise HTTPException(409, "Une couverture est déjà en cours de génération")
        if c["couverture"].get("base") == "image" and not c["couverture"].get("image"):
            raise HTTPException(422, "Importe d'abord l'image à adapter")
        c["couverture"].update(statut="generation", message=None)
        ecrire(p)
    threading.Thread(target=_generer, args=(pid, n), daemon=True).start()
    return c


@app.get("/api/projets/{pid}/clips/{n}/couverture/propositions/{nom}")
def voir_proposition(pid: str, n: int, nom: str, telecharger: int = 0):
    c = trouver_clip(lire(pid), n)
    f = _fichier_dans(_dossier(pid, "couvertures"), nom)
    if telecharger:
        return FileResponse(f, media_type="image/jpeg", filename=f"{nom_fichier(c['titre'])} - couverture.jpg")
    return FileResponse(f, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})


@app.post("/api/projets/{pid}/clips/{n}/couverture/choisir")
def choisir_couverture(pid: str, n: int, corps: dict = Body(default={})):
    """Garde une proposition comme couverture de l'extrait (envoyée à Postiz), ou retire le choix (fichier vide)."""
    nom = corps.get("fichier")
    cible = rendu.dossier_rendus(pid) / f"extrait-{n}-couverture.jpg"
    if nom:
        shutil.copyfile(_fichier_dans(_dossier(pid, "couvertures"), nom), cible)
    else:
        cible.unlink(missing_ok=True)
    return modifier_clip(pid, n, couverture={"choisie": nom or None})


@app.delete("/api/projets/{pid}/clips/{n}/couverture/propositions/{nom}")
def supprimer_proposition(pid: str, n: int, nom: str):
    f = _fichier_dans(_dossier(pid, "couvertures"), nom)
    with VERROU:
        p = lire(pid)
        c = trouver_clip(p, n)
        c["couverture"]["propositions"] = [x for x in c["couverture"].get("propositions", []) if x["fichier"] != nom]
        if c["couverture"].get("choisie") == nom:
            c["couverture"]["choisie"] = None
            (rendu.dossier_rendus(pid) / f"extrait-{n}-couverture.jpg").unlink(missing_ok=True)
        ecrire(p)
    f.unlink(missing_ok=True)
    return c


# ---------------------------------------------------------------- titre, description et tags proposés par l'IA
@app.get("/api/projets/{pid}/clips/{n}/textes/consigne")
def consigne_textes(pid: str, n: int):
    """La demande à coller dans Gemini ou ChatGPT (sur leur site) pour obtenir titre, description et tags."""
    p = lire(pid)
    return {"texte": textes.consigne(p, trouver_clip(p, n), reglages().get("contexteSeasons", ""), pour_site=True)}


@app.post("/api/projets/{pid}/clips/{n}/textes")
def proposer_textes(pid: str, n: int):
    """Trois propositions de titre, description, hashtags et tags par Gemini (clé gratuite ATELIER_GEMINI_CLE)."""
    if not services.GEMINI_CLE:
        raise HTTPException(422, "Pas de clé Gemini (ATELIER_GEMINI_CLE) : utilise « Copier pour Gemini » ou « pour ChatGPT ».")
    with VERROU:
        p = lire(pid)
        c = trouver_clip(p, n)
        t = c.setdefault("textesIA", textes.par_defaut())
        if t.get("statut") == "generation" and time.time() - float(t.get("depuis") or 0) < 180:
            raise HTTPException(409, "Des propositions sont déjà en cours")
        t.update(statut="generation", message=None, depuis=time.time())
        ecrire(p)
    try:
        props = textes.proposer(p, c, reglages().get("contexteSeasons", ""))
        return modifier_clip(pid, n, textesIA={"propositions": props, "statut": "pret", "message": None})
    except Exception as e:
        message = e.detail if isinstance(e, HTTPException) else str(e)
        modifier_clip(pid, n, textesIA={"statut": "erreur", "message": str(message)[:600]})
        raise HTTPException(502, str(message)[:600])


# ---------------------------------------------------------------- publication
@app.post("/api/projets/{pid}/clips/{n}/postiz")
def envoyer_postiz(pid: str, n: int, corps: dict = Body(default={})):
    with VERROU:
        p = lire(pid)
        c = trouver_clip(p, n)
        if c["statut"] != "pret":
            raise HTTPException(409, "Crée d'abord la vidéo")
        pub = c.get("publication") or {}
        if pub.get("statut") == "envoi":
            raise HTTPException(409, "Envoi déjà en cours")
        if not pub.get("reseaux"):
            raise HTTPException(422, "Coche au moins un réseau")
        if "date" in corps:
            pub["date"] = str(corps["date"])[:40] if corps["date"] else None
        pub.update(statut="envoi", message="Préparation")
        c["publication"] = pub
        ecrire(p)
    publication.lancer(pid, n)
    return c


# ---------------------------------------------------------------- posts (éditeur d'images, modèles à remplir)
@app.get("/posts", response_class=HTMLResponse)
def page_posts():
    return _page("posts.html")


@app.get("/posts/{did}", response_class=HTMLResponse)
def page_post(did: str):
    posts.lire(did)
    return _page("poster.html")


@app.get("/posts/{did}/remplir", response_class=HTMLResponse)
def page_remplir(did: str):
    posts.lire(did)
    return _page("remplir.html")


@app.get("/api/posts")
def liste_posts():
    return [posts.resume(d) for d in posts.tous()]


@app.post("/api/posts")
def nouveau_post(corps: dict = Body(default={})):
    return posts.creer(str(corps.get("nom") or "")[:120], "modele" if corps.get("type") == "modele" else "post",
                       str(corps.get("format") or "4:5"), int(posts._n(corps.get("pages"), 1, 1, posts.PAGES_MAXI)),
                       str(corps.get("dossier") or ""))


@app.post("/api/posts/importer")
async def importer_pptx(request: Request, nom: str = ""):
    octets = await _lire_corps(request, 150 * 1024 * 1024)
    doc, rapport = await asyncio.to_thread(posts_import.importer, octets, nom)
    return {"doc": posts.resume(doc), "rapport": rapport}


@app.get("/api/posts/{did}")
def voir_post(did: str):
    return posts.lire(did)


@app.put("/api/posts/{did}")
def enregistrer_post(did: str, corps: dict = Body(...)):
    return posts.enregistrer(did, corps)


@app.delete("/api/posts/{did}")
def supprimer_post(did: str):
    posts.lire(did)
    posts.supprimer(did)
    return {"ok": True}


@app.post("/api/posts/{did}/dupliquer")
def dupliquer_post(did: str, corps: dict = Body(default={})):
    return posts.copier(did, corps.get("type"), str(corps.get("nom") or "")[:120] or None,
                        corps.get("dossier") if isinstance(corps.get("dossier"), str) else None)


@app.post("/api/posts/{did}/ranger")
def ranger_post(did: str, corps: dict = Body(default={})):
    return posts.resume(posts.ranger(did, corps.get("nom") if isinstance(corps.get("nom"), str) else None,
                                     corps.get("dossier") if isinstance(corps.get("dossier"), str) else None))


@app.post("/api/posts/{did}/decliner")
def decliner_post(did: str, corps: dict = Body(default={})):
    return posts.decliner(did, str(corps.get("format") or ""))


@app.put("/api/posts/{did}/miniature")
async def miniature_post(did: str, request: Request):
    posts.lire(did)
    octets = await _lire_corps(request, 3 * 1024 * 1024)
    posts.verifier_jpeg(octets, (1200, 1200))
    (posts.MINIATURES / f"{did}.jpg").write_bytes(octets)
    return {"ok": True}


@app.get("/api/posts/{did}/miniature.jpg")
def voir_miniature(did: str):
    posts._fichier(did)
    f = posts.MINIATURES / f"{did}.jpg"
    if not f.exists():
        raise HTTPException(404)
    return FileResponse(f, media_type="image/jpeg", headers={"Cache-Control": "no-cache"})


@app.put("/api/posts/{did}/slides/{n}")
async def slide_rendue(did: str, n: int, request: Request):
    doc = posts.lire(did)
    if not 1 <= n <= doc["pages"]:
        raise HTTPException(404)
    octets = await _lire_corps(request, 30 * 1024 * 1024)
    l, h = posts.verifier_jpeg(octets)
    if (l, h) != (doc["largeur"], doc["hauteur"]):
        raise HTTPException(422, f"Image rendue en {l}×{h} au lieu de {doc['largeur']}×{doc['hauteur']}")
    (posts.dossier_rendus(did) / f"slide-{n}.jpg").write_bytes(octets)
    return {"ok": True}


@app.post("/api/posts/{did}/publier")
def publier_post(did: str, corps: dict = Body(...)):
    with VERROU:
        doc = posts.lire(did)
        if (doc.get("publication") or {}).get("statut") == "envoi":
            raise HTTPException(409, "Envoi déjà en cours")
        if not services.etat()["postiz"]:
            raise HTTPException(422, "Postiz n'est pas configuré (ATELIER_POSTIZ_URL et ATELIER_POSTIZ_CLE).")
        o = posts_publication.nettoyer_options(corps, doc)
        manque = [p for p in o["pages"] if not (posts.dossier_rendus(did) / f"slide-{p}.jpg").exists()]
        if manque:
            raise HTTPException(409, f"Images des slides {', '.join(map(str, manque))} pas encore reçues")
        doc = posts.modifier(did, publication={"statut": "envoi", "message": "Préparation", "options": o})
    enregistrer_reglage("publicationPosts", {"comptes": o["comptes"], "reglages": o["reglages"], "liensCourts": o["liensCourts"]})
    posts_publication.lancer(did)
    return doc


@app.delete("/api/posts/{did}/publication")
def retirer_post(did: str):
    return posts_publication.retirer(did)


@app.post("/api/posts/{did}/textes/consigne")
def consigne_post(did: str, corps: dict = Body(default={})):
    doc = posts.lire(did)
    return {"texte": posts_publication.consigne(doc, str(corps.get("contexte") or "")[:3000], str(corps.get("langue") or "fr"),
                                                reglages().get("contexteSeasons", ""), True)}


@app.post("/api/posts/{did}/textes")
def textes_post(did: str, corps: dict = Body(default={})):
    if not services.GEMINI_CLE:
        raise HTTPException(422, "Pas de clé Gemini (ATELIER_GEMINI_CLE) : utilise « Copier la consigne ».")
    doc = posts.lire(did)
    contexte, langue = str(corps.get("contexte") or "")[:3000], str(corps.get("langue") or "fr")
    try:
        props = posts_publication.proposer(doc, contexte, langue)
    except services.ErreurService as e:
        raise HTTPException(502, str(e)[:600])
    posts.modifier(did, textesIA={"contexte": contexte, "langue": langue, "propositions": props})
    return {"propositions": props}


@app.get("/api/postiz/comptes")
def comptes_postiz():
    try:
        return {"comptes": posts_publication.comptes(), "memoire": reglages().get("publicationPosts") or {}}
    except services.ErreurService as e:
        raise HTTPException(502, str(e)[:500])


@app.get("/api/postiz/creneau/{compte}")
def creneau_postiz(compte: str):
    try:
        return {"date": posts_publication.creneau(compte)}
    except services.ErreurService as e:
        raise HTTPException(502, str(e)[:500])


@app.get("/api/medias")
def liste_medias():
    return posts.medias()


@app.post("/api/medias")
async def ajouter_media(request: Request, nom: str = ""):
    octets = await _lire_corps(request, 60 * 1024 * 1024)
    return await asyncio.to_thread(posts.ajouter_media, octets, nom)


@app.get("/api/medias/{nom}")
def voir_media(nom: str):
    f = posts.fichier_media(nom)
    return FileResponse(f, media_type={"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}[f.suffix[1:]],
                        headers={"Cache-Control": "public, max-age=31536000, immutable"})


@app.delete("/api/medias/{nom}")
def supprimer_media(nom: str):
    posts.supprimer_media(nom)
    return {"ok": True}


# ---------------------------------------------------------------- studio de rushes (montage par le texte)
def _projet_rushes(pid: str) -> dict:
    p = lire(pid)
    if p.get("origine") != "rushes":
        raise HTTPException(404, "Ce projet n'est pas un projet de rushes")
    return p


@app.post("/api/rushes")
def creer_rushes(corps: dict = Body(...)):
    pid = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)
    (PROJETS / pid).mkdir()
    titre = str(corps.get("titre") or "").strip()[:100] or time.strftime("Rushes du %d/%m/%Y")
    ecrire(studio.nouveau_projet(pid, titre, str(corps.get("langue") or "fr"), str(corps.get("format") or "9:16")))
    return {"id": pid}


@app.post("/api/projets/{pid}/rushes")
async def recevoir_rush(pid: str, request: Request, nom: str = "rush.mp4"):
    p = _projet_rushes(pid)
    if p.get("etat") != "rushes_envoi":
        raise HTTPException(409, "Les rushes de ce projet sont déjà envoyés")
    ext = Path(nom).suffix.lower()
    if ext not in studio.EXTENSIONS:
        raise HTTPException(422, f"Format non pris en charge : {nom} (MP4, MOV, MKV, WEBM…)")
    k = len(p.get("rushes") or []) + 1
    cible = studio.dossier(pid) / f"brut-{k}-{secrets.token_hex(3)}{ext}"
    taille = 0
    try:
        with open(cible, "wb") as f:
            async for morceau in request.stream():
                taille += len(morceau)
                if taille > 20 * 1024 ** 3:
                    raise HTTPException(413, "Rush trop gros (20 Go maximum)")
                f.write(morceau)
        if taille < 1024:
            raise HTTPException(400, "Fichier vide")
    except BaseException:
        cible.unlink(missing_ok=True)
        raise
    with VERROU:
        p = lire(pid)
        p.setdefault("rushes", []).append({"fichier": cible.name, "nom": Path(nom).name[:120], "taille": taille})
        ecrire(p)
    return {"ok": True, "rushes": len(p["rushes"])}


@app.post("/api/projets/{pid}/rushes/lancer")
def lancer_rushes(pid: str):
    p = _projet_rushes(pid)
    if not p.get("rushes"):
        raise HTTPException(422, "Envoie au moins un rush")
    if p.get("etat") not in ("rushes_envoi", "erreur"):
        raise HTTPException(409, "Préparation déjà lancée")
    analyse.lancer(pid)
    return {"ok": True}


@app.post("/api/projets/{pid}/clips/{n}/studio")
def extrait_vers_studio(pid: str, n: int):
    """« Envoyer au studio » : un nouveau projet de rushes à partir de cet extrait (l'extrait d'origine reste intact)."""
    p = lire(pid)
    if p.get("type") != "parole" or p.get("origine") == "rushes":
        raise HTTPException(422, "Réservé aux vidéos YouTube parlées")
    c = trouver_clip(p, n)
    source = chemin_source(p)
    nouveau = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)
    (PROJETS / nouveau).mkdir()
    ecrire(studio.depuis_extrait(nouveau, p, c, source))
    analyse.lancer(nouveau)
    return {"id": nouveau}


@app.get("/api/projets/{pid}/rushes.mp4")
def video_rushes(pid: str, request: Request):
    _projet_rushes(pid)
    f = studio.fichier_rushes(pid)
    if not f.exists():
        raise HTTPException(404, "Rushes pas encore préparés")
    return _video_par_morceaux(f, request)


@app.get("/api/projets/{pid}/studio")
def voir_studio(pid: str):
    p = _projet_rushes(pid)
    return {"id": pid, "titre": p["titre"], "etat": p.get("etat"), "etape": analyse.ETAPES.get(p.get("etat")),
            "avancement": p.get("avancement"), "erreur": p.get("erreur"), "langue": p["langue"], "duree": p.get("duree"),
            "largeur": p.get("largeur"), "hauteur": p.get("hauteur"), "studio": p["studio"], "mots": p.get("mots") or [],
            "rushes": [{"nom": r["nom"], "taille": r["taille"]} for r in p.get("rushes", [])],
            "montage": p.get("montage"), "profils": studio.PROFILS, "gemini": bool(services.GEMINI_CLE), "depuis": p.get("depuis"),
            "clips": len(p.get("clips", []))}


@app.put("/api/projets/{pid}/studio")
def modifier_studio(pid: str, corps: dict = Body(...)):
    with VERROU:
        p = _projet_rushes(pid)
        st = p["studio"]
        if corps.get("profil") in studio.PROFILS:
            st["profil"] = corps["profil"]
        if "zoomAlterne" in corps:
            st["zoomAlterne"] = bool(corps["zoomAlterne"])
        if corps.get("format") in studio.FORMATS:
            st["format"] = corps["format"]
        par_id = {c["id"]: c for c in st["coupes"]}
        for cid, choix in (corps.get("choix") or {}).items():
            if cid in par_id:
                par_id[cid]["choix"] = choix if choix in ("couper", "garder") else None
        mots = p.get("mots") or []
        for m in corps.get("manuelles") or []:  # mots barrés à la main : {i, j}
            try:
                i, j = int(m["i"]), int(m["j"])
            except (KeyError, TypeError, ValueError):
                continue
            if 0 <= i <= j < len(mots):
                n = 1 + max([int(c["id"][1:]) for c in st["coupes"]] or [0])
                st["coupes"].append({"id": f"c{n}", "type": "manuel", "i": i, "j": j, "ia": None, "raison": "",
                                     "texte": " ".join(x["mot"] for x in mots[i:j + 1])[:200], "choix": "couper"})
        retirer = set(corps.get("retirer") or [])  # coupes manuelles annulées
        st["coupes"] = [c for c in st["coupes"] if not (c["type"] == "manuel" and c["id"] in retirer)]
        ecrire(p)
    return {"studio": st}


@app.post("/api/projets/{pid}/studio/monter")
def monter_studio(pid: str):
    p = _projet_rushes(pid)
    if p.get("etat") not in ("studio", "a_relire", "erreur"):
        raise HTTPException(409, "Le projet est en cours de préparation")
    if not p.get("mots"):
        raise HTTPException(409, "Rushes pas encore transcrits")
    if any(c.get("statut") in ("en_file", "rendu") for c in p.get("clips", [])):
        raise HTTPException(409, "Une vidéo de ce projet est en cours de création : attends la fin")
    try:
        studio.intervalles_gardes(p)
    except studio.ErreurService as e:
        raise HTTPException(422, str(e))
    modifier_projet(pid, montageDemande=True)
    analyse.lancer(pid)
    return {"ok": True}


# ---------------------------------------------------------------- vidéos « partition / piano roll » (enregistrement d'écran)
EXTENSIONS_ECRAN = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}


@app.post("/api/ecran")
async def creer_ecran(request: Request, titre: str = "", vue: str = "pianoroll", nom: str = "ecran.mp4", recette: str = ""):
    ext = Path(nom).suffix.lower()
    if ext not in EXTENSIONS_ECRAN:
        raise HTTPException(422, "Format non pris en charge (MP4, MOV, MKV, WEBM)")
    pid = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)
    d = PROJETS / pid
    d.mkdir()
    cible = d / f"source{ext}"
    taille = 0
    try:
        with open(cible, "wb") as f:
            async for morceau in request.stream():
                taille += len(morceau)
                if taille > 20 * 1024 ** 3:
                    raise HTTPException(413, "Fichier trop gros (20 Go maximum)")
                f.write(morceau)
        if taille < 1024:
            raise HTTPException(400, "Fichier vide")
        titre = (titre or Path(nom).stem).strip()[:100] or "Écran"
        try:
            p = ecran.nouveau_projet(pid, titre, cible.name, vue)
        except ValueError as e:
            raise HTTPException(422, str(e))
        r = recettes.trouver(recette) if recette else None
        if r:                                     # recette choisie à la création : style et découpage en plans
            c = p["clips"][0]
            c["ecran"] = ecran.nettoyer_reglages(recettes.appliquer(r, c, avec_plans=True, avec_titre=False), c["ecran"])
        ecrire(p)
    except BaseException:
        shutil.rmtree(d, ignore_errors=True)
        raise
    ecran.lancer_analyse(pid)
    return {"id": pid}


def _projet_ecran(pid: str) -> dict:
    p = lire(pid)
    if p.get("type") != "ecran":
        raise HTTPException(404)
    return p


@app.get("/api/projets/{pid}/ecran/image.jpg")
def image_ecran(pid: str, t: float = 0):
    """Image brute de l'enregistrement (960 px de large), pour régler la zone et pointer la tête de lecture."""
    import cv2
    p = _projet_ecran(pid)
    w, h = ecran.taille_analyse(p)
    img = next(ecran.images(ecran.fichier_source(pid, p), w, h, debut=max(0.0, min(p["duree"] - 0.1, t)), duree=0.3), None)
    if img is None:
        raise HTTPException(404, "Image introuvable")
    return Response(cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes(), media_type="image/jpeg",
                    headers={"Cache-Control": "max-age=3600"})


FPS_ = ecran.FPS


@app.get("/api/projets/{pid}/ecran/analyse")
def courbes_ecran(pid: str):
    """Résumé de l'analyse pour le graphique : tête de lecture, énergie et pages (600 points au plus)."""
    p = _projet_ecran(pid)
    ae = p["analyseEcran"]
    if ae.get("statut") != "pret":
        return {"pret": False}
    an = ecran.charger_analyse(pid)
    n = len(an["xs"])
    pas = max(1, n // 600)
    w = float(an["taille"][0])
    xs = an["xs"][::pas] / w
    # repères pour couper : changements de page, et montées nettes de la musique (au moins 2 s d'écart)
    e = an["energie"].astype(np.float32)
    monte = np.zeros_like(e)
    monte[:-FPS_] = e[FPS_:] - e[:-FPS_] if len(e) > FPS_ else 0
    montees = []
    for i in np.argsort(-monte):
        if monte[i] < 0.18 or len(montees) >= 40:
            break
        if all(abs(i - j) > 2 * FPS_ for j in montees):
            montees.append(int(i))
    reperes = sorted([{"t": round(int(i) / FPS_, 2), "type": "page"} for i in an["pages"]] +
                     [{"t": round((i + FPS_ // 2) / FPS_, 2), "type": "montee"} for i in montees], key=lambda r: r["t"])
    return {"pret": True, "fps": ecran.FPS, "pas": pas, "x": [None if np.isnan(v) else round(float(v), 4) for v in xs],
            "energie": [round(float(v), 3) for v in an["energie"][::pas]], "zone": [round(float(v), 4) for v in an["zone"]],
            "reperes": reperes}


@app.post("/api/projets/{pid}/ecran/analyse")
def relancer_analyse_ecran(pid: str, corps: dict = Body(default={})):
    """Corrige l'analyse : zone choisie à la main, tête de lecture pointée d'un clic, ou retour à l'automatique."""
    with VERROU:
        p = _projet_ecran(pid)
        ae = p["analyseEcran"]
        if ae.get("statut") == "analyse":
            raise HTTPException(409, "Analyse déjà en cours")
        if corps.get("automatique"):
            ae.update(zone=None, couleur=None)
        if "zone" in corps:
            z = corps["zone"]
            if z is None:
                ae["zone"] = None
            else:
                try:
                    x0, y0, x1, y1 = (max(0.0, min(1.0, float(v))) for v in z)
                except (TypeError, ValueError):
                    raise HTTPException(422, "Zone invalide")
                if x1 - x0 < 0.05 or y1 - y0 < 0.05:
                    raise HTTPException(422, "Zone trop petite")
                ae["zone"] = [round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)]
        ecrire(p)
    if isinstance(corps.get("clic"), dict):
        k = corps["clic"]
        try:
            couleur = ecran.couleur_au_clic(pid, float(k["t"]), float(k["x"]), float(k["y"]))
        except (KeyError, TypeError, ValueError) as e:
            raise HTTPException(422, f"Clic non pris en compte : {e}")
        with VERROU:
            p = lire(pid)
            p["analyseEcran"]["couleur"] = couleur
            ecrire(p)
    with VERROU:
        p = lire(pid)
        for c in p["clips"]:
            if c["statut"] in ("pret", "erreur"):
                c["statut"] = "a_relire"
        ecrire(p)
    ecran.lancer_analyse(pid)
    return lire(pid)["analyseEcran"]


@app.post("/api/projets/{pid}/ecran/extraits")
def nouvel_extrait_ecran(pid: str, corps: dict = Body(...)):
    """Nouvel extrait du même enregistrement : mêmes réglages de style que l'extrait « modele »."""
    with VERROU:
        p = _projet_ecran(pid)
        modele = next((c for c in p["clips"] if c["n"] == int(corps.get("modele", 0) or 0)), None)
        c = ecran.nouvel_extrait(p, float(corps.get("debut", 0)), float(corps.get("duree", 45)), modele)
        ecrire(p)
    return c


def _ecran_modifie(pid: str, n: int, reg: dict) -> dict:
    """Nouveaux réglages d'extrait ; la vidéo déjà créée est à refaire (sauf si une création est en cours)."""
    with VERROU:
        p = lire(pid)
        c = trouver_clip(p, n)
        c["ecran"] = reg
        if c["statut"] in ("pret", "erreur"):
            c["statut"] = "a_relire"
        ecrire(p)
    return c


@app.post("/api/projets/{pid}/clips/{n}/montage-auto")
def montage_automatique(pid: str, n: int, corps: dict = Body(...)):
    """Plans proposés d'après la musique (rythme : calme, equilibre, nerveux)."""
    p = _projet_ecran(pid)
    if (p.get("analyseEcran") or {}).get("statut") != "pret":
        raise HTTPException(409, "L'analyse de l'écran n'est pas terminée")
    c = trouver_clip(p, n)
    an = ecran.charger_analyse(pid)
    plans, resume = scenes.montage_auto(pid, p, an, c, str(corps.get("rythme", "equilibre")))
    c = _ecran_modifie(pid, n, ecran.nettoyer_reglages({"plans": plans}, c["ecran"]))
    return {**c, "analyseMusique": resume}


@app.get("/api/projets/{pid}/ecran/mesures")
def mesures_ecran(pid: str):
    """Premiers temps (mesures) : pour caler les coupes à la main et les afficher sur la frise."""
    import musique
    p = _projet_ecran(pid)
    if (p.get("analyseEcran") or {}).get("statut") != "pret":
        return {"pret": False}
    me, source, m = musique.mesures(pid, p, ecran.charger_analyse(pid), p["clips"][0]["ecran"])
    return {"pret": True, "source": source, "mesures": [round(float(x), 2) for x in me], "bpm": round(float(m["bpm"]), 1)}


@app.get("/api/recettes")
def liste_recettes():
    return recettes.liste()


@app.post("/api/recettes")
def creer_recette(corps: dict = Body(...)):
    p = _projet_ecran(str(corps.get("pid", "")))
    c = trouver_clip(p, int(corps.get("n", 1)))
    return recettes.depuis_extrait(str(corps.get("nom", "")), c)


@app.delete("/api/recettes/{rid}")
def supprimer_recette(rid: str):
    return recettes.supprimer(rid)


@app.post("/api/projets/{pid}/clips/{n}/recette")
def appliquer_recette(pid: str, n: int, corps: dict = Body(...)):
    r = recettes.trouver(str(corps.get("id", "")))
    if not r:
        raise HTTPException(404, "Recette introuvable")
    c = trouver_clip(_projet_ecran(pid), n)
    v = recettes.appliquer(r, c, bool(corps.get("plans", True)), bool(corps.get("titre", False)))
    return _ecran_modifie(pid, n, ecran.nettoyer_reglages(v, c["ecran"]))


@app.post("/api/projets/{pid}/ecran/brouillon")
async def lancer_brouillon(pid: str, request: Request):
    """Aperçu animé : une petite vidéo avec le son, autour de l'instant choisi ou sur tout l'extrait."""
    _projet_ecran(pid)
    corps = await request.json()
    try:
        return ecran.lancer_brouillon(pid, float(corps.get("debut", 0)), float(corps.get("duree", 8)), int(corps.get("n", 1)))
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.get("/api/projets/{pid}/ecran/brouillon")
def etat_brouillon(pid: str, n: int = 1):
    _projet_ecran(pid)
    return ecran.etat_brouillon(pid, n)


@app.get("/api/projets/{pid}/ecran/brouillons/{nom}")
def fichier_brouillon(pid: str, nom: str):
    _projet_ecran(pid)
    if not re.fullmatch(r"apercu-\d+-[0-9a-f]{8}\.mp4", nom):
        raise HTTPException(404)
    f = PROJETS / pid / "brouillons" / nom
    if not f.exists():
        raise HTTPException(404)
    return FileResponse(f, media_type="video/mp4", headers={"Cache-Control": "no-store"})


@app.post("/api/projets/{pid}/ecran/audio")
async def envoyer_mix(pid: str, request: Request, nom: str = "mix.wav", n: int = 1):
    """Ton mix (WAV, MP3, FLAC...) remplace le son de l'enregistrement. Le décalage est trouvé tout seul."""
    p = lire(pid)
    if p.get("type") != "ecran":
        raise HTTPException(404)
    ext = Path(nom).suffix.lower()
    if ext not in ecran.EXTENSIONS_AUDIO:
        raise HTTPException(422, "Format de son non pris en charge (WAV, MP3, FLAC, M4A, AIFF, OGG)")
    fichier = f"mix-{secrets.token_hex(3)}{ext}"
    dest = dossier(pid) / fichier
    taille = 0
    with open(dest, "wb") as sortie:
        async for morceau in request.stream():
            taille += len(morceau)
            if taille > 1024 * 1024 * 1024:
                sortie.close(); dest.unlink(missing_ok=True)
                raise HTTPException(413, "Fichier trop gros (1 Go au plus)")
            sortie.write(morceau)
    if taille < 1000 or not ecran.sonder_audio(dest):
        dest.unlink(missing_ok=True)
        raise HTTPException(422, "Son illisible")
    decalage, fiabilite = await asyncio.to_thread(ecran.aligner, ecran.fichier_source(pid, p), dest)
    with VERROU:
        p = lire(pid)
        anciens = {c["ecran"].get("audio") for c in p["clips"]} - {None, fichier}
        for c in p["clips"]:
            c["ecran"].update(audio=fichier, audioNom=Path(nom).name[:120], decalage=decalage if fiabilite >= 0.25 else 0.0,
                              decalageAuto={"valeur": decalage, "fiabilite": round(fiabilite, 2)})
            if c["statut"] in ("pret", "erreur"):
                c["statut"] = "a_relire"
        ecrire(p)
    for ancien in anciens:
        (dossier(pid) / ancien).unlink(missing_ok=True)
    return trouver_clip(p, n)


@app.delete("/api/projets/{pid}/ecran/audio")
def retirer_mix(pid: str, n: int = 1):
    with VERROU:
        p = lire(pid)
        anciens = {c["ecran"].get("audio") for c in p["clips"]} - {None}
        for c in p["clips"]:
            c["ecran"].update(audio=None, audioNom=None, decalage=0.0, decalageAuto=None)
            if c["statut"] in ("pret", "erreur"):
                c["statut"] = "a_relire"
        ecrire(p)
    for ancien in anciens:
        (dossier(pid) / ancien).unlink(missing_ok=True)
    return trouver_clip(p, n)


@app.get("/api/projets/{pid}/ecran/apercu.jpg")
def apercu_ecran(pid: str, t: float = 0, v: str = "", n: int = 1):
    _projet_ecran(pid)
    try:
        jpg = ecran.apercu(pid, t, n=n)
    except FileNotFoundError:
        raise HTTPException(409, "Analyse pas encore terminée")
    except ValueError as e:
        raise HTTPException(422, str(e))
    return Response(jpg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.exception_handler(HTTPException)
async def erreur_http(request: Request, exc: HTTPException):
    return JSONResponse({"erreur": exc.detail}, exc.status_code, headers=getattr(exc, "headers", None))
