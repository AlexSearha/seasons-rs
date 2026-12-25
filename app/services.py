"""Appels aux services extérieurs : MeTube, Whisper, Gemini, Postiz et ntfy."""
import base64
import http.client
import json
import socket
import os
import re
import secrets
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from config import env

METUBE_URL = env("METUBE_URL", "").rstrip("/")
WHISPER_URL = env("WHISPER_URL", "").strip()
WHISPER_CHAMP = env("WHISPER_CHAMP", "audio_file")
GEMINI_CLE = env("GEMINI_CLE", "").strip()
GEMINI_MODELE = env("GEMINI_MODELE", "gemini-flash-lite-latest").strip()
GEMINI_IMAGE_CLE = env("GEMINI_IMAGE_CLE", "").strip()  # facultative : clé d'un projet payant, pour les images seulement
GEMINI_IMAGE_MODELE = env("GEMINI_IMAGE_MODELE", "gemini-3.1-flash-image").strip()
GEMINI_URL = env("GEMINI_URL", "https://generativelanguage.googleapis.com").rstrip("/")
POSTIZ_URL = env("POSTIZ_URL", "").rstrip("/")
POSTIZ_CLE = env("POSTIZ_CLE", "").strip()
YOUTUBE_VISIBILITE = env("YOUTUBE_VISIBILITE", "public")
NTFY_SERVEUR = env("NTFY_SERVEUR", "https://ntfy.sh").rstrip("/")
NTFY_SUJET = env("NTFY_SUJET", "").strip()


class ErreurService(Exception):
    """Erreur lisible, affichée telle quelle dans l'appli."""


def etat() -> dict:
    return {"metube": bool(METUBE_URL), "whisper": bool(WHISPER_URL), "gemini": bool(GEMINI_CLE),
            "postiz": bool(POSTIZ_URL and POSTIZ_CLE), "ntfy": bool(NTFY_SUJET)}


# ---------------------------------------------------------------- HTTP
def _nom_service(url: str) -> str:
    for base, nom in ((METUBE_URL, "MeTube"), (WHISPER_URL.split("?")[0], "Whisper"), (GEMINI_URL, "Gemini"),
                      (POSTIZ_URL, "Postiz"), (NTFY_SERVEUR, "ntfy")):
        if base and url.startswith(base):
            return nom
    return urllib.parse.urlparse(url).netloc


def _raison(e: Exception) -> str:
    r = getattr(e, "reason", None) or e
    if isinstance(r, ConnectionResetError) or "reset" in str(r).lower():
        return "la connexion a été coupée par le service (il a peut-être redémarré ou manqué de mémoire)"
    if isinstance(r, ConnectionRefusedError) or "refused" in str(r).lower():
        return "le service ne répond pas (arrêté, ou mauvaise adresse/port)"
    if isinstance(r, (socket.timeout, TimeoutError)) or "timed out" in str(r).lower():
        return "le service a mis trop de temps à répondre"
    if isinstance(r, socket.gaierror) or "name or service" in str(r).lower():
        return "adresse introuvable (nom de domaine inconnu)"
    return str(r)


def _requete(url, donnees=None, entetes=None, methode=None, delai=120, attentes=(10, 30)):
    """Requête HTTP. Les coupures réseau sont retentées (10 s puis 30 s plus tard) avant d'abandonner."""
    for essai in range(len(attentes) + 1):
        req = urllib.request.Request(url, data=donnees, headers=entetes or {}, method=methode)
        try:
            with urllib.request.urlopen(req, timeout=delai) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()
        except (urllib.error.URLError, ConnectionError, http.client.HTTPException, TimeoutError, socket.timeout) as e:
            if essai == len(attentes):
                raise ErreurService(f"{_nom_service(url)} : {_raison(e)}. Détail technique : {e}")
            time.sleep(attentes[essai])


def _json(octets: bytes, quoi: str):
    try:
        return json.loads(octets.decode("utf-8", "replace"))
    except Exception:
        raise ErreurService(f"Réponse illisible de {quoi} : {octets[:200].decode('utf-8', 'replace')}")


def _multipart(champ: str, nom: str, type_: str, contenu: bytes) -> tuple[bytes, str]:
    limite = "----clips" + secrets.token_hex(12)
    nom = nom.replace('"', "")
    corps = (f"--{limite}\r\nContent-Disposition: form-data; name=\"{champ}\"; filename=\"{nom}\"\r\n"
             f"Content-Type: {type_}\r\n\r\n").encode() + contenu + f"\r\n--{limite}--\r\n".encode()
    return corps, f"multipart/form-data; boundary={limite}"


