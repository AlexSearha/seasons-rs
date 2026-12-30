"""Préparation d'un projet en arrière-plan : téléchargement (MeTube), transcription (Whisper),
nettoyage et traduction puis choix des passages (Gemini), ou repérage des moments forts d'un morceau."""
import json
import os
import queue
import re
import subprocess
import threading
import time
import traceback
from pathlib import Path

import numpy as np

import services
import taches
from rendu import lignes_depuis_segments, sonder
from services import ErreurService
from stockage import COPIES, PROJETS, chemin_source, lire, modifier_projet, nouvelle_couverture, reglages, \
    style_sous_titres, tous_les_projets, VERROU, ecrire
from config import env

URL_PUBLIQUE = env("URL_PUBLIQUE", "").rstrip("/")
TAILLE_LOT = 100
ETAPES = {
    "attente": "En attente",
    "telechargement": "Téléchargement de la vidéo",
    "transcription": "Transcription (quelques minutes)",
    "traduction": "Nettoyage et traduction des sous-titres",
    "selection": "Choix des meilleurs passages",
    "musique": "Repérage des moments forts du morceau",
    "rushes_envoi": "En attente des rushes",
    "conversion": "Préparation des rushes",
    "coupes": "Repérage des coupes possibles",
    "montage": "Création du montage",
}
ETAPES_INACTIVES = {"attente", "rushes_envoi"}  # rien ne tourne : le projet peut être supprimé
ETAPES_ANNULABLES = set(ETAPES) - {"rushes_envoi"}  # en file ou en cours : « Annuler » est proposé
FILE = queue.Queue()


def lancer(pid: str) -> None:
    modifier_projet(pid, etat="attente", erreur=None, avancement=None)
    FILE.put(pid)


def reprendre_au_demarrage() -> None:
    for p in tous_les_projets():
        if p.get("etat") in ETAPES and p.get("etat") != "rushes_envoi":
            FILE.put(p["id"])


def cle(pid: str) -> str:
    return f"projet:{pid}"


def annuler(pid: str) -> None:
    """Arrête la préparation (en file ou en cours). Le travail déjà fait est gardé : « Relancer » reprend là."""
    taches.annuler(cle(pid))
    if lire(pid).get("montageDemande"):  # montage demandé depuis le studio : on y revient, rien n'est perdu
        modifier_projet(pid, etat="studio", erreur=None, avancement=None, montageDemande=False)
    else:
        modifier_projet(pid, etat="erreur", erreur="Annulé.", avancement=None)


def ouvrier() -> None:
    while True:
        pid = FILE.get()
        try:
            if lire(pid).get("etat") not in ETAPES_ANNULABLES:
                continue  # annulé pendant qu'il attendait, ou supprimé
        except Exception:
            continue
        with taches.tache(cle(pid)):
            try:
                preparer(pid)
                erreur = None
            except Exception as e:
                erreur = e
            annule = taches.annulee()
        if annule or erreur is None:
            continue  # annulé : celui qui a annulé a déjà écrit l'état du projet
        _signaler_echec(pid, erreur)


def _signaler_echec(pid: str, e: Exception) -> None:
    message = str(e) if isinstance(e, ErreurService) else f"{type(e).__name__} : {e}"
    if not isinstance(e, ErreurService):
        traceback.print_exception(e)
    try:
        etape = ETAPES.get(lire(pid).get("etat"))
        if etape:  # indique l'étape qui a échoué
            message = f"{etape.split(' (')[0]} : {message}"
        print(f"[{pid}] échec : {message}", flush=True)
        p = modifier_projet(pid, etat="erreur", erreur=message, avancement=None)
        services.notifier("Seasons Atelier : échec", f"{p.get('titre')}\n{message}", f"{URL_PUBLIQUE}/", "warning")
    except Exception:
        pass


def demarrer() -> None:
    threading.Thread(target=ouvrier, daemon=True).start()
    reprendre_au_demarrage()


def _etape(pid: str, etape: str, avancement: str | None = None) -> None:
    modifier_projet(pid, etat=etape, avancement=avancement)


