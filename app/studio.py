"""Studio de rushes : des vidéos tournées à la main, montées par le texte, qui deviennent ensuite un projet comme
les autres (sous-titres, cadrage, ambiance, stickers, Postiz).

1. Les rushes envoyés (dans l'ordre du montage) sont convertis une fois en 1080p H.264, 30 images/s, couleurs SDR,
   puis mis bout à bout dans `rushes.mp4`.
2. Whisper les transcrit mot à mot (avec les hésitations).
3. L'appli repère les coupes possibles : silences, tics de langage, mots répétés (faux départs). Gemini lit le texte
   et dit pour chacune « couper » ou « garder », avec une raison. L'utilisateur tranche.
4. « Créer le montage » assemble ce qui reste dans `montage.mp4`, qui devient la vidéo du projet. Refaire le montage
   plus tard recale les réglages déjà faits (sous-titres, plans, stickers) sur le nouveau montage.
"""
import json
import math
import re
import shutil
import subprocess
import time
import unicodedata
from pathlib import Path

import numpy as np

import services
from services import ErreurService
from stockage import PROJETS, VERROU, ecrire, lire, modifier_projet

FPS = 30
SR = 48000
ECH_PAR_IMAGE = SR // FPS
PROFILS = {  # pauses coupées à partir de `seuil` secondes, en gardant `marge` secondes autour des mots
    "doux": {"seuil": 0.8, "marge": 0.25},
    "dynamique": {"seuil": 0.45, "marge": 0.12},
    "nerveux": {"seuil": 0.3, "marge": 0.08},
}
SEUIL_MINI = min(x["seuil"] for x in PROFILS.values())
FORMATS = ("9:16", "16:9")
EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi", ".mts", ".3gp"}
TICS_PURS = {"euh", "heu", "euhm", "euuh", "heuu", "hum", "hmm", "hm", "mmh", "mh", "bah", "ben", "beh", "uh", "um", "uhm",
             "erm", "er", "ah", "oh"}
TICS_CONTEXTE = [("du", "coup"), ("en", "fait"), ("tu", "vois"), ("j'veux", "dire"), ("je", "veux", "dire"), ("you", "know"),
                 ("i", "mean"), ("kind", "of"), ("sort", "of"), ("voila",), ("genre",), ("bon",), ("enfin",), ("quoi",),
                 ("bref",), ("like",), ("basically",), ("so",), ("well",), ("actually",)]
DOUBLES_NORMAUX = {"nous", "vous", "tres", "si", "non", "oui", "beaucoup", "trop", "plus", "encore", "very", "so", "no", "yes"}


def dossier(pid: str) -> Path:
    d = PROJETS / pid / "rushes"
    d.mkdir(parents=True, exist_ok=True)
    return d


def fichier_rushes(pid: str) -> Path:
    return dossier(pid) / "rushes.mp4"


def fichier_montage(pid: str) -> Path:
    return PROJETS / pid / "montage.mp4"


def depuis_extrait(pid: str, p: dict, c: dict, source: Path) -> dict:
    """Projet de rushes fait des passages d'un extrait YouTube : la vidéo est reprise sur le NAS, sans nouvel envoi."""
    import os
    import passages
    q = nouveau_projet(pid, c["titre"], p.get("langue", "fr"), c.get("format", "9:16"))
    cible = dossier(pid) / f"source{source.suffix.lower() or '.mp4'}"
    try:
        os.link(source, cible)  # même disque : aucune copie
    except OSError:
        shutil.copy2(source, cible)
    ps = passages.liste(c)
    q["rushes"] = [{"fichier": cible.name, "nom": f"{c['titre']}" + (f" · passage {k + 1}" if len(ps) > 1 else ""),
                    "taille": cible.stat().st_size, "debut": pa["debut"], "fin": pa["fin"]} for k, pa in enumerate(ps)]
    q["depuis"] = {"projet": p["id"], "titreProjet": p.get("titre"), "clip": c["n"]}
    return q


def nouveau_projet(pid: str, titre: str, langue: str, format_: str) -> dict:
    return {
        "id": pid, "creeLe": time.time(), "titre": titre, "type": "parole", "origine": "rushes",
        "langue": "en" if langue == "en" else "fr", "cadrage": "centre", "etat": "rushes_envoi",
        "rushes": [], "segments": [], "transcription": None, "mots": None, "clips": [],
        "studio": {"profil": "dynamique", "zoomAlterne": False, "format": format_ if format_ in FORMATS else "9:16",
                   "coupes": [], "rushes": []},
    }