# ---------------------------------------------------------------- MeTube
def id_youtube(lien: str) -> str | None:
    m = re.search(r"(?:v=|youtu\.be/|shorts/|live/|embed/)([A-Za-z0-9_-]{11})", lien or "")
    return m.group(1) if m else None


def metube_ajouter(lien: str) -> None:
    if not METUBE_URL:
        raise ErreurService("Adresse de MeTube manquante (ATELIER_METUBE_URL).")
    corps = json.dumps({"url": lien, "download_type": "video", "codec": "h264", "format": "mp4",
                        "quality": "1080", "auto_start": True}).encode()
    code, rep = _requete(f"{METUBE_URL}/add", corps, {"Content-Type": "application/json"}, "POST", 120)
    if code >= 400:
        raise ErreurService(f"MeTube a refusé le lien ({code}) : {rep[:200].decode('utf-8', 'replace')}")


def metube_suivre(id_video: str) -> dict:
    """État du téléchargement : {'etat': 'attente'|'pret'|'erreur'|'absent', 'pourcent', 'fichier', 'titre', 'message'}."""
    code, rep = _requete(f"{METUBE_URL}/history", delai=60)
    if code >= 400:
        raise ErreurService(f"MeTube ne répond pas ({code}).")
    h = _json(rep, "MeTube")
    if isinstance(h, str):  # certaines versions renvoient le JSON sous forme de texte
        h = _json(h.encode(), "MeTube")

    def pour_moi(e):
        return (e.get("id") == id_video or id_video in str(e.get("url") or "")) and \
            (e.get("download_type") or "video") == "video"

    en_cours = [e for e in (h.get("queue") or []) + (h.get("pending") or []) if pour_moi(e)]
    finis = [e for e in (h.get("done") or []) if pour_moi(e)]
    pret = next((e for e in finis if e.get("status") == "finished" and e.get("filename")), None)
    if pret:
        return {"etat": "pret", "fichier": pret["filename"], "titre": pret.get("title") or id_video}
    if en_cours:
        e = en_cours[0]
        return {"etat": "attente", "pourcent": float(e.get("percent") or 0), "titre": e.get("title")}
    err = next((e for e in finis if e.get("status") == "error"), None)
    if err:
        return {"etat": "erreur", "message": err.get("msg") or err.get("error") or "erreur inconnue"}
    return {"etat": "absent"}


def metube_copier(fichier: str, dest: Path) -> None:
    if dest.is_file():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    url = f"{METUBE_URL}/download/" + urllib.parse.quote(fichier)
    tmp = dest.with_name(dest.name + ".partiel")
    try:
        with urllib.request.urlopen(url, timeout=60) as r, open(tmp, "wb") as out:
            shutil.copyfileobj(r, out, 1024 * 1024)
    except Exception as e:
        tmp.unlink(missing_ok=True)
        raise ErreurService(f"MeTube : impossible de récupérer la vidéo ({_raison(e)}). Détail technique : {e}")
    tmp.replace(dest)


# ---------------------------------------------------------------- Whisper
AMORCE_TICS = {"fr": "Euh, alors, hum, bon, ben... euh, du coup, voilà.", "en": "Um, uh, so, like, you know... um, well."}


def _mot_whisper(m) -> dict | None:
    """Un mot horodaté, quelle que soit la forme : {word, start, end} ou [start, end, word, probabilité]."""
    try:
        if isinstance(m, dict):
            debut, fin, mot = m.get("start"), m.get("end"), m.get("word", m.get("text"))
        else:
            debut, fin, mot = m[0], m[1], m[2]
        mot = str(mot or "").strip()
        if debut is None or fin is None or not mot:
            return None
        return {"debut": float(debut), "fin": float(fin), "mot": mot}
    except (TypeError, ValueError, IndexError):
        return None


