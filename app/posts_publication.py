"""Envoi d'un post (images rendues dans le navigateur) vers Postiz : brouillon, programmé ou publié tout de suite.

Les réglages possibles dépendent du réseau de chaque compte Postiz :
- Instagram : post (carrousel) ou story, collaborateurs, contenu créé avec l'IA, partenariat rémunéré ;
- TikTok : carrousel photo, confidentialité, commentaires, musique ajoutée par TikTok, envoi dans les brouillons TikTok ou publication directe ;
- LinkedIn : images en carrousel ;
- X : qui peut répondre (4 images au maximum) ;
- Facebook, Threads, Bluesky (4 images au maximum).
"""
import html
import json
import re
import threading
import time
import traceback
from datetime import datetime, timezone

from fastapi import HTTPException

import posts
import services
import textes
from services import ErreurService
from stockage import reglages

PRIS_EN_CHARGE = {
    "instagram": "Instagram", "instagram-standalone": "Instagram", "facebook": "Facebook", "threads": "Threads",
    "tiktok": "TikTok", "linkedin": "LinkedIn", "linkedin-page": "LinkedIn (page)", "x": "X", "bluesky": "Bluesky",
}
MAXI_IMAGES = {"x": 4, "bluesky": 4, "instagram": 20, "instagram-standalone": 20, "tiktok": 35, "threads": 20,
               "facebook": 30, "linkedin": 20, "linkedin-page": 20}
LIMITE_TEXTE = {"instagram": 2200, "instagram-standalone": 2200, "tiktok": 4000, "x": 280, "bluesky": 300,
                "threads": 500, "linkedin": 3000, "linkedin-page": 3000, "facebook": 60000}
CONFIDENTIALITES = ("PUBLIC_TO_EVERYONE", "MUTUAL_FOLLOW_FRIENDS", "FOLLOWER_OF_CREATOR", "SELF_ONLY")
REPONSES_X = ("everyone", "following", "mentionedUsers", "subscribers", "verified")
MODES = ("draft", "schedule", "now")


def comptes() -> list[dict]:
    res = []
    for c in services.postiz_comptes():
        ident = c.get("identifier") or c.get("providerIdentifier") or ""
        res.append({"id": c["id"], "nom": c.get("name") or c.get("display") or ident, "reseau": ident,
                    "nomReseau": PRIS_EN_CHARGE.get(ident, ident), "image": c.get("picture") or None,
                    "pris": ident in PRIS_EN_CHARGE,
                    "raison": None if ident in PRIS_EN_CHARGE else ("pas de posts d'images sur YouTube" if ident == "youtube"
                                                                    else "à publier depuis Postiz"),
                    "maxiImages": MAXI_IMAGES.get(ident), "limiteTexte": LIMITE_TEXTE.get(ident)})
    return res


def creneau(compte: str) -> str | None:
    if not re.fullmatch(r"[\w-]{1,80}", compte or ""):
        raise HTTPException(422, "Compte inconnu")
    rep = services._postiz(f"/find-slot/{compte}")
    d = rep.get("date") if isinstance(rep, dict) else rep
    return str(d) if d else None


def _html(t: str) -> str:
    return "".join(f"<p>{html.escape(l.strip(), quote=False)}</p>" for l in str(t or "").replace("\r", "").split("\n") if l.strip())


def _bool(v):
    return bool(v) and v not in ("0", "false")