def _norm(mot: str) -> str:
    m = unicodedata.normalize("NFD", mot.lower()).encode("ascii", "ignore").decode()
    m = m.replace("’", "'")
    return re.sub(r"[^a-z0-9']+", "", m)


# ---------------------------------------------------------------- 1. conversion et assemblage des rushes
def _sonder(f: Path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(f)],
                       capture_output=True, text=True, timeout=120)
    if r.returncode:
        raise ErreurService(f"Rush illisible ({f.name}) : {r.stderr[-200:]}")
    info = json.loads(r.stdout)
    v = next((s for s in info["streams"] if s.get("codec_type") == "video"), None)
    if not v:
        raise ErreurService(f"Pas d'image dans {f.name}")
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        rot = int(sd.get("rotation", 0) or 0)
    rot = rot or int((v.get("tags") or {}).get("rotate", 0) or 0)
    w, h = int(v["width"]), int(v["height"])
    if abs(rot) in (90, 270):
        w, h = h, w
    return {"duree": float(info["format"].get("duration") or v.get("duration") or 0), "largeur": w, "hauteur": h,
            "hdr": v.get("color_transfer") in ("smpte2084", "arib-std-b67"),
            "audio": any(s.get("codec_type") == "audio" for s in info["streams"])}


_ZSCALE = None


def _zscale_dispo() -> bool:
    global _ZSCALE
    if _ZSCALE is None:
        r = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True, timeout=30)
        _ZSCALE = " zscale " in r.stdout
    return _ZSCALE


def convertir(pid: str) -> None:
    """Chaque rush en 1080p H.264 30 i/s SDR, son stéréo 48 kHz, puis tous bout à bout (même format : copie directe)."""
    p = lire(pid)
    rushes = p.get("rushes") or []
    if not rushes:
        raise ErreurService("Aucun rush reçu")
    d = dossier(pid)
    infos = [_sonder(d / r["fichier"]) for r in rushes]
    W, H = (1920, 1080) if infos[0]["largeur"] >= infos[0]["hauteur"] else (1080, 1920)
    bornes, t, liste = [], 0.0, []
    for k, (r, inf) in enumerate(zip(rushes, infos)):
        modifier_projet(pid, avancement=f"rush {k + 1} sur {len(rushes)}")
        sortie = d / f"norm-{k + 1}.mp4"
        filtres = []
        if inf["hdr"] and _zscale_dispo():  # téléphones en HDR : sinon les couleurs sortent délavées
            filtres.append("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable:desat=0,"
                           "zscale=t=bt709:m=bt709:r=tv,format=yuv420p")
        if (inf["largeur"] >= inf["hauteur"]) == (W >= H):  # même sens que le premier rush : simple mise à l'échelle
            filtres.append(f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={FPS}")
        else:  # rush dans l'autre sens : image entière sur un fond flouté plutôt que des bandes noires
            filtres.append(f"split[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=30:2,"
                           f"eq=brightness=-0.08[f];[b]scale={W}:{H}:force_original_aspect_ratio=decrease[v];"
                           f"[f][v]overlay=(W-w)/2:(H-h)/2,setsar=1,fps={FPS}")
        cmd = ["ffmpeg", "-y", "-v", "error"]
        if r.get("debut") is not None:  # morceau d'une vidéo déjà sur le NAS (extrait envoyé depuis un projet YouTube)
            cmd += ["-ss", f"{float(r['debut']):.3f}", "-t", f"{float(r['fin']) - float(r['debut']):.3f}"]
        cmd += ["-i", str(d / r["fichier"])]
        if not inf["audio"]:
            cmd += ["-f", "lavfi", "-i", f"anullsrc=r={SR}:cl=stereo"]
        cmd += ["-map", "0:v:0", "-map", "0:a:0" if inf["audio"] else "1:a:0", "-vf", ",".join(filtres),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p", "-g", str(FPS),
                "-c:a", "aac", "-b:a", "192k", "-ar", str(SR), "-ac", "2", "-shortest", "-movflags", "+faststart", str(sortie)]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=6 * 3600)
        if res.returncode:
            raise ErreurService(f"Conversion de « {r['nom']} » impossible : {res.stderr[-300:]}")
        duree = _sonder(sortie)["duree"]
        bornes.append({"nom": r["nom"], "debut": round(t, 3), "fin": round(t + duree, 3)})
        t += duree
        liste.append(f"file '{sortie.name}'")
    (d / "liste.txt").write_text("\n".join(liste) + "\n", "utf-8")
    tmp = d / "rushes.tmp.mp4"
    res = subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(d / "liste.txt"), "-c", "copy",
                          "-movflags", "+faststart", str(tmp)], capture_output=True, text=True, timeout=3600, cwd=d)
    if res.returncode:
        raise ErreurService("Assemblage des rushes impossible : " + res.stderr[-300:])
    tmp.replace(fichier_rushes(pid))
    for k in range(len(rushes)):
        (d / f"norm-{k + 1}.mp4").unlink(missing_ok=True)
    with VERROU:
        p = lire(pid)
        p["studio"]["rushes"] = bornes
        p.update(duree=round(t, 3), largeur=W, hauteur=H, audio=True, cadrage="centre")
        ecrire(p)