# ---------------------------------------------------------------- étapes
def preparer(pid: str) -> None:
    p = lire(pid)
    if p.get("origine") == "rushes":  # studio de rushes : préparation, ou montage demandé depuis le studio
        import studio
        if p.get("montageDemande"):
            studio.monter(pid, _etape)
            p = modifier_projet(pid, montageDemande=False)
            services.notifier("Montage prêt", f"{p['titre']}\n{(p.get('montage') or {}).get('coupes', 0)} coupe(s).",
                              f"{URL_PUBLIQUE}/projet/{pid}")
        else:
            studio.preparer(pid, _etape)
            p = lire(pid)
            services.notifier("Rushes prêts à monter", p["titre"], f"{URL_PUBLIQUE}/projet/{pid}/studio")
        return
    if not p.get("fichier"):
        telecharger(pid)
    p = lire(pid)
    if not p.get("duree"):
        modifier_projet(pid, **sonder(chemin_source(p)))
    p = lire(pid)
    if p["type"] == "musique":
        _etape(pid, "musique")
        props = moments_forts(chemin_source(p), int(p.get("nombre") or 4), float(p.get("dureeMorceau") or 30))
        titre = p["titre"]
        appliquer(pid, [], [{**m, "titre": f"{titre} - extrait {i + 1}", "description": ""} for i, m in enumerate(props)])
    else:
        if p.get("transcription") is None:
            _etape(pid, "transcription")
            audio = PROJETS / pid / "audio.mp3"
            if not audio.exists():
                tmp = audio.with_suffix(".tmp.mp3")
                r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(chemin_source(p)), "-vn", "-ac", "1", "-ar",
                                    "16000", "-b:a", "48k", str(tmp)], capture_output=True, text=True, timeout=3600)
                if r.returncode:
                    raise ErreurService("Extraction du son impossible : " + r.stderr[-300:])
                tmp.replace(audio)
            segs = transcrire_par_morceaux(pid, audio, float(p["duree"]), p["langue"])
            if not segs:
                raise ErreurService("Whisper n'a trouvé aucune parole. Pour un morceau sans paroles, choisis « Morceau ».")
            modifier_projet(pid, transcription=segs)
            p = lire(pid)
        if not p.get("segments"):
            _etape(pid, "traduction")
            modifier_projet(pid, segments=nettoyer_et_traduire(pid, p["transcription"], p["langue"]))
            p = lire(pid)
        _etape(pid, "selection")
        appliquer(pid, p["segments"], choisir_passages(p["segments"], p["langue"], int(p.get("nombre") or 5)))
    p = modifier_projet(pid, etat="a_relire", erreur=None, avancement=None)
    services.notifier("Extraits prêts à relire", f"{p['titre']}\n{len(p['clips'])} extrait(s) proposé(s).",
                      f"{URL_PUBLIQUE}/projet/{pid}")


DECOUPE = float(env("WHISPER_DECOUPE", "300"))  # longueur visée d'un morceau envoyé à Whisper (s)


def points_de_coupe(audio: Path, duree: float, longueur: float = DECOUPE) -> list[float]:
    """Coupe le son toutes les ~5 minutes, au milieu d'un silence proche pour ne pas couper une phrase."""
    if duree <= longueur * 1.2:
        return [0.0, duree]
    r = subprocess.run(["ffmpeg", "-v", "info", "-nostats", "-i", str(audio), "-af", "silencedetect=noise=-35dB:d=0.35",
                        "-f", "null", "-"], capture_output=True, text=True, timeout=1800)
    debuts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", r.stderr)]
    fins = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", r.stderr)]
    milieux = [(a + b) / 2 for a, b in zip(debuts, fins)]
    marge = min(45.0, longueur * 0.25)
    coupes = [0.0]
    while duree - coupes[-1] > longueur * 1.2:
        cible = coupes[-1] + longueur
        proches = [m for m in milieux if abs(m - cible) <= marge]
        coupes.append(round(min(proches, key=lambda m: abs(m - cible)) if proches else cible, 2))
    return coupes + [duree]


