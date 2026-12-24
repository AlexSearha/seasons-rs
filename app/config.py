"""Réglages lus dans l'environnement : ATELIER_<NOM>, avec l'ancien nom CLIPS_<NOM> accepté en secours
(un .env pas encore renommé continue de marcher)."""
import os


def env(nom: str, defaut: str = "") -> str:
    for prefixe in ("ATELIER_", "CLIPS_"):
        v = os.environ.get(prefixe + nom)
        if v is not None and v != "":
            return v
    return defaut