def whisper(audio: Path, langue: str, mots: bool = False) -> list[dict]:
    """Segments de texte horodatés. Avec `mots`, chaque segment porte aussi ses mots (horaires mot à mot) et Whisper
    est amorcé pour écrire les hésitations (euh, hum) au lieu de les effacer : c'est ce que lit le studio de rushes."""
    if not WHISPER_URL:
        raise ErreurService("Adresse de Whisper manquante (ATELIER_WHISPER_URL).")
    corps, type_ = _multipart(WHISPER_CHAMP, "audio.mp3", "audio/mpeg", audio.read_bytes())
    reglage = {"task": "transcribe", "language": langue, "output": "json", "encode": "true",
               "vad_filter": "true", "response_format": "verbose_json"}
    if mots:
        reglage.update(word_timestamps="true", initial_prompt=AMORCE_TICS.get(langue, AMORCE_TICS["fr"]))
    params = urllib.parse.urlencode(reglage)
    sep = "&" if "?" in WHISPER_URL else "?"
    code, rep = _requete(f"{WHISPER_URL}{sep}{params}", corps, {"Content-Type": type_}, "POST", 7200)
    if code >= 400:
        raise ErreurService(f"Whisper a répondu {code} : {rep[:300].decode('utf-8', 'replace')}")
    w = _json(rep, "Whisper")
    segs = []
    for s in w.get("segments") or []:
        if "start" not in s or "end" not in s:
            continue
        seg = {"debut": float(s["start"]), "fin": float(s["end"]), "texte": str(s.get("text") or "").strip()}
        if mots:
            seg["mots"] = [m for m in map(_mot_whisper, s.get("words") or []) if m]
        segs.append(seg)
    if mots and not any(s.get("mots") for s in segs):
        # versions récentes de whisper-asr-webservice (format verbose_json d'OpenAI) : les mots sont à part, au premier niveau
        plats = [m for m in map(_mot_whisper, w.get("words") or []) if m]
        for m in plats:
            milieu = (m["debut"] + m["fin"]) / 2
            seg = next((s for s in segs if s["debut"] - 0.05 <= milieu <= s["fin"] + 0.05), None) \
                or min(segs, key=lambda s: min(abs(milieu - s["debut"]), abs(milieu - s["fin"])), default=None)
            if seg is None:
                seg = {"debut": m["debut"], "fin": m["fin"], "texte": "", "mots": []}
                segs.append(seg)
            seg.setdefault("mots", []).append(m)
        for s in segs:
            if s.get("mots") and not s["texte"]:
                s["texte"] = " ".join(m["mot"] for m in s["mots"])
    if mots and segs and not any(s.get("mots") for s in segs):
        raise ErreurService("Whisper ne renvoie pas les horaires des mots (réponse avec : " + ", ".join(sorted(w)) + "). "
                            "Il faut une version récente de whisper-asr-webservice avec le moteur faster_whisper, "
                            "openai_whisper ou whisperx (variable ASR_ENGINE du conteneur Whisper).")
    return [s for s in segs if s["texte"] and s["fin"] > s["debut"]]


