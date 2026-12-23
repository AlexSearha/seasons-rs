"""Recettes de montage pour les vidéos partition / piano roll : un style (ambiance, familles, lueur, format...) et un
découpage en plans relatif (en % de l'extrait), réutilisables d'une vidéo à l'autre pour garder une identité cohérente."""
import secrets
import time

import scenes
from stockage import enregistrer_reglage, reglages

PLAN_MIN = 2.0
CLES_STYLE = ("format", "ambiance", "cadrage", "lueur", "traine", "respiration", "familles", "couleurs", "style",
              "mouvement", "zoom", "flou", "teteVisible")


def liste() -> list[dict]:
    return reglages().get("recettesEcran") or []


def _enregistrer(l: list[dict]) -> list[dict]:
    enregistrer_reglage("recettesEcran", l[:60])
    return l


def depuis_extrait(nom: str, c: dict) -> dict:
    reg = c["ecran"]
    d = max(0.1, c["fin"] - c["debut"])
    plans = [{"pos": 0.0 if pl["t"] is None else round((pl["t"] - c["debut"]) / d, 4), "scene": pl["scene"],
              "intensite": pl.get("intensite", 1.0), "transition": pl.get("transition", "cut")}
             for pl in scenes.plans_du_clip(c)]
    r = {"id": secrets.token_hex(4), "nom": " ".join(nom.split())[:60] or "Recette", "cree": time.time(),
         "reglages": {k: reg[k] for k in CLES_STYLE if k in reg}, "plans": plans,
         "titre": reg.get("titre", ""), "sousTitre": reg.get("sousTitre", "")}
    l = [x for x in liste() if x["nom"].lower() != r["nom"].lower()]   # même nom : on remplace
    _enregistrer([r] + l)
    return r


def supprimer(rid: str) -> list[dict]:
    return _enregistrer([x for x in liste() if x["id"] != rid])


def trouver(rid: str) -> dict | None:
    return next((x for x in liste() if x["id"] == rid), None)


def appliquer(r: dict, c: dict, avec_plans: bool = True, avec_titre: bool = False) -> dict:
    """Renvoie les réglages `ecran` de l'extrait avec la recette appliquée (à passer à nettoyer_reglages)."""
    v = dict(r["reglages"])
    if avec_plans and r.get("plans"):
        d = c["fin"] - c["debut"]
        plans, dernier = [], c["debut"]
        for k, pl in enumerate(r["plans"]):        # découpage à l'échelle de l'extrait, 2 s au moins par plan
            t = c["debut"] + pl["pos"] * d
            if k and (t - dernier < PLAN_MIN or c["fin"] - t < PLAN_MIN):
                continue
            plans.append({"t": None if k == 0 else round(t, 2), "scene": pl["scene"],
                          "intensite": pl.get("intensite", 1.0), "transition": pl.get("transition", "cut")})
            dernier = t
        v["plans"] = plans
    if avec_titre:
        v["titre"], v["sousTitre"] = r.get("titre", ""), r.get("sousTitre", "")
    return v
