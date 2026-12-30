"""Vidéos « partition / piano roll » : un enregistrement d'écran de n'importe quel logiciel (DAW ou éditeur de partition)
devient une vidéo où une caméra virtuelle suit la tête de lecture, zoome selon la musique et survole l'écran en 3D.

Analyse (une fois par vidéo, à 30 images/s, image réduite à 960 px de large) :
  1. couleur de la tête de lecture : repérée toute seule (une colonne fine qui se déplace d'une image à l'autre),
     ou donnée par un clic dans l'appli ;
  2. position de la tête de lecture à chaque image, zone utile de l'écran, changements de page ;
  3. ce qui joue autour de la tête de lecture (notes, encre) : la caméra vise là ;
  4. le son : énergie (zoom) et attaques (petites poussées).
Rendu : la trajectoire de la caméra est calculée à partir de l'analyse et des réglages, puis chaque image est
habillée (couleurs Seasons), vue en perspective, adoucie sur les bords, titrée, et encodée par ffmpeg.
"""
import json
import queue
import secrets
import subprocess
import threading
import time
import traceback
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import polices
import statique
from stockage import PROJETS, VERROU, ecrire, lire, modifier_clip, nouvelle_couverture, trouver_clip
import taches

FPS = 30
LARGEUR_ANALYSE = 960
HAUTEUR_TRAVAIL = 1440  # au-delà, l'image source est réduite avant le rendu (assez pour du 1080 x 1920)
VUES = {"pianoroll": "Piano roll", "partition": "Partition"}
FORMATS = {"9:16": (1080, 1920), "16:9": (1920, 1080)}
FOND, CREME, BRAISE = np.array([8, 12, 18.]), np.array([200, 227, 239.]), np.array([46, 122, 224.])
# teintes Seasons pour recolorer les notes (BGR) : braise, laiton, rouge brique, ambre, crème
PALETTE = np.array([[46, 122, 224], [39, 162, 201], [44, 67, 184], [70, 150, 232], [170, 205, 232]], np.float32)


def fichier_source(pid: str, p: dict | None = None) -> Path:
    p = p or lire(pid)
    return PROJETS / pid / p["fichierEcran"]


def fichier_analyse(pid: str) -> Path:
    return PROJETS / pid / "ecran-analyse.npz"


# ---------------------------------------------------------------- réglages
MODES = ("statique", "camera")
AMBIANCES = ("braise", "cendre", "sang")
CADRAGES = ("auto", "entier", "decoupe")


def reglages_par_defaut(titre: str) -> dict:
    return {"mode": "statique", "vue": "pianoroll", "style": "pose", "couleurs": "seasons", "format": "9:16", "titre": titre[:60],
            "sousTitre": "", "mouvement": 1.0, "zoom": 1.0, "flou": 0.6, "teteVisible": True,
            # style « Statique lumineux »
            "ambiance": "braise", "cadrage": "auto", "lueur": 1.0, "traine": 1.0, "respiration": False, "familles": [],
            # son : ton mix à la place du son de l'enregistrement (fichier envoyé à part), et son décalage
            "audio": None, "audioNom": None, "decalage": 0.0, "decalageAuto": None,
            # montage : liste de plans {t, scene, intensite, transition} ; None = un seul plan (le mode)
            "plans": None,
            # textes incrustés : [{t, duree, surtitre, texte, position}]
            "textes": [],
            # volume : « harmonise » = niveau ramené vers −14 LUFS (sans compression), « original » = tel quel
            "volume": "harmonise"}


def nettoyer_reglages(v: dict, base: dict) -> dict:
    r = dict(base)
    if r.get("vue") not in VUES:  # anciens projets (vue « conteneurs » retirée)
        r["vue"] = "pianoroll"
    if "mode" not in r:  # projets créés avant le style statique : ils gardent la caméra
        r["mode"] = "camera"
    for k, defaut in reglages_par_defaut("").items():
        r.setdefault(k, defaut)
    def nb(x, mini, maxi, defaut):
        try:
            return round(max(mini, min(maxi, float(x))), 3)
        except (TypeError, ValueError):
            return defaut
    if v.get("vue") in VUES: r["vue"] = v["vue"]
    if v.get("style") in ("pose", "energique"): r["style"] = v["style"]
    if v.get("couleurs") in ("seasons", "origine"): r["couleurs"] = v["couleurs"]
    if v.get("format") in FORMATS: r["format"] = v["format"]
    for k, n in (("titre", 60), ("sousTitre", 60)):
        if k in v: r[k] = str(v[k] or "")[:n]
    if "mouvement" in v: r["mouvement"] = nb(v["mouvement"], 0.3, 2.5, 1.0)
    if "zoom" in v: r["zoom"] = nb(v["zoom"], 0.5, 2.0, 1.0)
    if "flou" in v: r["flou"] = nb(v["flou"], 0.0, 1.0, 0.6)
    if "teteVisible" in v: r["teteVisible"] = bool(v["teteVisible"])
    if v.get("mode") in MODES: r["mode"] = v["mode"]
    if v.get("ambiance") in AMBIANCES: r["ambiance"] = v["ambiance"]
    if v.get("cadrage") in CADRAGES: r["cadrage"] = v["cadrage"]
    if "lueur" in v: r["lueur"] = nb(v["lueur"], 0.0, 2.0, 1.0)
    if "traine" in v: r["traine"] = nb(v["traine"], 0.3, 3.0, 1.0)
    if "respiration" in v: r["respiration"] = bool(v["respiration"])
    if "familles" in v and isinstance(v["familles"], list):
        coupes = sorted({round(nb(x, 0.02, 0.98, 0.5), 4) for x in v["familles"][:7]})
        r["familles"] = coupes
    if "decalage" in v: r["decalage"] = nb(v["decalage"], -3600, 3600, 0.0)
    if v.get("volume") in ("harmonise", "original"): r["volume"] = v["volume"]
    if "textes" in v:
        import incrustes
        r["textes"] = incrustes.nettoyer(v["textes"])
    if "plans" in v:
        import scenes
        r["plans"] = scenes.nettoyer_plans(v["plans"], "statique" if r["mode"] == "statique" else "camera")
    return r


def nouveau_projet(pid: str, titre: str, fichier: str, vue: str) -> dict:
    info = sonder(PROJETS / pid / fichier)
    duree = info["duree"]
    reg = reglages_par_defaut(titre)
    reg["vue"] = vue if vue in VUES else "pianoroll"
    clip = extrait(1, 0.0, duree, titre, reg)
    return {"id": pid, "creeLe": time.time(), "titre": titre, "type": "ecran", "fichierEcran": fichier,
            "duree": duree, "largeur": info["largeur"], "hauteur": info["hauteur"], "etat": "a_relire",
            "segments": [], "transcription": None, "clips": [clip],
            "analyseEcran": {"statut": "attente", "message": "En attente", "progression": 0, "zone": None, "zoneAuto": None,
                             "couleur": None, "couleurAuto": None, "pages": [], "suivi": 0.0}}