# ---------------------------------------------------------------- 2. énergie du son (silence ou musique dessous ?)
PAS_ENERGIE = 0.02


def energie(audio: Path) -> np.ndarray:
    """Niveau du son (dB) toutes les 20 ms, depuis le son mono 16 kHz de la transcription."""
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(audio), "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                       capture_output=True, timeout=1800)
    x = np.frombuffer(r.stdout, np.int16).astype(np.float32) / 32768
    n = int(16000 * PAS_ENERGIE)
    k = len(x) // n
    if not k:
        return np.zeros(1, np.float32)
    rms = np.sqrt(np.mean(x[:k * n].reshape(k, n) ** 2, axis=1) + 1e-10)
    return (20 * np.log10(rms)).astype(np.float32)


def _du_son_dessous(db: np.ndarray, a: float, b: float, plancher: float) -> bool:
    """Vrai si la pause contient surtout du son (musique, ambiance forte) plutôt qu'un silence."""
    i, j = int(a / PAS_ENERGIE), int(b / PAS_ENERGIE)
    morceau = db[i:j]
    if len(morceau) < 5:
        return False
    return float(np.mean(morceau > plancher + 15)) > 0.6


# ---------------------------------------------------------------- 3. coupes possibles
def liste_mots(segments: list[dict]) -> list[dict]:
    mots = []
    for s in segments:
        for m in s.get("mots") or []:
            if m["fin"] > m["debut"] and m["mot"]:
                mots.append({"debut": m["debut"], "fin": m["fin"], "mot": m["mot"]})
    mots.sort(key=lambda m: m["debut"])
    for i in range(1, len(mots)):  # pas de chevauchement
        if mots[i]["debut"] < mots[i - 1]["fin"]:
            mots[i]["debut"] = mots[i - 1]["fin"]
            mots[i]["fin"] = max(mots[i]["fin"], mots[i]["debut"] + 0.02)
    return mots


def _rush_de(bornes: list[dict], t: float) -> int:
    for k, r in enumerate(bornes):
        if t < r["fin"]:
            return k
    return len(bornes) - 1