# ---------------------------------------------------------------- Gemini
def gemini(requete: dict, essais=(0, 20, 45, 90)) -> str:
    if not GEMINI_CLE:
        raise ErreurService("Clé Gemini manquante (ATELIER_GEMINI_CLE).")
    url = f"{GEMINI_URL}/v1beta/models/{GEMINI_MODELE}:generateContent"
    derniere = ""
    for attente in essais:
        time.sleep(attente)
        code, rep = _requete(url, json.dumps(requete).encode(), {"Content-Type": "application/json",
                                                                 "x-goog-api-key": GEMINI_CLE}, "POST", 300)
        if code == 200:
            d = _json(rep, "Gemini")
            parts = ((d.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
            return "".join(p.get("text", "") for p in parts)
        derniere = f"{code} : {rep[:300].decode('utf-8', 'replace')}"
        if code not in (429, 500, 502, 503, 504):
            break
    raise ErreurService(f"Gemini a répondu {derniere}")


def gemini_image(parts: list, format_: str = "9:16") -> bytes:
    """Génère une image (modèle d'images de Gemini) à partir de textes et d'images. Renvoie les octets de l'image."""
    cle = GEMINI_IMAGE_CLE or GEMINI_CLE
    if not cle:
        raise ErreurService("Clé Gemini manquante (ATELIER_GEMINI_CLE).")
    url = f"{GEMINI_URL}/v1beta/models/{GEMINI_IMAGE_MODELE}:generateContent"
    # Le nom du réglage du format a changé selon les versions de l'API : on essaie les deux, puis sans réglage.
    configs = [{"responseModalities": ["IMAGE"], "imageConfig": {"aspectRatio": format_}},
               {"responseModalities": ["IMAGE"], "responseFormat": {"image": {"aspectRatio": format_}}},
               {"responseModalities": ["TEXT", "IMAGE"]}]
    derniere = ""
    for cfg in configs:
        corps = json.dumps({"contents": [{"role": "user", "parts": parts}], "generationConfig": cfg}).encode()
        for attente in (0, 20, 45):
            time.sleep(attente)
            code, rep = _requete(url, corps, {"Content-Type": "application/json", "x-goog-api-key": cle}, "POST", 300)
            if code == 200:
                d = _json(rep, "Gemini")
                cand = (d.get("candidates") or [{}])[0]
                for part in (cand.get("content") or {}).get("parts") or []:
                    donnees = part.get("inlineData") or part.get("inline_data")
                    if donnees and donnees.get("data"):
                        return base64.b64decode(donnees["data"])
                texte = " ".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts") or []).strip()
                raison = cand.get("finishReason") or (d.get("promptFeedback") or {}).get("blockReason") or ""
                raise ErreurService("L'IA n'a pas renvoyé d'image" + (f" ({raison})" if raison else "") + (f" : {texte[:300]}" if texte else "."))
            derniere = rep.decode("utf-8", "replace")
            if code == 429 and "free_tier" in derniere:
                break  # quota gratuit à zéro : inutile de réessayer
            if code not in (429, 500, 502, 503, 504):
                break
        if code == 400:
            continue  # réglage refusé : essai suivant
        break
    try:
        message = json.loads(derniere)["error"]["message"].split("\n")[0][:250]
    except Exception:
        message = derniere[:250]
    if code == 429 and ("free_tier" in derniere or "billing" in derniere.lower()):
        raise ErreurService("La génération d'images n'est pas incluse dans l'offre gratuite de Gemini (quota à zéro). "
                            "Active la facturation dans Google AI Studio, ou mets dans le .env une clé d'un projet payant "
                            "réservée aux images (ATELIER_GEMINI_IMAGE_CLE). Compte quelques centimes par image.")
    raise ErreurService(f"Gemini (images) a répondu {code} : {message}")


def gemini_json(requete: dict):
    texte = gemini(requete)
    try:
        return json.loads(texte)
    except Exception:
        raise ErreurService("Réponse de Gemini illisible : " + texte[:300])


def image_pour_gemini(contenu: bytes, type_: str) -> dict:
    return {"inline_data": {"mime_type": type_, "data": base64.b64encode(contenu).decode()}}


# ---------------------------------------------------------------- Postiz
def _postiz(chemin, donnees=None, type_="application/json", methode="GET", delai=120):
    if not (POSTIZ_URL and POSTIZ_CLE):
        raise ErreurService("Postiz n'est pas configuré (ATELIER_POSTIZ_URL et ATELIER_POSTIZ_CLE).")
    entetes = {"Authorization": POSTIZ_CLE}
    if donnees is not None:
        entetes["Content-Type"] = type_
    code, rep = _requete(f"{POSTIZ_URL}/api/public/v1{chemin}", donnees, entetes, methode, delai)
    if code >= 400:
        raise ErreurService(f"Postiz a répondu {code} sur {chemin} : {rep[:300].decode('utf-8', 'replace')}")
    return _json(rep, "Postiz")


def postiz_comptes() -> list[dict]:
    return [c for c in _postiz("/integrations") if isinstance(c, dict) and c.get("id") and not c.get("disabled")]


def postiz_envoyer_fichier(f: Path, type_: str) -> dict:
    corps, ct = _multipart("file", f.name, type_, f.read_bytes())
    rep = _postiz("/upload", corps, ct, "POST", 900)
    if not rep.get("id") or not rep.get("path"):
        raise ErreurService("Postiz n'a pas accepté le fichier : " + json.dumps(rep)[:200])
    return {"id": rep["id"], "path": rep["path"]}


def postiz_brouillon(corps: dict):
    return _postiz("/posts", json.dumps(corps).encode(), "application/json", "POST", 180)


# ---------------------------------------------------------------- ntfy
def notifier(titre: str, message: str, lien: str | None = None, etiquette: str = "scissors") -> None:
    if not NTFY_SUJET:
        return
    corps = {"topic": NTFY_SUJET, "title": titre, "message": message, "tags": [etiquette]}
    if lien:
        corps.update(click=lien, actions=[{"action": "view", "label": "Ouvrir", "url": lien}])
    try:
        _requete(NTFY_SERVEUR, json.dumps(corps).encode(), {"Content-Type": "application/json"}, "POST", 20, attentes=())
    except Exception:
        pass