def transcrire_par_morceaux(pid: str, audio: Path, duree: float, langue: str, mots: bool = False) -> list[dict]:
    """Envoie le son à Whisper morceau par morceau (moins de mémoire, reprise possible là où ça s'est arrêté)."""
    p = lire(pid)
    partiel = p.get("transcriptionPartielle") or {}
    coupes = partiel.get("coupes") or points_de_coupe(audio, duree)
    segments, faits = partiel.get("segments", []), int(partiel.get("faits", 0))
    total = len(coupes) - 1
    dossier = audio.parent / "morceaux"
    dossier.mkdir(exist_ok=True)
    for k in range(faits, total):
        taches.verifier()
        a, b = coupes[k], coupes[k + 1]
        modifier_projet(pid, avancement=f"partie {k + 1} sur {total}" if total > 1 else None)
        morceau = dossier / f"morceau-{k + 1}.mp3"
        r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{a:.3f}", "-to", f"{b:.3f}", "-i", str(audio),
                            "-ac", "1", "-ar", "16000", "-b:a", "48k", str(morceau)], capture_output=True, text=True, timeout=600)
        if r.returncode:
            raise ErreurService("Découpage du son impossible : " + r.stderr[-300:])
        for s in services.whisper(morceau, langue, mots):
            debut, fin = round(s["debut"] + a, 3), round(min(s["fin"] + a, b), 3)
            if fin > debut:
                seg = {"debut": debut, "fin": fin, "texte": s["texte"]}
                if mots:
                    seg["mots"] = [{"debut": round(m["debut"] + a, 3), "fin": round(min(m["fin"] + a, b), 3), "mot": m["mot"]}
                                   for m in s.get("mots", []) if m["fin"] + a > m["debut"] + a]
                segments.append(seg)
        morceau.unlink(missing_ok=True)
        modifier_projet(pid, transcriptionPartielle={"coupes": coupes, "segments": segments, "faits": k + 1})
    modifier_projet(pid, transcriptionPartielle=None)
    return segments


def telecharger(pid: str) -> None:
    p = lire(pid)
    _etape(pid, "telechargement", "Envoi du lien à MeTube")
    etat = services.metube_suivre(p["idVideo"])
    if etat["etat"] != "pret":
        services.metube_ajouter(p["lien"])
    debut = time.time()
    while True:
        taches.verifier()
        etat = services.metube_suivre(p["idVideo"])
        if etat["etat"] == "pret":
            break
        if etat["etat"] == "erreur":
            raise ErreurService("MeTube n'a pas pu récupérer la vidéo : " + etat["message"])
        if etat["etat"] == "absent" and time.time() - debut > 90:
            raise ErreurService("MeTube n'a pas pris le lien en charge (rien dans sa file d'attente).")
        if time.time() - debut > 3600:
            raise ErreurService("MeTube n'a pas fini au bout d'une heure.")
        if etat["etat"] == "attente":
            _etape(pid, "telechargement", f"{etat.get('pourcent', 0):.0f} %")
            if etat.get("titre") and p["titre"] == p["lien"]:
                p = modifier_projet(pid, titre=etat["titre"])
        time.sleep(4)
    _etape(pid, "telechargement", "Copie depuis MeTube")
    services.metube_copier(etat["fichier"], COPIES / etat["fichier"])
    titre = p["titre"] if p["titre"] != p["lien"] else etat["titre"]
    modifier_projet(pid, fichier=etat["fichier"], titre=titre)


def _gemini_texte(systeme: str, utilisateur: str, schema: dict, temperature: float):
    return services.gemini_json({
        "systemInstruction": {"parts": [{"text": systeme}]},
        "contents": [{"role": "user", "parts": [{"text": utilisateur}]}],
        "generationConfig": {"temperature": temperature, "responseMimeType": "application/json", "responseSchema": schema},
    })