def extrait(n: int, debut: float, fin: float, titre: str, reg: dict) -> dict:
    """Un extrait (une vidéo) d'un enregistrement d'écran."""
    return {
        "n": n, "debut": round(debut, 3), "fin": round(fin, 3), "titre": titre[:100], "description": "",
        "statut": "a_relire", "progression": 0, "erreur": None, "message": None,
        "ecran": reg, "couverture": nouvelle_couverture(titre, fin - debut),
        "publication": {"reseaux": ["instagram", "youtube"], "date": None, "statut": None, "message": None},
        # champs attendus par le reste de l'appli (pas de sous-titres ici)
        "plans": [{"t": None, "cadrage": "centre", "x": 0.0, "y": 0.0, "zoom": 1.0}], "langueIncrustee": "aucune",
        "lignes": {"fr": [], "en": []},
    }


def nouvel_extrait(p: dict, debut: float, duree: float, modele: dict | None) -> dict:
    """Ajoute un extrait au projet : mêmes réglages de style que le modèle, un seul plan, sans textes."""
    import copy
    debut = max(0.0, min(float(debut), p["duree"] - 3))
    fin = min(p["duree"], debut + max(3.0, float(duree)))
    n = max((c["n"] for c in p["clips"]), default=0) + 1
    if modele:
        reg = copy.deepcopy(modele["ecran"])
        premier = (reg.get("plans") or [{"scene": "statique"}])[0]
        reg["plans"] = [{"t": None, "scene": premier.get("scene", "statique"), "intensite": premier.get("intensite", 1.0), "transition": "cut"}]
        reg["textes"] = []
    else:
        reg = reglages_par_defaut(p["titre"])
    c = extrait(n, debut, fin, f"{p['titre']} · extrait {n}", reg)
    p["clips"].append(c)
    return c


def sonder(f: Path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height:format=duration",
                        "-of", "json", str(f)], capture_output=True, text=True, timeout=60)
    d = json.loads(r.stdout or "{}")
    s = (d.get("streams") or [{}])[0]
    duree = float((d.get("format") or {}).get("duration") or 0)
    if not duree or not s.get("width"):
        raise ValueError("Fichier vidéo illisible : " + (r.stderr or "")[-300:])
    return {"duree": duree, "largeur": int(s["width"]), "hauteur": int(s["height"])}