def detecter(mots: list[dict], bornes: list[dict], db: np.ndarray) -> list[dict]:
    """Toutes les coupes possibles (les profils filtrent ensuite les silences par leur durée)."""
    coupes = []
    plancher = float(np.percentile(db, 10)) if len(db) > 10 else -60.0
    par_rush: dict[int, list[int]] = {}
    for i, m in enumerate(mots):
        par_rush.setdefault(_rush_de(bornes, (m["debut"] + m["fin"]) / 2), []).append(i)

    def silence(a, b, avant, apres):
        if b - a >= SEUIL_MINI:
            coupes.append({"type": "silence", "debut": round(a, 3), "fin": round(b, 3), "duree": round(b - a, 2),
                           "avant": avant, "apres": apres, "musique": _du_son_dessous(db, a, b, plancher)})

    for k, r in enumerate(bornes):
        idx = par_rush.get(k, [])
        if not idx:  # rush sans parole : on le laisse tel quel
            continue
        silence(r["debut"], mots[idx[0]]["debut"], None, idx[0])
        for x, y in zip(idx, idx[1:]):
            silence(mots[x]["fin"], mots[y]["debut"], x, y)
        silence(mots[idx[-1]]["fin"], r["fin"], idx[-1], None)

    normes = [_norm(m["mot"]) for m in mots]
    pris = set()
    for i, n in enumerate(normes):
        if n in TICS_PURS:
            coupes.append({"type": "tic", "i": i, "j": i, "texte": mots[i]["mot"], "pur": True})
            pris.add(i)
    for i in range(len(normes)):
        for motif in TICS_CONTEXTE:
            j = i + len(motif) - 1
            if j < len(normes) and tuple(normes[i:j + 1]) == motif and not pris.intersection(range(i, j + 1)):
                coupes.append({"type": "tic", "i": i, "j": j, "texte": " ".join(m["mot"] for m in mots[i:j + 1]), "pur": False})
                pris.update(range(i, j + 1))
    i = 0
    while i < len(normes):  # répétitions immédiates d'1 à 3 mots : « je vais je vais »
        trouve = False
        for k in (3, 2, 1):
            a, b = normes[i:i + k], normes[i + k:i + 2 * k]
            if len(b) == k and a == b and all(a) and not pris.intersection(range(i, i + k)) \
                    and _rush_de(bornes, mots[i]["debut"]) == _rush_de(bornes, mots[i + 2 * k - 1]["fin"]) \
                    and not (k == 1 and a[0] in DOUBLES_NORMAUX):
                coupes.append({"type": "repetition", "i": i, "j": i + k - 1, "texte": " ".join(m["mot"] for m in mots[i:i + k])})
                pris.update(range(i, i + k))
                i += k
                trouve = True
                break
        if not trouve:
            i += 1
    coupes.sort(key=lambda c: c.get("debut", mots[c["i"]]["debut"] if "i" in c else 0))
    for n, c in enumerate(coupes, 1):
        c.update(id=f"c{n}", ia=None, raison="", choix=None)
    return coupes


SYSTEME_IA = """Tu aides à monter une vidéo courte (Reel, Short ou vidéo YouTube) à partir de rushes face caméra.
La vidéo vient de Seasons : fiction musicale, ciné-concert sur le thème de la guerre, musique orchestrale, tutos de composition.
Le but : un montage dynamique, sans essouffler la personne ni casser le sens ou l'émotion.
Dans le texte, les coupes possibles sont marquées :
- [S12 0,8s] : une pause de 0,8 seconde (le mot « musique » indique qu'un son ou une musique joue pendant la pause) ;
- [T3 euh] : un tic de langage ou une hésitation ;
- [R4 je vais] : des mots répétés (le premier exemplaire serait coupé).
Pour chaque marque, réponds "couper" ou "garder" avec une raison de 3 à 8 mots en français.
Règles :
- garde une pause voulue : après une chute ou une phrase forte, avant une révélation, après une question posée au public,
  pendant une démonstration musicale ou quand de la musique joue ;
- coupe les respirations et hésitations au milieu d'une idée, les pauses de début et de fin de prise ;
- coupe « euh », « hum », « bah » presque toujours ; pour « du coup », « en fait », « voilà », « bon », « genre », « quoi »,
  garde-les s'ils portent le sens ou le ton, coupe-les s'ils ne servent à rien ;
- pour une répétition, coupe si c'est un faux départ, garde si c'est une insistance voulue (« très très »)."""


