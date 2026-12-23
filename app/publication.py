"""Envoi d'un extrait prêt dans Postiz, en brouillon daté (un post par réseau coché)."""
import html
import re
import threading
import time
import traceback
from datetime import datetime

import services
from rendu import dossier_rendus, video_finale
from services import ErreurService
from stockage import lire, modifier_clip, trouver_clip

IDENTIFIANTS = {"instagram": ["instagram", "instagram-standalone"], "youtube": ["youtube"], "tiktok": ["tiktok", "tiktok-business"]}
NOMS = {"instagram": "Instagram", "youtube": "YouTube", "tiktok": "TikTok"}


def _html(t: str) -> str:
    return "".join(f"<p>{html.escape(l.strip(), quote=False)}</p>" for l in str(t or "").replace("\r", "").split("\n") if l.strip())


def fichier_couverture(pid: str, n: int):
    f = dossier_rendus(pid) / f"extrait-{n}-couverture.jpg"
    return f if f.exists() else None


def lancer(pid: str, n: int) -> None:
    threading.Thread(target=_envoyer, args=(pid, n), daemon=True).start()


def _etat(pid, n, **champs):
    modifier_clip(pid, n, publication=champs)


def _envoyer(pid: str, n: int) -> None:
    try:
        p = lire(pid)
        c = trouver_clip(p, n)
        pub = c["publication"]
        reseaux = [r for r in pub.get("reseaux", []) if r in IDENTIFIANTS]
        comptes = services.postiz_comptes()
        cibles, manquants = [], []
        for r in reseaux:
            compte = next((x for x in comptes if x.get("identifier") in IDENTIFIANTS[r]), None)
            (cibles.append((r, compte)) if compte else manquants.append(NOMS[r]))
        if not cibles:
            raise ErreurService("Aucun compte actif dans Postiz pour : " + ", ".join(NOMS[r] for r in reseaux))

        _etat(pid, n, statut="envoi", message="Envoi de la vidéo à Postiz")
        media = services.postiz_envoyer_fichier(video_finale(pid, n), "video/mp4")
        couv = None
        f_couv = fichier_couverture(pid, n) if c["couverture"].get("choisie") else None
        if f_couv:
            _etat(pid, n, statut="envoi", message="Envoi de la couverture à Postiz")
            couv = services.postiz_envoyer_fichier(f_couv, "image/jpeg")

        description = c.get("description") or ""
        hashtags = [h[1:] for h in re.findall(r"#[\w]+", description)]
        tags_youtube = c.get("tags") or hashtags  # les tags proposés par l'IA, sinon les hashtags du texte
        image = {"id": media["id"], "path": media["path"]}
        repere = max(0, round(float(c["couverture"].get("temps") or 0) * 1000))
        posts = []
        for r, compte in cibles:
            if r == "instagram":
                posts.append({"integration": {"id": compte["id"]}, "settings": {"post_type": "post"},
                              "value": [{"content": _html(description), "image": [{**image, **({"thumbnail": couv["path"]} if couv else {"thumbnailTimestamp": repere})}]}]})
            elif r == "youtube":
                posts.append({"integration": {"id": compte["id"]}, "value": [{"content": _html(description), "image": [image]}],
                              "settings": {"title": c["titre"][:100], "type": services.YOUTUBE_VISIBILITE, "selfDeclaredMadeForKids": "no",
                                           **({"thumbnail": couv} if couv else {}),
                                           "tags": [{"value": h, "label": h} for h in tags_youtube[:15]]}})
            elif r == "tiktok":
                posts.append({"integration": {"id": compte["id"]}, "value": [{"content": _html(description), "image": [{**image, "thumbnailTimestamp": repere}]}],
                              "settings": {"title": c["titre"][:90], "privacy_level": "SELF_ONLY", "duet": False, "stitch": False,
                                           "comment": True, "autoAddMusic": "no", "brand_content_toggle": False,
                                           "brand_organic_toggle": False, "content_posting_method": "UPLOAD"}})

        date = pub.get("date") or datetime.utcfromtimestamp(time.time() + 86400).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        _etat(pid, n, statut="envoi", message="Création du brouillon")
        services.postiz_brouillon({"type": "draft", "shortLink": False, "date": date, "tags": [], "posts": posts})
        noms = ", ".join(NOMS[r] for r, _ in cibles)
        msg = f"Brouillon créé dans Postiz ({noms})."
        if manquants:
            msg += " Pas de compte Postiz pour : " + ", ".join(manquants) + "."
        _etat(pid, n, statut="envoye", message=msg, envoyeLe=time.time(), dateEnvoyee=date)
    except Exception as e:
        if not isinstance(e, ErreurService):
            traceback.print_exc()
        _etat(pid, n, statut="erreur", message=str(e)[-600:])