def nettoyer_et_traduire(pid: str, bruts: list[dict], langue: str) -> list[dict]:
    source, cible = ("anglais", "français") if langue == "en" else ("français", "anglais")
    systeme = f"""Tu prépares des sous-titres à partir d'une transcription automatique en {source}.
Pour chaque ligne numérotée, rends deux versions : "fr" en français et "en" en anglais.
- La version en {source} reprend le texte d'origine, nettoyé :
  * supprime les hésitations et tics de langage (euh, heu, hum, bah, ben, bon, du coup, en fait, genre, voilà, tu vois, quoi, enfin, j'veux dire ; en anglais : uh, um, like, you know, I mean, basically, kind of, sort of, so, right... quand ils ne servent à rien) ;
  * supprime les répétitions, les faux départs et les mots bégayés ;
  * corrige les erreurs évidentes de transcription et la ponctuation ;
  * garde le sens, le ton et les mots de la personne : ne résume pas, ne reformule pas au-delà du nécessaire, n'ajoute rien.
- La version en {cible} est une traduction naturelle et concise de la version nettoyée, comme un sous-titre professionnel.
- Garde exactement les mêmes numéros : une entrée par ligne reçue, ni fusion ni découpage.
- Si une ligne ne contient que des hésitations, rends "" pour les deux langues.
- Les lignes marquées "contexte" servent seulement à comprendre la suite : ne les rends pas."""
    texte = {"type": "STRING"}
    schema = {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {"i": {"type": "INTEGER"}, "fr": texte, "en": texte},
                                         "required": ["i", "fr", "en"]}}
    traduit = {}
    nb_lots = (len(bruts) + TAILLE_LOT - 1) // TAILLE_LOT
    for k, i in enumerate(range(0, len(bruts), TAILLE_LOT)):
        modifier_projet(pid, avancement=f"Lot {k + 1} sur {nb_lots}")
        lot = [f"{i + j}|{s['texte']}" for j, s in enumerate(bruts[i:i + TAILLE_LOT])]
        contexte = [f"contexte|{s['texte']}" for s in bruts[max(0, i - 3):i]]
        try:
            for l in _gemini_texte(systeme, "\n".join(contexte + lot), schema, 0.2):
                if isinstance(l, dict) and "i" in l:
                    traduit[int(l["i"])] = l
        except ErreurService:
            if k == 0 and nb_lots == 1:
                raise
        if k < nb_lots - 1:
            time.sleep(4)  # reste sous la limite de requêtes par minute de l'offre gratuite
    return [{"debut": s["debut"], "fin": s["fin"],
             "fr": traduit[i]["fr"] if i in traduit else (s["texte"] if langue == "fr" else ""),
             "en": traduit[i]["en"] if i in traduit else (s["texte"] if langue == "en" else "")}
            for i, s in enumerate(bruts)]


def choisir_passages(segments: list[dict], langue: str, nombre: int) -> list[dict]:
    lignes = [f"[{s['debut']:.1f}-{s['fin']:.1f}] {s.get(langue) or ''}" for s in segments if s.get(langue)]
    systeme = """Tu choisis les passages d'une vidéo YouTube à republier en format court vertical (Shorts, Reels).
La vidéo vient de Seasons, un projet de fiction musicale et de ciné-concert sur le thème de la guerre (musique orchestrale, metal symphonique, tutos de composition).
Règles pour chaque passage :
- entre 20 et 60 secondes (idéalement 30 à 45), début et fin pris sur les horaires des lignes fournies ;
- compréhensible sans avoir vu le reste de la vidéo ;
- une accroche dès les premières secondes (question, affirmation forte, moment clé), et une fin sur une idée complète ;
- les passages ne se chevauchent pas.
Pour chaque passage, donne :
- titre : court (60 caractères maximum), sobre et précis, en français ;
- note : de 1 à 10, ton estimation de son intérêt en format court ;
- raison : une phrase qui explique ce choix ;
- accroche : le texte à écrire sur la couverture, en français, 2 à 6 mots percutants qui donnent envie de regarder (pas de point final, pas d'emoji) ;
- description : le texte du post en français, 2 ou 3 phrases simples et concrètes, suivies de 3 hashtags pertinents. Ton naturel : pas d'emojis, pas de formules creuses ou publicitaires (« Découvrez », « incroyable », « plongez »...), pas de point d'exclamation en série.
Classe les passages du plus intéressant au moins intéressant."""
    texte = {"type": "STRING"}
    schema = {"type": "OBJECT", "properties": {"clips": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
        "debut": {"type": "NUMBER"}, "fin": {"type": "NUMBER"}, "titre": texte, "note": {"type": "INTEGER"},
        "raison": texte, "accroche": texte, "description": texte},
        "required": ["debut", "fin", "titre", "note", "raison", "accroche", "description"]}}},
        "required": ["clips"]}
    rep = _gemini_texte(systeme, f"Propose {nombre} passages.\n\nTranscription :\n" + "\n".join(lignes), schema, 0.4)
    clips = [c for c in (rep.get("clips") or []) if float(c.get("fin", 0)) - float(c.get("debut", 0)) >= 5]
    if not clips:
        raise ErreurService("Gemini n'a proposé aucun passage exploitable.")
    return clips