def juger(coupes: list[dict], mots: list[dict], avancer=None) -> None:
    """Gemini lit le texte par morceaux et donne son avis sur chaque coupe (sans clé Gemini : règles simples)."""
    if not services.GEMINI_CLE or not coupes:
        return
    marques_apres: dict[int, list[str]] = {}
    marques_mots: dict[int, tuple[str, int]] = {}
    for c in coupes:
        num = c["id"][1:]
        if c["type"] == "silence":
            duree = str(round(c["duree"], 1)).replace(".", ",")
            marques_apres.setdefault(c["avant"] if c["avant"] is not None else -1, []).append(
                f"[S{num} {duree}s{' musique' if c['musique'] else ''}]")
        else:
            marques_mots[c["i"]] = (f"[{'T' if c['type'] == 'tic' else 'R'}{num} ", c["j"])
    morceaux, cour, n, i = [], list(marques_apres.get(-1, [])), 0, 0
    while i < len(mots):
        if i in marques_mots:
            tete, j = marques_mots[i]
            cour.append(tete + " ".join(m["mot"] for m in mots[i:j + 1]) + "]")
            for x in range(i, j + 1):
                cour += marques_apres.get(x, [])
            n += j - i + 1
            i = j + 1
        else:
            cour.append(mots[i]["mot"])
            cour += marques_apres.get(i, [])
            n += 1
            i += 1
        if n >= 500 and re.search(r"[.!?]$", mots[i - 1]["mot"]):
            morceaux.append(" ".join(cour))
            cour, n = [], 0
    if cour:
        morceaux.append(" ".join(cour))
    schema = {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
        "id": {"type": "STRING"}, "decision": {"type": "STRING", "enum": ["couper", "garder"]}, "raison": {"type": "STRING"}},
        "required": ["id", "decision", "raison"]}}
    par_id = {c["id"][1:]: c for c in coupes}
    for k, texte in enumerate(morceaux):
        if avancer:
            avancer(f"lot {k + 1} sur {len(morceaux)}" if len(morceaux) > 1 else None)
        try:
            rep = services.gemini_json({
                "systemInstruction": {"parts": [{"text": SYSTEME_IA}]},
                "contents": [{"role": "user", "parts": [{"text": texte}]}],
                "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json", "responseSchema": schema},
            })
        except ErreurService:
            continue
        for r in rep if isinstance(rep, list) else []:
            num = re.sub(r"\D", "", str(r.get("id", "")))
            c = par_id.get(num)
            if c and r.get("decision") in ("couper", "garder"):
                c["ia"] = r["decision"]
                c["raison"] = str(r.get("raison") or "")[:80]
        if k < len(morceaux) - 1:
            time.sleep(4)


def preparer(pid: str, etape) -> None:
    """Conversion, transcription mot à mot, repérage et jugement des coupes. Appelé par la file de préparation."""
    import analyse
    p = lire(pid)
    if not fichier_rushes(pid).exists():
        etape(pid, "conversion")
        convertir(pid)
        p = lire(pid)
    audio = PROJETS / pid / "audio.mp3"
    if p.get("mots") is None:
        etape(pid, "transcription")
        if not audio.exists():
            tmp = audio.with_suffix(".tmp.mp3")
            r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(fichier_rushes(pid)), "-vn", "-ac", "1", "-ar", "16000",
                                "-b:a", "48k", str(tmp)], capture_output=True, text=True, timeout=3600)
            if r.returncode:
                raise ErreurService("Extraction du son impossible : " + r.stderr[-300:])
            tmp.replace(audio)
        segs = analyse.transcrire_par_morceaux(pid, audio, float(p["duree"]), p["langue"], mots=True)
        if not segs:
            raise ErreurService("Whisper n'a trouvé aucune parole dans ces rushes.")
        transcription = [{k: v for k, v in s.items() if k != "mots"} for s in segs]
        modifier_projet(pid, transcription=transcription, mots=liste_mots(segs))
        p = lire(pid)
    if not p["studio"].get("coupes"):  # une reprise après erreur garde les choix déjà faits
        etape(pid, "coupes")
        coupes = detecter(p["mots"], p["studio"]["rushes"], energie(audio))
        juger(coupes, p["mots"], lambda a: modifier_projet(pid, avancement=a))
        with VERROU:
            p = lire(pid)
            p["studio"]["coupes"] = coupes
            ecrire(p)
    with VERROU:
        p = lire(pid)
        p["etat"], p["avancement"], p["erreur"] = "studio", None, None
        ecrire(p)


# ---------------------------------------------------------------- 4. décisions et montage
def decision(c: dict) -> str:
    if c.get("choix") in ("couper", "garder"):
        return c["choix"]
    if c["type"] == "silence" and c.get("musique"):
        return "garder"
    if c.get("ia") in ("couper", "garder"):
        return c["ia"]
    if c["type"] == "tic":
        return "couper" if c.get("pur") else "garder"
    return "couper"


def proposee(c: dict, profil: str) -> bool:
    """Un silence plus court que le seuil du profil n'est pas proposé (les coupes manuelles le sont toujours)."""
    return c["type"] != "silence" or c["duree"] >= PROFILS[profil]["seuil"] or c.get("choix") == "couper"