# ---------------------------------------------------------------- lecture des images par ffmpeg
def images(f: Path, largeur: int, hauteur: int, debut: float = 0.0, duree: float | None = None, fps: float = FPS):
    """Images BGR redimensionnées, lues en continu (rapide, même en 4K)."""
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{debut:.3f}", "-i", str(f)]
    if duree is not None:
        cmd += ["-t", f"{duree:.3f}"]
    cmd += ["-vf", f"fps={fps},scale={largeur}:{hauteur}:flags=area", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    taille = largeur * hauteur * 3
    try:
        while True:
            brut = proc.stdout.read(taille)
            if len(brut) < taille:
                break
            yield np.frombuffer(brut, np.uint8).reshape(hauteur, largeur, 3)
    finally:
        proc.stdout.close()
        proc.kill()
        proc.wait()


def taille_analyse(p: dict) -> tuple[int, int]:
    h = int(round(LARGEUR_ANALYSE * p["hauteur"] / p["largeur"] / 2)) * 2
    return LARGEUR_ANALYSE, h


# ---------------------------------------------------------------- analyse
FILE: "queue.Queue[str]" = queue.Queue()


def cle(pid: str) -> str:
    return f"ecran:{pid}"


def lancer_analyse(pid: str) -> None:
    with VERROU:
        p = lire(pid)
        p["analyseEcran"].update(statut="attente", message="En attente", progression=0)
        ecrire(p)
    FILE.put(pid)


def _etat(pid: str, **champs) -> None:
    with VERROU:
        p = lire(pid)
        p["analyseEcran"].update(champs)
        ecrire(p)


def ouvrier() -> None:
    while True:
        pid = FILE.get()
        try:
            if (lire(pid).get("analyseEcran") or {}).get("statut") not in ("attente", "analyse"):
                continue  # annulée pendant qu'elle attendait, ou projet supprimé
        except Exception:
            continue
        with taches.tache(cle(pid)):
            erreur = None
            try:
                analyser(pid)
            except Exception as e:
                erreur = e
            annule = taches.annulee()
        if annule or erreur is None:
            continue  # annulée : la route d'annulation a déjà écrit l'état
        traceback.print_exception(erreur)
        try:
            _etat(pid, statut="erreur", message=f"Analyse impossible : {erreur}"[-500:])
        except Exception:
            pass


def demarrer() -> None:
    threading.Thread(target=ouvrier, daemon=True).start()
    for d in sorted(PROJETS.iterdir()) if PROJETS.exists() else []:
        try:
            p = json.loads((d / "projet.json").read_text("utf-8"))
        except Exception:
            continue
        if p.get("type") == "ecran" and (p.get("analyseEcran") or {}).get("statut") in ("attente", "analyse"):
            FILE.put(p["id"])


def _couleur_fond(img: np.ndarray) -> np.ndarray:
    ech = img[::8, ::8].reshape(-1, 3)
    q = (ech // 16).astype(np.int32)
    cles = q[:, 0] * 256 + q[:, 1] * 16 + q[:, 2]
    return np.median(ech[cles == np.bincount(cles).argmax()], axis=0)


def tolerance(couleur, fond) -> int:
    """Écart accepté autour de la couleur de la tête de lecture : assez serré pour ne pas confondre avec le fond."""
    d = float(np.abs(np.array(couleur, np.float32) - np.array(fond, np.float32)).sum())
    return int(np.clip(d * 0.45, 12, 40))


def _teinte(c) -> tuple[float, float]:
    c = np.asarray(c, np.float32)
    return float(c[..., 0] - c[..., 2]), float(c[..., 1] - c[..., 2])


def _apprendre_couleur(f: Path, w: int, h: int, duree: float) -> tuple[list | None, float]:
    """Couleur de la tête de lecture : une colonne fine qui apparaît entre deux images à 0,2 s d'écart.
    On ne garde que l'endroit où elle arrive (couleur différente du fond), pas celui qu'elle quitte."""
    echantillons, prec = [], None
    for i, img in enumerate(images(f, w, h, fps=5, duree=min(duree, 180))):
        if prec is not None:
            fond = _couleur_fond(img)
            diff = (np.abs(img.astype(np.int16) - prec).max(2) > 20)
            frac = diff.mean(0)
            cols = np.nonzero(frac >= 0.25)[0]
            if 0 < cols.size < 60:
                for groupe in np.split(cols, np.nonzero(np.diff(cols) > 1)[0] + 1):
                    if groupe.size > 6 or groupe[0] < 2 or groupe[-1] > w - 3:
                        continue  # bande large (défilement, fenêtre) : pas une tête de lecture
                    # dans le groupe, la colonne la plus contrastée avec le fond (le cœur du trait, pas son bord adouci)
                    meds = [np.median(img[diff[:, x], x], axis=0) for x in groupe]
                    ecarts = [float(np.abs(m - fond).sum()) for m in meds]
                    k = int(np.argmax(ecarts))
                    if ecarts[k] < 20:
                        continue  # endroit que la tête vient de quitter : c'est le fond
                    echantillons.append(meds[k])
        prec = img.astype(np.int16)
        if len(echantillons) > 400:
            break
    if len(echantillons) < 5:
        return None, 0.0
    e = np.array(echantillons)
    cases = (e // 16).astype(int)
    valeurs, comptes = np.unique(cases, axis=0, return_counts=True)
    meilleure = valeurs[comptes.argmax()]
    choisis = e[np.all(np.abs(cases - meilleure) <= 1, axis=1)]
    return [int(v) for v in np.median(choisis, axis=0)], float(comptes.max() / len(e))


def _masque_tete(img: np.ndarray, couleur, tol: int = 40, fond=None) -> np.ndarray:
    """Pixels de la couleur de la tête de lecture. Si elle est colorée (souvent bleue ou rouge), on compare surtout
    la teinte : les barres de mesure et les lignes grises, de même luminosité, ne passent pas.
    Une tête fine, une fois réduite, se mélange au fond sur deux pixels : si le fond est connu et bien distinct,
    on accepte aussi les pixels qui sont un mélange « fond + tête » (au moins 35 % de tête)."""
    c = np.array(couleur, np.int16)
    im = img.astype(np.int16)
    cb, cg = int(c[0] - c[2]), int(c[1] - c[2])
    if abs(cb) + abs(cg) >= 12:
        t = max(6, min(20, (abs(cb) + abs(cg)) // 2))
        teinte = np.abs(im[..., 0] - im[..., 2] - cb) + np.abs(im[..., 1] - im[..., 2] - cg)
        lum = np.abs(im.sum(2) - int(c.sum())) // 3
        m = (teinte < t) & (lum < 45)
    else:
        m = np.abs(im - c).sum(2) < tol
    if fond is not None:
        f = np.asarray(fond, np.float32)
        d = c.astype(np.float32) - f
        if np.abs(d).sum() >= 90:
            v = img.astype(np.float32) - f
            alpha = (v @ d) / float(d @ d)
            reste = np.abs(v - alpha[..., None] * d).sum(2)
            m |= (alpha > 0.35) & (alpha < 1.3) & (reste < max(18.0, 0.12 * float(np.abs(d).sum())))
    return m


def analyser(pid: str) -> None:
    p = lire(pid)
    f = fichier_source(pid, p)
    w, h = taille_analyse(p)
    ae = p["analyseEcran"]
    _etat(pid, statut="analyse", message="Recherche de la tête de lecture", progression=0.02)
    import statique
    statique.effacer_pages(pid)
    (PROJETS / pid / "mesures-ecran.npy").unlink(missing_ok=True)   # les mesures lues sur l'écran sont à refaire

    couleur = ae.get("couleur")
    if not couleur:
        couleur, confiance = _apprendre_couleur(f, w, h, p["duree"])
        _etat(pid, couleurAuto=couleur)

    n_total = max(1, int(p["duree"] * FPS))
    zone = ae.get("zone")  # [x0, y0, x1, y1] en fractions, choisie dans l'appli
    zx0, zy0, zx1, zy1 = (int(zone[0] * w), int(zone[1] * h), int(zone[2] * w), int(zone[3] * h)) if zone else (0, 0, w, h)

    premiere = next(images(f, w, h, debut=min(1.0, p["duree"] / 2), duree=0.2), None)
    fond0 = _couleur_fond(premiere) if premiere is not None else None
    tol = tolerance(couleur, fond0) if couleur and fond0 is not None else 40
    xs, hauts, bas, fond_echantillons, prec_petit, chgt = [], [], [], [], None, []
    for i, img in enumerate(images(f, w, h)):
        x = np.nan
        if couleur:
            m = _masque_tete(img[zy0:zy1, zx0:zx1], couleur, tol, fond0)
            col = m.sum(0)
            if col.size and col.max() >= max(12, 0.3 * (zy1 - zy0) * (0.6 if zone else 0.5)):
                xc = int(col.argmax())
                x = float(xc + zx0)
                lignes = np.nonzero(m[:, xc])[0]
                hauts.append(lignes.min() + zy0); bas.append(lignes.max() + zy0)
        xs.append(x)
        petit = cv2.resize(img[zy0 + (zy1 - zy0) // 20: zy1 - (zy1 - zy0) // 20, zx0 + (zx1 - zx0) // 8: zx1], (96, 54), interpolation=cv2.INTER_AREA).astype(np.int16)
        chgt.append(float(np.abs(petit - prec_petit).mean()) if prec_petit is not None else 0.0)
        prec_petit = petit
        if i % 15 == 0:
            fond_echantillons.append(img[::8, ::8].reshape(-1, 3))
        if i % 150 == 0:
            _etat(pid, message="Suivi de la tête de lecture", progression=round(0.05 + 0.6 * min(1, i / n_total), 3))
    n = len(xs)
    xs = np.array(xs, np.float32)
    suivi = float(np.mean(~np.isnan(xs))) if n else 0.0

    # zone utile : hauteur de la tête de lecture, largeur parcourue (sinon tout l'écran)
    if not zone:
        if len(hauts) > 10:
            y0a, y1a = float(np.percentile(hauts, 10)), float(np.percentile(bas, 90))
            ok = xs[~np.isnan(xs)]
            gx0, gx1 = float(np.percentile(ok, 1)), float(np.percentile(ok, 99))
            if gx1 - gx0 > 0.25 * w:
                gx0, gx1 = max(0.0, gx0 - 0.03 * w), min(float(w), gx1 + 0.06 * w)
            else:
                gx0, gx1 = 0.0, float(w)
            zone_auto = [gx0 / w, y0a / h, gx1 / w, y1a / h]
        else:
            zone_auto = [0.0, 0.0, 1.0, 1.0]
        zx0, zy0, zx1, zy1 = int(zone_auto[0] * w), int(zone_auto[1] * h), int(zone_auto[2] * w), int(zone_auto[3] * h)
    else:
        zone_auto = ae.get("zoneAuto")

    # couleur de fond de la zone (la plus fréquente)
    tout = np.concatenate(fond_echantillons) if fond_echantillons else np.zeros((1, 3), np.uint8)
    q = (tout // 16).astype(np.int32)
    cles = q[:, 0] * 256 + q[:, 1] * 16 + q[:, 2]
    dom = np.bincount(cles).argmax()
    fond = np.median(tout[cles == dom], axis=0)

    # trous de suivi bouchés, changements de page (la tête repart en arrière d'un coup)
    idx = np.arange(n)
    ok = ~np.isnan(xs)
    xs_plein = np.interp(idx, idx[ok], xs[ok]) if ok.any() else np.full(n, (zx0 + zx1) / 2)
    pages = []
    dernier = None
    for i in range(n):
        if ok[i]:
            if dernier is not None and xs[dernier] - xs[i] > 0.2 * w and i - dernier < FPS:
                pages.append(i)
            dernier = i
    chgt = np.array(chgt)
    for i in np.nonzero(chgt > 5)[0]:  # gros changement d'image (page tournée, vue déplacée) : fondu
        if all(abs(int(i) - q) > FPS for q in pages):
            pages.append(int(i))
    pages = sorted(set(pages))

    # ce qui joue autour de la tête de lecture : la caméra vise là
    _etat(pid, message="Repérage des notes", progression=0.7)
    focus = np.full(n, (zy0 + zy1) / 2, np.float32)
    activite = np.zeros(n, np.float32)
    for i, img in enumerate(images(f, w, h, fps=FPS / 3)):
        j = min(n - 1, i * 3)
        x = xs_plein[j]
        a, b = int(max(zx0, x - 0.02 * w)), int(min(zx1, x + 0.09 * w))
        if b - a < 4:
            continue
        r = img[zy0:zy1, a:b].astype(np.int16)
        m = np.abs(r - fond.astype(np.int16)).sum(2) > 70
        if couleur:
            m &= ~_masque_tete(img[zy0:zy1, a:b], couleur, tol + 10, fond)
        poids = m.sum(1).astype(np.float32)
        if poids.sum() > 3:
            focus[j:j + 3] = (poids * np.arange(zy0, zy1)).sum() / poids.sum()
            activite[j:j + 3] = poids.sum() / m.size
    # son
    _etat(pid, message="Écoute de la musique", progression=0.9)
    energie, attaques = analyse_son(f, n)

    np.savez_compressed(fichier_analyse(pid), xs=xs, xs_plein=xs_plein.astype(np.float32), focus=focus, activite=activite,
                        energie=energie, attaques=attaques, pages=np.array(pages, np.int32),
                        zone=np.array([zx0 / w, zy0 / h, zx1 / w, zy1 / h], np.float32), fond=fond.astype(np.float32),
                        couleur=np.array(couleur or [-1, -1, -1], np.float32), taille=np.array([w, h]), tol=np.array(tol))
    message = "Analyse terminée." if suivi > 0.3 else (
        "Tête de lecture introuvable : clique dessus dans l'image pour l'indiquer, puis relance l'analyse."
        if suivi < 0.05 else "Tête de lecture trouvée par moments seulement : vérifie la zone ou indique-la d'un clic.")
    _etat(pid, statut="pret", message=message, progression=1, zoneAuto=zone_auto if not zone else ae.get("zoneAuto"),
          pages=[round(i / FPS, 2) for i in pages], suivi=round(suivi, 3), images=n)


def analyse_son(f: Path, n: int) -> tuple[np.ndarray, np.ndarray]:
    pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", str(f), "-ac", "1", "-ar", "22050", "-f", "s16le", "-"],
                         capture_output=True, timeout=1800).stdout
    son = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768
    if son.size < 4096:
        return np.zeros(n, np.float32), np.zeros(n, bool)
    hop = 22050 / FPS
    energie, flux, prec = np.zeros(n, np.float32), np.zeros(n, np.float32), None
    fen = np.hanning(2048)
    for i in range(n):
        a = int(i * hop); seg = son[a:a + 2048]
        if len(seg) < 2048:
            break
        energie[i] = np.sqrt((seg ** 2).mean())
        sp = np.abs(np.fft.rfft(seg * fen))
        if prec is not None:
            flux[i] = np.maximum(sp - prec, 0).sum()
        prec = sp
    e = lisser(energie, int(FPS * 1.2))
    e = np.clip((e - np.percentile(e, 10)) / max(np.percentile(e, 95) - np.percentile(e, 10), 1e-6), 0, 1)
    fl = flux / max(np.percentile(flux, 99), 1e-6)
    att = (fl > 0.6) & (fl > np.roll(fl, 1)) & (fl >= np.roll(fl, -1))
    return e.astype(np.float32), att


def lisser(v: np.ndarray, s: int) -> np.ndarray:
    s = max(1, s)
    k = np.exp(-0.5 * (np.arange(-3 * s, 3 * s + 1) / s) ** 2); k /= k.sum()
    return np.convolve(np.pad(v, 3 * s, mode="edge"), k, "valid")


def couleur_au_clic(pid: str, t: float, fx: float, fy: float) -> list[int]:
    """Couleur sous le clic (fractions de l'image) : la colonne la plus proche qui ressemble à une ligne verticale."""
    p = lire(pid)
    w, h = taille_analyse(p)
    img = next(images(fichier_source(pid, p), w, h, debut=max(0.0, t), duree=0.5), None)
    if img is None:
        raise ValueError("Image introuvable à cet instant")
    x, y = int(fx * w), int(fy * h)
    y0, y1 = max(0, y - 30), min(h, y + 30)
    meilleure, score_max = img[y, x], -1
    for xx in range(max(1, x - 6), min(w - 1, x + 7)):  # la ligne la plus nette autour du clic
        c = img[y0:y1, xx].astype(np.int16)
        voisins = (img[y0:y1, xx - 1].astype(np.int16) + img[y0:y1, xx + 1].astype(np.int16)) / 2
        score = -np.abs(c - np.median(c, 0)).sum() / 4 + np.abs(c - voisins).sum()
        if score > score_max:
            score_max, meilleure = score, np.median(c, 0)
    return [int(v) for v in meilleure]


# ---------------------------------------------------------------- caméra
def parametres(reg: dict) -> dict:
    base = {"pianoroll": dict(zmin=1.25, zmax=1.85, suivi_y=0.65),
            "partition": dict(zmin=1.25, zmax=1.8, suivi_y=0.5)}.get(reg["vue"]) or dict(zmin=1.25, zmax=1.85, suivi_y=0.65)
    st = dict(pose=dict(raideur=2.2, punch=0.035, lacet=8.0, tangage=17.0, balancement=3.0, dzoom=0.0),
              energique=dict(raideur=4.0, punch=0.07, lacet=12.0, tangage=20.0, balancement=5.0, dzoom=0.15))[reg["style"]]
    m, z = reg["mouvement"], reg["zoom"]
    return dict(zmin=1 + (base["zmin"] + st["dzoom"] - 1) * z, zmax=1 + (base["zmax"] + st["dzoom"] - 1) * z,
                suivi_y=base["suivi_y"], raideur=st["raideur"], punch=st["punch"] * m, lacet=st["lacet"] * m,
                tangage=st["tangage"] * (0.5 + 0.5 * m), balancement=st["balancement"] * m)


def trajet(an: dict, reg: dict, i0: int, i1: int, sw: int, sh: int, W: int, H: int) -> np.ndarray:
    """Caméra image par image entre i0 et i1 (coordonnées de l'image de travail sw x sh)."""
    P = parametres(reg)
    aw, ah = an["taille"]
    kx, ky = sw / aw, sh / ah
    zx0, zy0, zx1, zy1 = an["zone"][0] * sw, an["zone"][1] * sh, an["zone"][2] * sw, an["zone"][3] * sh
    xs, fy, e, att = an["xs_plein"] * kx, an["focus"] * ky, an["energie"], an["attaques"]
    pages = set(int(x) for x in an["pages"])
    n = len(xs)
    dt = 1 / FPS
    cam = np.zeros((max(0, i1 - i0), 5), np.float32)
    j0 = min(max(0, i0), n - 1)
    cx, cy, vx, vy, zm, punch = xs[j0], fy[j0], 0.0, 0.0, P["zmin"], 0.0
    avance = 0.035 * sw
    for k, i in enumerate(range(i0, i1)):
        j = min(max(0, i), n - 1)
        if j in pages:
            cx, cy, vx, vy = xs[j] + avance, fy[j], 0.0, 0.0
        raid = P["raideur"] * (0.7 + 0.6 * e[j]); amort = 2 * np.sqrt(raid)
        vx += (raid * (xs[j] + avance * (1 + e[j]) - cx) - amort * vx) * dt; cx += vx * dt
        vy += (raid * P["suivi_y"] * (fy[j] - cy) - amort * 0.7 * vy) * dt; cy += vy * dt
        if att[j]:
            punch = P["punch"]
        punch *= np.exp(-dt / 0.35)
        zm += ((P["zmin"] + (P["zmax"] - P["zmin"]) * e[j]) - zm) * dt / 1.5
        z = zm + punch
        demi_l, demi_h = W * sh / (z * H) / 2, sh / z / 2
        cxb = float(np.clip(cx, zx0 + demi_l, zx1 - demi_l)) if zx1 - zx0 > 2 * demi_l else (zx0 + zx1) / 2
        cyb = float(np.clip(cy, zy0 + demi_h * 0.85, zy1 - demi_h * 0.85)) if zy1 - zy0 > 1.7 * demi_h else (zy0 + zy1) / 2
        bal = P["balancement"] * (0.5 + e[j]) * np.sin(2 * np.pi * i / (FPS * 9))
        cam[k] = (cxb, cyb, z, np.clip(vx / (45 * sw / 1280), -1, 1) * P["lacet"] + bal, P["tangage"] * (0.85 + 0.3 * e[j]))
    return cam


def homographie(cx, cy, zoom, lacet, tangage, sh, W, H):
    foc = 1.3 * max(W, H)
    a, b = np.radians(tangage), np.radians(lacet)
    Rx = np.array([[1, 0, 0], [0, np.cos(a), -np.sin(a)], [0, np.sin(a), np.cos(a)]])
    Ry = np.array([[np.cos(b), 0, np.sin(b)], [0, 1, 0], [-np.sin(b), 0, np.cos(b)]])
    R = Ry @ Rx
    d = foc * sh / (zoom * H)
    T = np.array([cx, cy, 0.0]) - R.T @ np.array([0, 0, d])
    K = np.array([[foc, 0, W / 2], [0, foc, H / 2], [0, 0, 1]])
    M = K @ np.column_stack([R[:, 0], R[:, 1], -R @ T])
    return M / M[2, 2]


# ---------------------------------------------------------------- habillage
class Habillage:
    """Tout ce qui ne change pas d'une image à l'autre, préparé une fois."""

    def __init__(self, reg: dict, an: dict, sw: int, sh: int):
        self.reg = reg
        self.W, self.H = W, H = FORMATS[reg["format"]]
        self.sw, self.sh = sw, sh
        kx = sw / an["taille"][0]
        self.zone = (int(an["zone"][0] * sw), int(an["zone"][1] * sh), int(an["zone"][2] * sw), int(an["zone"][3] * sh))
        self.couleur = None if an["couleur"][0] < 0 else an["couleur"]
        self.tol = int(an["tol"]) if "tol" in an else 40
        self.fond_src = an["fond"]
        self.kx = kx
        lum_fond = float(cv2.cvtColor(np.uint8([[an["fond"]]]), cv2.COLOR_BGR2GRAY)[0, 0])
        # écart de luminosité au fond -> brun nuit (fond) ... crème (contraste fort), que le fond soit clair ou sombre
        ecart = np.abs(np.arange(256) - lum_fond)
        t = np.clip(ecart / max(1.0, max(lum_fond, 255 - lum_fond) * 0.75), 0, 1)
        self.lut = (FOND[None] * (1 - t[:, None]) + CREME[None] * t[:, None]).astype(np.uint8)
        # teinte -> couleur Seasons (notes et blocs MIDI)
        teintes = np.arange(180)
        self.lut_teinte = PALETTE[((teintes + 8) // 36) % len(PALETTE)]
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        vign = 1 - 0.55 * np.clip(((xx - W / 2) / (W * 0.75)) ** 2 + ((yy - H / 2) / (H * 0.62)) ** 2, 0, 1)
        self.vign = np.repeat((vign * 255).astype(np.uint8)[..., None], 3, 2)
        bas = (W * 0.5, H * 1.05) if H > W else (W * 0.5, H * 1.1)
        lueur = np.exp(-(((xx - bas[0]) / (W * 0.6)) ** 2 + ((yy - bas[1]) / (H * 0.35)) ** 2))[..., None] * BRAISE * 0.18
        self.lueur = np.clip(lueur, 0, 255).astype(np.uint8)
        axe = yy if H >= W else yy  # flou de profondeur en haut et en bas
        f = reg["flou"]
        self.m_flou = (0.75 * f * np.clip((np.abs(axe - H * 0.5) - H * (0.42 - 0.12 * f)) / (H * 0.22), 0, 1)).astype(np.float32)
        self.m_net = (1 - self.m_flou).astype(np.float32)
        self.flou_actif = f > 0.01
        self._textes()

    def _textes(self):
        W, H, reg = self.W, self.H, self.reg
        calque = Image.new("RGBA", (W, H), (0, 0, 0, 0)); dr = ImageDraw.Draw(calque)
        titre_p = ImageFont.truetype(str(polices.fichier_ou_secours("imfellenglishsc", 400)), 72 if H > W else 60)
        machine = lambda t: ImageFont.truetype(str(polices.fichier_ou_secours("specialelite", 400)), t)
        haut = 150 if H > W else 90
        if reg["titre"]:
            dr.text((W / 2, haut), " ".join(reg["titre"].upper()) if len(reg["titre"]) <= 12 else reg["titre"].upper(),
                    font=titre_p, fill=(239, 227, 200, 240), anchor="mm")
        if reg["sousTitre"]:
            dr.text((W / 2, haut + (82 if H > W else 66)), reg["sousTitre"].upper(), font=machine(30 if H > W else 26),
                    fill=(224, 122, 46, 240), anchor="mm")
        dr.text((W / 2, H - (120 if H > W else 60)), "SEASONSNOVEL.COM", font=machine(26 if H > W else 22),
                fill=(181, 156, 128, 210), anchor="mm")
        a = np.array(calque)
        lignes = np.nonzero(a[..., 3].max(1))[0]
        self.textes = []
        if lignes.size:  # on ne mélange que les bandes qui portent du texte
            groupes = np.split(lignes, np.nonzero(np.diff(lignes) > 1)[0] + 1)
            for g in groupes:
                y0, y1 = int(g[0]), int(g[-1]) + 1
                self.textes.append((y0, y1, a[y0:y1, :, 2::-1].astype(np.float32), a[y0:y1, :, 3:].astype(np.float32) / 255))

    def styliser(self, img: np.ndarray) -> np.ndarray:
        reg = self.reg
        if self.couleur is not None:  # la tête de lecture d'origine disparaît : on la redessine nous-mêmes
            m = _masque_tete(img, self.couleur, self.tol + 6, self.fond_src)
            if m.any():
                img = img.copy(); img[m] = self.fond_src.astype(np.uint8)
        if reg["couleurs"] == "origine" and reg["vue"] == "partition":
            return img
        gris = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        base = self.lut[gris]
        if reg["vue"] == "partition":
            return base
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
        s = np.clip((hsv[..., 1].astype(np.float32) - 60) / 80, 0, 1)
        s *= np.clip((hsv[..., 2].astype(np.float32) - 40) / 60, 0, 1)
        if not s.any():
            return base
        if reg["couleurs"] == "seasons":
            note = self.lut_teinte[hsv[..., 0]] * (0.55 + 0.45 * hsv[..., 2:3].astype(np.float32) / 255)
        else:
            note = img.astype(np.float32)
        s = s[..., None]
        return (base * (1 - s) + note * s).astype(np.uint8)

    def image(self, src: np.ndarray, cam, x_tete: float | None) -> np.ndarray:
        """src : image de travail (sw x sh). cam : (cx, cy, zoom, lacet, tangage)."""
        W, H, sw, sh = self.W, self.H, self.sw, self.sh
        x0, y0, x1, y1 = self.zone
        M = homographie(*cam, sh, W, H)
        # partie de l'image source réellement vue (on n'habille que celle-là)
        coins = cv2.perspectiveTransform(np.float32([[[0, 0], [W, 0], [0, H], [W, H]]]), np.linalg.inv(M))[0]
        a0 = int(np.clip(coins[:, 0].min() - 8, 0, sw)); a1 = int(np.clip(coins[:, 0].max() + 8, 0, sw))
        b0 = int(np.clip(coins[:, 1].min() - 8, 0, sh)); b1 = int(np.clip(coins[:, 1].max() + 8, 0, sh))
        a0, a1, b0, b1 = max(a0, x0), min(a1, x1), max(b0, y0), min(b1, y1)
        fond = tuple(int(c) for c in FOND)
        if a1 - a0 < 4 or b1 - b0 < 4:
            v = np.full((H, W, 3), fond, np.uint8)
        else:
            roi = self.styliser(src[b0:b1, a0:a1])
            if x_tete is not None and self.reg["teteVisible"] and a0 <= x_tete < a1:
                xt = int(round(x_tete - a0))
                halo = roi.copy()
                cv2.line(halo, (xt, 0), (xt, b1 - b0), tuple(int(c) for c in BRAISE), max(5, int(7 * sh / 720)))
                roi = cv2.addWeighted(cv2.GaussianBlur(halo, (0, 0), 4 * sh / 720), 0.45, roi, 0.55, 0)
                cv2.line(roi, (xt, 0), (xt, b1 - b0), tuple(int(c) for c in BRAISE), max(2, int(2 * sh / 720)), cv2.LINE_AA)
            T = np.array([[1, 0, a0], [0, 1, b0], [0, 0, 1]], np.float64)
            v = cv2.warpPerspective(roi, M @ T, (W, H), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=fond)
        if self.flou_actif:
            flou = cv2.resize(cv2.GaussianBlur(cv2.resize(v, (W // 4, H // 4), interpolation=cv2.INTER_AREA), (0, 0), 2), (W, H))
            v = cv2.blendLinear(v, flou, self.m_net, self.m_flou)
        v = cv2.add(cv2.multiply(v, self.vign, scale=1 / 255), self.lueur)
        for y0t, y1t, txt, al in self.textes:
            v[y0t:y1t] = (v[y0t:y1t] * (1 - al) + txt * al).astype(np.uint8)
        return v


def charger_analyse(pid: str) -> dict:
    f = fichier_analyse(pid)
    if not f.exists():
        raise FileNotFoundError("Analyse pas encore faite")
    with np.load(f) as d:
        return {k: d[k] for k in d.files}


def taille_travail(p: dict) -> tuple[int, int]:
    sh = min(p["hauteur"], HAUTEUR_TRAVAIL)
    sh -= sh % 2
    sw = int(round(p["largeur"] * sh / p["hauteur"] / 2)) * 2
    return sw, sh


# ---------------------------------------------------------------- aperçu et rendu
def _textes(reg: dict) -> list:
    from types import SimpleNamespace
    W, H = FORMATS[reg["format"]]
    ns = SimpleNamespace(W=W, H=H, reg=reg)
    Habillage._textes(ns)
    return ns.textes


def apercu(pid: str, t: float, largeur: int = 540, n: int = 1) -> bytes:
    """Image de la vidéo finale à l'instant t, avec le plan (scène) en cours à cet instant."""
    import scenes
    p = lire(pid)
    c = trouver_clip(p, n)
    import incrustes
    img, W, H = scenes.image_a(pid, p, c, charger_analyse(pid), t)
    t = max(c["debut"], min(c["fin"] - 0.05, t))
    img = incrustes.Incrustes(c["ecran"], W, H).appliquer(img, t)
    h = int(round(largeur * H / W))
    return cv2.imencode(".jpg", cv2.resize(img, (largeur, h), interpolation=cv2.INTER_AREA), [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()


def image_finale(pid: str, t: float, n: int = 1) -> np.ndarray:
    """Image de la vidéo finale (pour la couverture) à t secondes du début de l'extrait."""
    from rendu import image_video, video_finale
    return image_video(video_finale(pid, n), max(0.0, t))


def fichier_mix(pid: str, reg: dict) -> Path | None:
    f = PROJETS / pid / reg["audio"] if reg.get("audio") else None
    return f if f and f.exists() else None


# Instagram refuse les Reels de plus de 300 Mo envoyés par l'API (le chemin de Postiz) : on vise 280 Mo au plus,
# et 12 Mbit/s au plus de toute façon (largement assez en 1080 x 1920 ; le grain et les cendres sinon font exploser le poids).
POIDS_MAX = 280 * 1000 * 1000
DEBIT_PLAFOND = 12000  # kbit/s


def debit_max(duree: float) -> int:
    """Débit vidéo maximal (kbit/s) pour rester sous POIDS_MAX, son AAC 192 kbit/s compris, avec 8 % de marge."""
    budget = POIDS_MAX * 8 / max(1.0, duree) / 1000 * 0.92 - 192
    return int(max(1500, min(DEBIT_PLAFOND, budget)))


def alleger_si_besoin(f: Path, duree: float) -> None:
    """Filet de sécurité : si la vidéo dépasse encore POIDS_MAX, on la réencode à débit fixe juste en dessous."""
    if f.stat().st_size <= POIDS_MAX:
        return
    kb = int(max(1000, (POIDS_MAX * 8 / max(1.0, duree) / 1000) * 0.85 - 192))
    tmp = f.with_name(f.stem + ".leger.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(f), "-c:v", "libx264", "-preset", "veryfast", "-b:v", f"{kb}k",
                    "-maxrate", f"{kb}k", "-bufsize", f"{2 * kb}k", "-pix_fmt", "yuv420p", "-c:a", "copy",
                    "-movflags", "+faststart", str(tmp)], check=True, capture_output=True, timeout=3600)
    tmp.replace(f)


def _entree_audio(pid: str, p: dict, c: dict) -> tuple[list, list]:
    """Arguments ffmpeg du son de l'extrait (le mix envoyé, décalé, sinon le son de l'enregistrement) et filtres de calage."""
    duree = c["fin"] - c["debut"]
    reg = c["ecran"]
    mix = fichier_mix(pid, reg)
    if mix:
        debut = c["debut"] + float(reg.get("decalage") or 0)
        if debut >= 0:
            return ["-ss", f"{debut:.3f}", "-t", f"{duree:.3f}", "-i", str(mix)], []
        # le mix commence après le début de l'extrait : silence devant
        return ["-t", f"{duree + debut:.3f}", "-i", str(mix)], [f"adelay={int(round(-debut * 1000))}:all=1,apad"]
    return ["-ss", f"{c['debut']:.3f}", "-t", f"{duree:.3f}", "-i", str(fichier_source(pid, p))], []


def reglage_volume(pid: str, p: dict, c: dict) -> dict | None:
    """Gain du volume harmonisé, mesuré sur tout l'extrait (le même pour l'aperçu animé et la vidéo)."""
    import volume
    return volume.reglage(_entree_audio(pid, p, c)[0], c["ecran"].get("volume"))


def _commande_encodage(pid: str, p: dict, c: dict, W: int, H: int, sortie: Path, fps: int = FPS, rapide: bool = False,
                       vol: dict | None = None) -> list:
    """ffmpeg : images en entrée standard + son de l'extrait, au volume harmonisé si demandé."""
    import volume
    duree = c["fin"] - c["debut"]
    audio, filtres = _entree_audio(pid, p, c)
    filtres += volume.filtres(vol)
    filtres.append(f"afade=t=out:st={max(0, duree - 0.6):.3f}:d=0.6")
    video = (["-preset", "ultrafast", "-crf", "30", "-tune", "zerolatency"] if rapide else
             ["-preset", "veryfast", "-crf", "20", "-maxrate", f"{debit_max(duree)}k", "-bufsize", f"{2 * debit_max(duree)}k"])
    return ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
            *audio, "-map", "0:v", "-map", "1:a?", "-c:v", "libx264", *video, "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-af", ",".join(filtres), "-shortest", "-movflags", "+faststart", str(sortie)]


def rendre(pid: str, n: int) -> None:
    """Rendu de l'extrait : les plans s'enchaînent (scènes et transitions), avec un fondu aux changements de page."""
    import scenes
    from rendu import video_finale
    p = lire(pid)
    c = trouver_clip(p, n)
    an = charger_analyse(pid)
    ctx = scenes.Contexte(pid, p, c, an)
    montage = scenes.Montage(ctx)
    import incrustes
    textes_incrustes = incrustes.Incrustes(c["ecran"], ctx.W, ctx.H)
    i0, i1 = int(round(c["debut"] * FPS)), int(round(c["fin"] * FPS))
    total = max(1, i1 - i0)
    if scenes.scenes_utilisees(c) - {"camera"}:  # pages propres d'abord (le plus long au premier rendu)
        segs = sorted({statique.segment(an, i) for i in range(i0, i1, 5)} | {statique.segment(an, max(i0, i1 - 1))})
        for k, s in enumerate(segs):
            modifier_clip(pid, n, progression=round(0.1 * k / len(segs), 3), message=f"Préparation des pages ({k + 1}/{len(segs)})")
            ctx.page(s)
    sortie = video_finale(pid, n)
    tmp = sortie.with_name(sortie.stem + ".partiel.mp4")
    modifier_clip(pid, n, message="Mesure du volume")
    vol = reglage_volume(pid, p, c)
    modifier_clip(pid, n, volumeInfo=vol)
    enc = subprocess.Popen(_commande_encodage(pid, p, c, ctx.W, ctx.H, tmp, vol=vol), stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    prec, prec_page, fige, fondu = None, None, None, 0
    try:
        for k in range(total):
            i = i0 + k
            v = montage.image(i, k)
            page_i = statique.segment(an, i)
            if prec_page is not None and page_i != prec_page:   # la page de l'enregistrement change : fondu enchaîné
                fige, fondu = prec, 10
            if fondu > 0:
                v = cv2.addWeighted(fige, fondu / 11, v, 1 - fondu / 11, 0); fondu -= 1
            prec, prec_page = v, page_i
            v = textes_incrustes.appliquer(v, i / FPS)     # après le fondu de page : le texte ne clignote pas
            if k < 12:
                v = cv2.addWeighted(v, (k + 1) / 13, np.zeros_like(v), 0, 0)
            enc.stdin.write(np.ascontiguousarray(v).tobytes())
            if k % 30 == 0:
                pc = 0.1 + 0.9 * k / total
                plan = scenes.NOMS[montage.decoupe[montage.numero(i)][2]["scene"]]
                modifier_clip(pid, n, progression=round(pc, 3), message=f"Création de la vidéo ({int(100 * pc)} %, {plan})")
        enc.stdin.close()
        err = enc.stderr.read().decode(errors="ignore")
        if enc.wait() != 0:
            raise RuntimeError("ffmpeg : " + err[-400:])
    except Exception:
        enc.kill()
        tmp.unlink(missing_ok=True)
        raise
    alleger_si_besoin(tmp, total / FPS)
    tmp.replace(sortie)


# ---------------------------------------------------------------- son : ton mix à la place du son de l'enregistrement
EXTENSIONS_AUDIO = {".wav", ".mp3", ".flac", ".m4a", ".aac", ".ogg", ".aif", ".aiff"}
TAUX_ENVELOPPE = 50  # valeurs par seconde


def _enveloppe(f: Path) -> np.ndarray:
    pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", str(f), "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                         capture_output=True, timeout=1800).stdout
    son = np.abs(np.frombuffer(pcm, np.int16).astype(np.float32))
    pas = 8000 // TAUX_ENVELOPPE
    son = son[: len(son) // pas * pas].reshape(-1, pas).mean(1)
    e = np.log1p(son)
    e = np.diff(e, prepend=e[:1])            # les variations (attaques) s'alignent mieux que le niveau
    return np.maximum(e, 0)


def aligner(enregistrement: Path, mix: Path) -> tuple[float | None, float]:
    """Décalage (s) tel que le son de l'enregistrement à l'instant t corresponde au mix à t + décalage, et sa fiabilité (0-1)."""
    a, b = _enveloppe(enregistrement), _enveloppe(mix)
    if a.size < TAUX_ENVELOPPE * 3 or b.size < TAUX_ENVELOPPE * 3 or not a.any() or not b.any():
        return None, 0.0
    a = (a - a.mean()) / (a.std() + 1e-6); b = (b - b.mean()) / (b.std() + 1e-6)
    n = 1 << int(np.ceil(np.log2(a.size + b.size)))
    corr = np.fft.irfft(np.fft.rfft(b, n) * np.conj(np.fft.rfft(a, n)), n)   # corr[k] = somme a[t] b[t + k]
    corr = np.concatenate([corr[-(a.size - 1):], corr[:b.size]])            # k de -(len a - 1) à len b - 1
    k = int(np.argmax(corr))
    decalage = (k - (a.size - 1)) / TAUX_ENVELOPPE
    pic = corr[k] / min(a.size, b.size)
    return round(decalage, 2), float(np.clip(pic / 0.5, 0, 1))


def sonder_audio(f: Path) -> bool:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_name", "-of", "csv=p=0", str(f)],
                       capture_output=True, text=True, timeout=60)
    return bool(r.stdout.strip())



# ---------------------------------------------------------------- aperçu animé (brouillon basse définition, avec le son)
ECHELLE_BROUILLON = 0.4       # 432 x 768 en 9:16
FPS_BROUILLON = 15
_BROUILLONS: dict[str, dict] = {}
_VERROU_BROUILLONS = threading.Lock()


def etat_brouillon(pid: str, n: int = 1) -> dict:
    with _VERROU_BROUILLONS:
        return dict(_BROUILLONS.get(f"{pid}:{n}") or {"statut": None})


def _maj_brouillon(cle: str, jeton: str, **champs) -> bool:
    """Met à jour l'état ; renvoie False si une demande plus récente a remplacé celle-ci."""
    with _VERROU_BROUILLONS:
        e = _BROUILLONS.get(cle)
        if not e or e["jeton"] != jeton:
            return False
        e.update(champs)
        return True


def _clip_fenetre(c: dict, a: float, b: float) -> dict:
    """L'extrait réduit à [a, b] : le plan en cours à l'instant a devient le premier plan."""
    import copy
    import scenes
    c2 = copy.deepcopy(c)
    plans = scenes.plans_du_clip(c)
    actif = 0
    for k, pl in enumerate(plans):
        if k and pl["t"] <= a:
            actif = k
    premier = dict(plans[actif], t=None, transition="cut")
    c2["ecran"]["plans"] = [premier] + [pl for pl in plans[actif + 1:] if a + 0.3 < pl["t"] < b - 0.3]
    c2["debut"], c2["fin"] = a, b
    return c2


def lancer_brouillon(pid: str, debut: float, duree: float, n: int = 1) -> dict:
    p = lire(pid)
    c = trouver_clip(p, n)
    if (p.get("analyseEcran") or {}).get("statut") != "pret":
        raise ValueError("L'analyse de l'écran n'est pas terminée")
    a = max(c["debut"], min(c["fin"] - 1.0, debut))
    b = min(c["fin"], a + max(1.0, duree))
    jeton = secrets.token_hex(4)
    with _VERROU_BROUILLONS:
        _BROUILLONS[f"{pid}:{n}"] = {"jeton": jeton, "statut": "calcul", "progression": 0.0, "debut": round(a, 2), "fin": round(b, 2),
                            "fichier": None, "message": "Préparation…", "depuis": time.time()}
    threading.Thread(target=_brouillon, args=(pid, jeton, a, b, n), daemon=True).start()
    return etat_brouillon(pid, n)


def _brouillon(pid: str, jeton: str, a: float, b: float, n: int = 1) -> None:
    import incrustes
    import scenes
    enc = None
    try:
        p = lire(pid)
        cle = f"{pid}:{n}"
        complet = trouver_clip(p, n)
        vol = reglage_volume(pid, p, complet)          # même gain que la vidéo finale
        c = _clip_fenetre(complet, a, b)
        an = charger_analyse(pid)
        ctx = scenes.Contexte(pid, p, c, an, ECHELLE_BROUILLON)
        montage = scenes.Montage(ctx)
        textes = incrustes.Incrustes(c["ecran"], ctx.W, ctx.H)
        i0, i1 = int(round(a * FPS)), int(round(b * FPS))
        if scenes.scenes_utilisees(c) - {"camera"}:
            segs = sorted({statique.segment(an, i) for i in range(i0, i1, 5)} | {statique.segment(an, max(i0, i1 - 1))})
            for k, s in enumerate(segs):
                if not _maj_brouillon(cle, jeton, message=f"Préparation des pages ({k + 1}/{len(segs)})"):
                    return
                ctx.page(s)
        dossier_b = PROJETS / pid / "brouillons"
        dossier_b.mkdir(exist_ok=True)
        sortie = dossier_b / f"apercu-{n}-{jeton}.mp4"
        enc = subprocess.Popen(_commande_encodage(pid, p, c, ctx.W, ctx.H, sortie, FPS_BROUILLON, rapide=True, vol=vol),
                               stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        pas = FPS // FPS_BROUILLON
        total = max(1, i1 - i0)
        for j in range(total):
            i = i0 + j
            if j % pas:
                montage.avancer(i)
                continue
            v = textes.appliquer(montage.image(i, j), i / FPS)
            enc.stdin.write(np.ascontiguousarray(v).tobytes())
            if j % (pas * 6) == 0 and not _maj_brouillon(cle, jeton, progression=round(j / total, 3),
                                                         message=f"Calcul de l'aperçu ({int(100 * j / total)} %)"):
                enc.kill()
                sortie.unlink(missing_ok=True)
                return
        enc.stdin.close()
        err = enc.stderr.read().decode(errors="ignore")
        if enc.wait() != 0:
            raise RuntimeError("ffmpeg : " + err[-300:])
        if _maj_brouillon(cle, jeton, statut="pret", progression=1.0, fichier=sortie.name, message=None):
            for vieux in dossier_b.glob(f"apercu-{n}-*.mp4"):          # on ne garde que le dernier aperçu
                if vieux.name != sortie.name:
                    vieux.unlink(missing_ok=True)
        else:
            sortie.unlink(missing_ok=True)
    except Exception as e:
        if enc:
            enc.kill()
        traceback.print_exc()
        _maj_brouillon(f"{pid}:{n}", jeton, statut="erreur", message=str(e)[:300])