def nettoyer_options(o: dict, doc: dict) -> dict:
    """Options de publication venues de la page, vérifiées une par une."""
    if not isinstance(o, dict):
        raise HTTPException(422, "Options illisibles")
    mode = o.get("mode") if o.get("mode") in MODES else "draft"
    date = str(o.get("date") or "")[:40]
    if mode == "schedule":
        try:
            quand = datetime.fromisoformat(date.replace("Z", "+00:00"))
        except ValueError:
            raise HTTPException(422, "Date de publication illisible")
        if quand.tzinfo is None:
            raise HTTPException(422, "Date sans fuseau horaire")
        if quand.timestamp() < time.time() + 60:
            raise HTTPException(422, "La date de publication est passée : choisis une date à venir.")
        date = quand.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    elif mode == "draft":
        try:
            date = datetime.fromisoformat(date.replace("Z", "+00:00")).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        except ValueError:
            date = datetime.fromtimestamp(time.time() + 86400, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    else:
        date = datetime.fromtimestamp(time.time() + 5, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    pages = sorted({int(p) for p in (o.get("pages") or range(1, doc["pages"] + 1))
                    if str(p).isdigit() and 1 <= int(p) <= doc["pages"]})
    if not pages:
        raise HTTPException(422, "Choisis au moins une slide à envoyer")
    alts = [str(a or "")[:1000] for a in (o.get("alts") or [])][: doc["pages"]]
    reglages_comptes = {}
    for cid, r in (o.get("reglages") or {}).items():
        if not re.fullmatch(r"[\w-]{1,80}", str(cid)) or not isinstance(r, dict):
            continue
        collab = [re.sub(r"[^\w.]", "", str(x).lstrip("@"))[:30] for x in (r.get("collaborateurs") or []) if str(x).strip()][:3]
        reglages_comptes[cid] = {
            "typeInstagram": "story" if r.get("typeInstagram") == "story" else "post",
            "collaborateurs": [x for x in collab if x],
            "ia": _bool(r.get("ia")), "partenariat": _bool(r.get("partenariat")),
            "confidentialite": r.get("confidentialite") if r.get("confidentialite") in CONFIDENTIALITES else "PUBLIC_TO_EVERYONE",
            "commentaires": r.get("commentaires", True) is not False,
            "musique": _bool(r.get("musique")),
            "envoiTiktok": "DIRECT_POST" if r.get("envoiTiktok") == "DIRECT_POST" else "UPLOAD",
            "titre": str(r.get("titre") or "")[:90],
            "carrousel": r.get("carrousel", True) is not False,
            "reponses": r.get("reponses") if r.get("reponses") in REPONSES_X else "everyone",
            "texte": str(r.get("texte") or "")[:5000] if r.get("texteDifferent") else "",
            "texteDifferent": _bool(r.get("texteDifferent")),
        }
    ids = [str(x) for x in (o.get("comptes") or []) if re.fullmatch(r"[\w-]{1,80}", str(x))][:12]
    if not ids:
        raise HTTPException(422, "Coche au moins un compte Postiz")
    return {"comptes": ids, "mode": mode, "date": date, "pages": pages, "alts": alts,
            "description": str(o.get("description") or "")[:5000], "commentaire": str(o.get("commentaire") or "")[:2200],
            "liensCourts": _bool(o.get("liensCourts")), "reglages": reglages_comptes}


def _reglages_reseau(ident: str, r: dict, doc: dict) -> dict:
    s = {"__type": ident}
    if ident in ("instagram", "instagram-standalone"):
        s["post_type"] = r["typeInstagram"]
        if r["collaborateurs"] and r["typeInstagram"] == "post":
            s["collaborators"] = [{"label": x} for x in r["collaborateurs"]]
        s["made_with_ai"] = r["ia"]
        if ident == "instagram":
            s["paid_partnership"] = r["partenariat"]
    elif ident == "tiktok":
        s.update(title=(r["titre"] or doc["nom"])[:90], privacy_level=r["confidentialite"], duet=False, stitch=False,
                 comment=r["commentaires"], autoAddMusic="yes" if r["musique"] else "no",
                 brand_content_toggle=False, brand_organic_toggle=False, content_posting_method=r["envoiTiktok"])
    elif ident in ("linkedin", "linkedin-page"):
        s["post_as_images_carousel"] = r["carrousel"]
    elif ident == "x":
        s["who_can_reply_post"] = r["reponses"]
    return s


def lancer(did: str) -> None:
    threading.Thread(target=_envoyer, args=(did,), daemon=True).start()


def _etat(did, **champs):
    posts.modifier(did, publication=champs)


def _envoyer(did: str) -> None:
    try:
        doc = posts.lire(did)
        o = doc["publication"]["options"]
        dossier = posts.dossier_rendus(did)
        liste = {c["id"]: c for c in services.postiz_comptes()}
        manquants = [cid for cid in o["comptes"] if cid not in liste]
        cibles = [(cid, liste[cid]) for cid in o["comptes"] if cid in liste]
        cibles = [(cid, c) for cid, c in cibles if (c.get("identifier") or "") in PRIS_EN_CHARGE]
        if not cibles:
            raise ErreurService("Aucun des comptes cochés n'est disponible dans Postiz (déconnecté ou désactivé ?).")
        medias = []
        for i, p in enumerate(o["pages"]):
            f = dossier / f"slide-{p}.jpg"
            if not f.exists():
                raise ErreurService(f"Image de la slide {p} manquante : relance l'envoi.")
            _etat(did, statut="envoi", message=f"Envoi de l'image {i + 1} sur {len(o['pages'])} à Postiz")
            m = services.postiz_envoyer_fichier(f, "image/jpeg")
            alt = o["alts"][p - 1] if p - 1 < len(o["alts"]) else ""
            medias.append({**m, **({"alt": alt} if alt else {})})
        corps_posts = []
        avertissements = []
        for cid, compte in cibles:
            ident = compte.get("identifier")
            r = o["reglages"].get(cid) or nettoyer_options({"comptes": [cid], "reglages": {cid: {}}}, doc)["reglages"][cid]
            maxi = MAXI_IMAGES.get(ident, 20)
            images = medias[:maxi]
            if len(medias) > maxi:
                avertissements.append(f"{PRIS_EN_CHARGE[ident]} : {maxi} images au maximum, les suivantes ne sont pas envoyées")
            texte = r["texte"] if r.get("texteDifferent") and r.get("texte") else o["description"]
            valeurs = [{"content": _html(texte), "image": images}]
            if o["commentaire"].strip() and not (ident.startswith("instagram") and r["typeInstagram"] == "story"):
                valeurs.append({"content": _html(o["commentaire"]), "image": []})
            corps_posts.append({"integration": {"id": cid}, "value": valeurs, "settings": _reglages_reseau(ident, r, doc)})
        _etat(did, statut="envoi", message="Création du post dans Postiz")
        rep = services.postiz_brouillon({"type": o["mode"], "shortLink": o["liensCourts"], "date": o["date"],
                                         "tags": [], "posts": corps_posts})
        resultat = [{"postId": x.get("postId") or x.get("id"), "integration": x.get("integration")}
                    for x in (rep if isinstance(rep, list) else [rep]) if isinstance(x, dict)]
        noms = ", ".join(f"{PRIS_EN_CHARGE[c.get('identifier')]} ({c.get('name')})" for _, c in cibles)
        quoi = {"draft": "Brouillon créé dans Postiz", "schedule": "Programmé dans Postiz", "now": "Envoyé à Postiz pour publication immédiate"}[o["mode"]]
        msg = f"{quoi} : {noms}."
        if manquants:
            msg += f" {len(manquants)} compte(s) introuvable(s) dans Postiz."
        if avertissements:
            msg += " " + " ; ".join(avertissements) + "."
        _etat(did, statut="envoye", message=msg, envoyeLe=time.time(), resultat=resultat, mode=o["mode"], date=o["date"])
        services.notifier("Post envoyé à Postiz", f"« {doc['nom']} » : {quoi.lower()}.", None, "framed_picture")
    except Exception as e:
        if not isinstance(e, ErreurService):
            traceback.print_exc()
        _etat(did, statut="erreur", message=str(e)[-600:])


def retirer(did: str) -> dict:
    doc = posts.lire(did)
    pub = doc.get("publication") or {}
    ids = [r["postId"] for r in pub.get("resultat") or [] if r.get("postId")]
    if not ids:
        raise HTTPException(409, "Rien à retirer de Postiz")
    erreurs = []
    for pid in dict.fromkeys(ids):
        try:
            services._postiz(f"/posts/{pid}", methode="DELETE")
        except ErreurService as e:
            erreurs.append(str(e))
    if erreurs and len(erreurs) == len(set(ids)):
        raise HTTPException(502, erreurs[0][:400])
    return posts.modifier(did, publication={"statut": None, "message": "Retiré de Postiz.", "resultat": []})


# ---------------------------------------------------------------- description proposée par l'IA
def _contexte(doc: dict, contexte: str, presentation: str) -> list[str]:
    pages = posts.textes_des_pages(doc)
    format_ = {(1080, 1350): "carrousel 4:5", (1080, 1080): "post carré", (1080, 1920): "story / format vertical 9:16"}.get(
        (doc["largeur"], doc["hauteur"]), f"{doc['largeur']}×{doc['hauteur']}")
    lignes = []
    if presentation.strip():
        lignes.append("Qui publie (à garder en tête, sans le recopier tel quel) :\n" + presentation.strip())
    lignes.append(f"Le post : {format_} de {doc['pages']} image(s). Titre interne : « {doc['nom']} ».")
    lignes.append("Texte visible sur chaque image, dans l'ordre :\n" + "\n".join(
        f"Image {i + 1} : {t or '(pas de texte)'}" for i, t in enumerate(pages)))
    if contexte.strip():
        lignes.append("Contexte donné par l'artiste pour ce post (prioritaire) :\n" + contexte.strip())
    return lignes


REGLES = textes.REGLES.replace("Titre (YouTube, TikTok)", "Titre (TikTok, court)").replace(
    "Tags YouTube : 8 à 12 mots-clés ou expressions de recherche, du plus précis au plus large, sans #.",
    "Tags : 5 à 8 mots-clés, sans #.")


def consigne(doc: dict, contexte: str, langue: str, presentation: str, pour_site: bool) -> str:
    lang = textes.LANGUES.get(langue, textes.LANGUES["fr"])
    debut = ("Tu es un community manager spécialisé dans la musique orchestrale, la narration historique et les carrousels Instagram. "
             "Propose 3 versions de la légende de publication pour le post décrit ci-dessous (les images portent déjà le texte : la "
             "légende ne le répète pas, elle donne envie de faire défiler et de commenter). "
             f"Légende écrite {lang} ; hashtags dans la langue la plus recherchée pour ce sujet.")
    morceaux = [debut, "", *_contexte(doc, contexte, presentation), "", REGLES]
    if pour_site:
        morceaux += ["", "Présente chaque version ainsi, sans autre commentaire :", "VERSION n (angle)", "Titre : ...",
                     "Description :", "...", "Hashtags : #... #..."]
    return "\n".join(morceaux)


def proposer(doc: dict, contexte: str, langue: str) -> list[dict]:
    rep = services.gemini_json({
        "contents": [{"role": "user", "parts": [{"text": consigne(doc, contexte, langue, reglages().get("contexteSeasons", ""), False)}]}],
        "generationConfig": {"temperature": 0.9, "responseMimeType": "application/json", "responseSchema": textes.SCHEMA}})
    props = []
    for x in (rep.get("propositions") if isinstance(rep, dict) else None) or []:
        hashtags = ["#" + h.lstrip("#").replace(" ", "") for h in textes.nettoyer_tags(x.get("hashtags"))][:6]
        props.append({"angle": str(x.get("angle") or "")[:60], "titre": str(x.get("titre") or "")[:100],
                      "description": str(x.get("description") or "").strip()[:2000], "hashtags": hashtags})
    if not props:
        raise ErreurService("Gemini n'a renvoyé aucune proposition. Réessaie.")
    return props[:3]