def plage(c: dict, mots: list[dict], profil: str) -> tuple[float, float] | None:
    """Partie retirée par une coupe acceptée (même calcul que la page du studio)."""
    m = PROFILS[profil]["marge"]
    if c["type"] == "silence":
        a = c["debut"] + (m if c.get("avant") is not None else 0)
        b = c["fin"] - (m if c.get("apres") is not None else 0)
    else:
        i, j = c["i"], c["j"]
        a, b = mots[i]["debut"], mots[j]["fin"]
        if i > 0:
            a = min(a, max(mots[i - 1]["fin"] + m, a - 0.25))
        if j + 1 < len(mots):
            b = max(b, min(mots[j + 1]["debut"] - m, b + 0.25))
    return (a, b) if b - a >= 0.05 else None


def intervalles_gardes(p: dict) -> list[dict]:
    """Ce qui reste du montage, en images entières (30 i/s) : liste de {debut, fin} en secondes des rushes."""
    st = p["studio"]
    profil = st.get("profil") if st.get("profil") in PROFILS else "dynamique"
    retraits = []
    for c in st.get("coupes", []):
        if proposee(c, profil) and decision(c) == "couper":
            r = plage(c, p["mots"] or [], profil)
            if r:
                retraits.append(r)
    retraits.sort()
    fusion = []
    for a, b in retraits:
        if fusion and a <= fusion[-1][1] + 1e-3:
            fusion[-1][1] = max(fusion[-1][1], b)
        else:
            fusion.append([a, b])
    total = round(float(p["duree"]) * FPS)
    gardes, t = [], 0
    for a, b in fusion:
        fa, fb = round(a * FPS), round(b * FPS)
        if fb - fa < 2:  # coupe de moins de 2 images : inutile
            continue
        if fa - t >= 6:
            gardes.append((t, fa))
        t = max(t, fb)
    if total - t >= 6:
        gardes.append((t, total))
    if not gardes:
        raise ErreurService("Le montage serait vide : refuse quelques coupes.")
    return [{"debut": a / FPS, "fin": b / FPS} for a, b in gardes]


def vers_montage(ivs: list[dict], s: float) -> float:
    """Temps des rushes → temps du montage (hors des parties gardées : le début de la partie suivante)."""
    t = 0.0
    for iv in ivs:
        if s < iv["debut"]:
            return t
        if s <= iv["fin"]:
            return t + s - iv["debut"]
        t += iv["fin"] - iv["debut"]
    return t


def vers_rushes(ivs: list[dict], u: float, fin: bool = False) -> float:
    t = 0.0
    for iv in ivs:
        l = iv["fin"] - iv["debut"]
        if u < t + l - 1e-6 or (fin and u <= t + l + 1e-6):
            return iv["debut"] + max(0.0, u - t)
        t += l
    return ivs[-1]["fin"]


def dans_montage(ivs: list[dict], s: float) -> bool:
    return any(iv["debut"] <= s < iv["fin"] for iv in ivs)