# ---------------------------------------------------------------- création des extraits
def nouveau_clip(n: int, prop: dict, p: dict) -> dict:
    debut = max(0.0, float(prop["debut"]))
    fin = min(p["duree"], float(prop["fin"]))
    if fin - debut < 3:
        fin = min(p["duree"], debut + 3)
    r = reglages()
    titre = str(prop.get("titre") or f"Extrait {n}")[:100]
    return {
        "n": n, "debut": round(debut, 3), "fin": round(fin, 3),
        "debutPropose": round(debut, 3), "finPropose": round(fin, 3),
        "titre": titre, "description": str(prop.get("description") or ""),
        "note": prop.get("note"), "raison": str(prop.get("raison") or ""),
        "plans": [{"t": None, "cadrage": p["cadrage"], "x": 0.0, "y": 0.0, "zoom": 1.0}],
        "langueIncrustee": "aucune" if not p.get("segments") else p["langue"],
        "sousTitres": style_sous_titres(r["sousTitres"]),
        "lignes": {lg: lignes_depuis_segments(p.get("segments", []), debut, fin, lg) for lg in ("fr", "en")},
        "statut": "a_relire", "progression": 0, "erreur": None, "message": None,
        "couverture": nouvelle_couverture(prop.get("accroche") or titre, fin - debut),
        "publication": {"reseaux": ["instagram", "youtube"], "date": None, "statut": None, "message": None},
    }


def caler_sur_phrases(segments: list[dict], debut: float, fin: float) -> tuple[float, float]:
    if not segments:
        return debut, fin
    d = min(segments, key=lambda s: abs(s["debut"] - debut))["debut"]
    f = min(segments, key=lambda s: abs(s["fin"] - fin))["fin"]
    return (d, f) if f - d >= 5 else (debut, fin)


def appliquer(pid: str, segments: list[dict], propositions: list[dict]) -> None:
    with VERROU:
        p = lire(pid)
        p["segments"] = segments
        clips = []
        for prop in propositions:
            try:
                d, f = caler_sur_phrases(segments, float(prop["debut"]), float(prop["fin"]))
            except (KeyError, TypeError, ValueError):
                continue
            clips.append({**prop, "debut": d, "fin": f})
        clips.sort(key=lambda c: -(c.get("note") or 0))
        p["clips"] = [nouveau_clip(i + 1, c, p) for i, c in enumerate(clips)]
        ecrire(p)


def moments_forts(f: Path, nombre: int, duree: float) -> list[dict]:
    """Passages les plus intenses d'un morceau, en privilégiant ceux qui arrivent après une montée."""
    pas = 0.5
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(f), "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                       capture_output=True, timeout=1800)
    if r.returncode or not r.stdout:
        raise ErreurService("Impossible de lire le son de la vidéo")
    x = np.frombuffer(r.stdout, dtype=np.int16).astype(np.float32) / 32768
    bloc = int(8000 * pas)
    nb = len(x) // bloc
    if nb * pas < duree + 4:
        return [{"debut": 0.0, "fin": round(min(duree, len(x) / 8000), 2), "note": 5, "raison": "Morceau court : extrait complet."}]
    rms = np.sqrt(np.mean(x[: nb * bloc].reshape(nb, bloc) ** 2, axis=1) + 1e-9)
    lisse = np.convolve(20 * np.log10(rms), np.ones(8) / 8, mode="same")
    L, av = int(duree / pas), int(8 / pas)
    cumul = np.concatenate([[0], np.cumsum(lisse)])
    moy = lambda a, b: (cumul[b] - cumul[a]) / max(1, b - a)
    scores = []
    for i in range(av, nb - L):
        montee = moy(i + L // 3, i + L) - moy(i - av, i)
        scores.append((moy(i, i + L) + 0.6 * max(0.0, montee), i, montee))
    scores.sort(reverse=True)
    choisis = []
    for s, i, montee in scores:
        if all(abs(i - j) >= L for _, j, _ in choisis):
            choisis.append((s, i, montee))
        if len(choisis) >= nombre:
            break
    if not choisis:
        return []
    smin, smax = min(c[0] for c in choisis), max(c[0] for c in choisis)
    res = []
    for s, i, montee in sorted(choisis, key=lambda c: c[1]):
        note = 10 if smax == smin else round(6 + 4 * (s - smin) / (smax - smin))
        raison = "Passage le plus intense du morceau." if s == smax else (
            "Arrive après une montée nette." if montee > 3 else "Passage soutenu et dense.")
        res.append({"debut": round(i * pas, 2), "fin": round(i * pas + duree, 2), "note": note, "raison": raison})
    return res