def _son_monte(pid: str, ivs: list[dict], sortie: Path) -> None:
    """Le son des parties gardées, mis bout à bout à l'échantillon près, avec un fondu de 8 ms à chaque coupe."""
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(fichier_rushes(pid)), "-vn", "-ac", "2", "-ar", str(SR),
                        "-f", "s16le", "-"], capture_output=True, timeout=3600)
    if r.returncode:
        raise ErreurService("Lecture du son impossible : " + r.stderr.decode(errors="ignore")[-300:])
    x = np.frombuffer(r.stdout, np.int16).reshape(-1, 2)
    fondu = int(SR * 0.008)
    rampe = np.linspace(0, 1, fondu, dtype=np.float32)[:, None]
    morceaux = []
    for iv in ivs:
        a, b = round(iv["debut"] * FPS) * ECH_PAR_IMAGE, round(iv["fin"] * FPS) * ECH_PAR_IMAGE
        m = x[a:b].astype(np.float32)
        if len(m) < b - a:  # fin du fichier : on complète par du silence pour garder la synchro
            m = np.vstack([m, np.zeros((b - a - len(m), 2), np.float32)])
        if len(m) > 2 * fondu:
            m[:fondu] *= rampe
            m[-fondu:] *= rampe[::-1]
        morceaux.append(m)
    son = np.clip(np.vstack(morceaux), -32768, 32767).astype(np.int16)
    import wave
    with wave.open(str(sortie), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(son.tobytes())


def _rendre_montage(pid: str, ivs: list[dict]) -> None:
    d = dossier(pid)
    wav = d / "montage-son.wav"
    modifier_projet(pid, avancement="son")
    _son_monte(pid, ivs, wav)
    images = "+".join(f"between(n,{round(iv['debut'] * FPS)},{round(iv['fin'] * FPS) - 1})" for iv in ivs)
    (d / "selection.txt").write_text(f"[0:v]select='{images}',setpts=N/{FPS}/TB[v]", "utf-8")
    total = sum(iv["fin"] - iv["debut"] for iv in ivs)
    tmp = PROJETS / pid / "montage.tmp.mp4"
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(fichier_rushes(pid)), "-i", str(wav),
           "-filter_complex", (d / "selection.txt").read_text("utf-8"), "-map", "[v]", "-map", "1:a",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-r", str(FPS), "-g", str(FPS),
           "-c:a", "aac", "-b:a", "192k", "-t", f"{total:.3f}", "-movflags", "+faststart", "-progress", "pipe:1", "-nostats", str(tmp)]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    dernier = -1
    for ligne in proc.stdout:
        if ligne.startswith("out_time_us=") and ligne.strip()[12:].isdigit():
            pc = int(min(99, int(ligne.strip()[12:]) / 1e6 / max(total, 0.1) * 100))
            if pc // 10 != dernier // 10:
                dernier = pc
                modifier_projet(pid, avancement=f"image {pc} %")
    proc.wait()
    wav.unlink(missing_ok=True)
    if proc.returncode:
        raise ErreurService("Création du montage impossible : " + proc.stderr.read()[-500:])
    tmp.replace(fichier_montage(pid))


def _transcription_montee(p: dict, ivs: list[dict]) -> list[dict]:
    """Segments de texte du montage : seulement les mots gardés, aux horaires du montage."""
    res = []
    mots = p.get("mots") or []
    for s in p.get("transcription") or []:
        dedans = [m for m in mots if m["debut"] >= s["debut"] - 0.05 and m["fin"] <= s["fin"] + 0.05
                  and dans_montage(ivs, (m["debut"] + m["fin"]) / 2)]
        if not dedans:
            continue
        texte = " ".join(m["mot"] for m in dedans).strip()
        d, f = vers_montage(ivs, dedans[0]["debut"]), vers_montage(ivs, dedans[-1]["fin"])
        if texte and f - d > 0.05:
            res.append({"debut": round(d, 3), "fin": round(f, 3), "texte": texte})
    return res


def jointures(ivs: list[dict]) -> list[float]:
    t, res = 0.0, []
    for iv in ivs[:-1]:
        t += iv["fin"] - iv["debut"]
        res.append(round(t, 3))
    return res


def plans_alternes(ivs: list[dict], premier: dict) -> list[dict]:
    """Un léger resserrement une coupe sur deux (100 % puis 112 %) : masque le saut d'image des coupes."""
    plans = [{**premier, "t": None}]
    zoom_a = float(premier.get("zoom", 1) or 1)
    for t in (j for j in jointures(ivs) if j > 1.5):
        if t - (plans[-1]["t"] or 0) < 1.5:  # pas un changement de cadre toutes les secondes
            continue
        plans.append({**premier, "t": t, "zoom": round(zoom_a * (1.12 if len(plans) % 2 else 1.0), 3)})
    return plans


def monter(pid: str, etape) -> None:
    """Crée (ou refait) le montage, puis la transcription, les sous-titres et l'extrait du projet."""
    import analyse
    from rendu import lignes_depuis_segments
    p = lire(pid)
    etape(pid, "montage")
    ivs = intervalles_gardes(p)
    anciens = (p.get("montage") or {}).get("intervalles")
    _rendre_montage(pid, ivs)
    duree = round(sum(iv["fin"] - iv["debut"] for iv in ivs), 3)
    bruts = _transcription_montee(p, ivs)
    modifier_projet(pid, montage={"intervalles": ivs, "fait": time.time(), "duree": duree, "coupes": len(ivs) - 1},
                    duree=duree, transcriptionMontage=bruts)
    etape(pid, "traduction")
    try:
        segments = analyse.nettoyer_et_traduire(pid, bruts, p["langue"]) if bruts else []
    except ErreurService:  # sans Gemini : le texte tel quel dans sa langue
        segments = [{"debut": s["debut"], "fin": s["fin"], "fr": s["texte"] if p["langue"] == "fr" else "",
                     "en": s["texte"] if p["langue"] == "en" else ""} for s in bruts]
    with VERROU:
        p = lire(pid)
        p["segments"] = segments
        st = p["studio"]
        if not p["clips"]:
            c = analyse.nouveau_clip(1, {"debut": 0, "fin": duree, "titre": p["titre"],
                                         "raison": f"Montage de {len(st.get('rushes', []))} rush(s), {len(ivs) - 1} coupe(s)."}, p)
            c["format"] = st.get("format", "9:16")
            c["plans"] = [{"t": None, "cadrage": _cadrage_par_defaut(p, c["format"]), "x": 0.0, "y": 0.0, "zoom": 1.0}]
            if st.get("zoomAlterne"):
                c["plans"] = plans_alternes(ivs, c["plans"][0])
            p["clips"] = [c]
        else:  # montage refait : on recale tout ce qui était réglé sur l'ancien montage
            for c in p["clips"]:
                _recaler(c, anciens, ivs, duree, st.get("zoomAlterne"), p)
        p["etat"], p["avancement"], p["erreur"] = "a_relire", None, None
        for c in p["clips"]:  # sous-titres des parties ajoutées au montage, sans toucher aux lignes corrigées
            for lg in ("fr", "en"):
                existantes = c["lignes"].setdefault(lg, [])
                for l in lignes_depuis_segments(segments, c["debut"], c["fin"], lg):
                    if all(l["fin"] - 0.1 <= e["debut"] or l["debut"] + 0.1 >= e["fin"] for e in existantes):
                        existantes.append(l)
                existantes.sort(key=lambda l: l["debut"])
        ecrire(p)


def _cadrage_par_defaut(p: dict, format_: str) -> str:
    """Rush dans le même sens que la vidéo voulue : plein cadre ; sinon image entière sur fond flouté."""
    paysage = p.get("largeur", 1080) >= p.get("hauteur", 1920)
    return "centre" if paysage == (format_ == "16:9") else "flou"


def _recaler(c: dict, anciens: list[dict] | None, ivs: list[dict], duree: float, zoom_alterne: bool, p: dict) -> None:
    import passages
    if not anciens:
        return
    m = lambda u, fin=False: round(min(duree, vers_montage(ivs, vers_rushes(anciens, u, fin))), 3)
    ancien_c = json.loads(json.dumps(c))
    ps = [{"debut": m(x["debut"]), "fin": m(x["fin"], True)} for x in passages.liste(c)]
    ps = passages.nettoyer(ps, duree) or [{"debut": 0.0, "fin": duree}]
    if passages.duree({"passages": ps, "debut": ps[0]["debut"], "fin": ps[-1]["fin"]}) < 3:
        ps = [{"debut": 0.0, "fin": duree}]
    passages.appliquer(c, ps)
    if zoom_alterne:
        c["plans"] = plans_alternes(ivs, {**c["plans"][0], "zoom": 1.0})
    else:
        c["plans"] = [c["plans"][0]] + [{**pl, "t": m(pl["t"])} for pl in c["plans"][1:]]
        vus, plans = set(), []
        for pl in c["plans"]:
            if pl["t"] is None or (pl["t"] not in vus and 0 < pl["t"] < duree):
                plans.append(pl)
                vus.add(pl["t"])
        c["plans"] = plans
    for lg, lignes in c.get("lignes", {}).items():
        nouvelles = []
        for l in lignes:
            d, f = m(l["debut"]), m(l["fin"], True)
            if f - d >= 0.2:
                nouvelles.append({**l, "debut": d, "fin": f})
        c["lignes"][lg] = nouvelles
    st_ = []
    ps_avant, ps_apres = passages.liste(ancien_c), passages.liste(c)
    for s in c.get("stickers") or []:  # temps de la vidéo finale de l'extrait : via le montage
        d = vers_montage(ps_apres, m(vers_rushes(ps_avant, s["debut"])))
        f = vers_montage(ps_apres, m(vers_rushes(ps_avant, s["fin"], True), True))
        if f - d >= 0.2:
            st_.append({**s, "debut": round(d, 3), "fin": round(f, 3)})
    c["stickers"] = st_
    c["lignesRetirees"] = []
    if c.get("statut") == "pret":
        c["statut"] = "a_relire"
        c["message"] = "Montage refait : recrée la vidéo."
