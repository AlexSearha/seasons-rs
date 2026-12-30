"""Annulation des tâches longues (préparation d'un projet, rendu d'une vidéo, analyse d'un écran).

Chaque ouvrier exécute sa tâche dans `with tache(cle):`. `annuler(cle)` marque la tâche en cours et tue
aussitôt les programmes qu'elle a lancés (ffmpeg…). La tâche s'arrête alors à sa prochaine écriture
dans le projet (`verifier()`, appelé par `stockage.ecrire`), ou dès que son ffmpeg tué renvoie une erreur.
Une requête déjà partie vers Whisper, Gemini ou MeTube finit d'abord : l'arrêt se fait juste après.

Celui qui annule écrit lui-même l'état « annulé » du projet ; l'ouvrier n'écrit plus rien ensuite,
pour ne pas écraser une relance demandée entre-temps.
"""
import subprocess
import threading
from contextlib import contextmanager


class Annulee(Exception):
    """La tâche a été annulée à la demande."""


_verrou = threading.Lock()
_en_cours: dict[str, dict] = {}   # clé -> {"annulee": bool, "procs": [Popen, ...]}
_local = threading.local()
_Popen = subprocess.Popen


class _PopenSuivi(_Popen):
    """Popen qui se range dans la tâche du fil courant, pour pouvoir être tué à l'annulation."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        run = getattr(_local, "run", None)
        if run is None:
            return
        with _verrou:
            run["procs"] = [p for p in run["procs"] if p.poll() is None] + [self]
            tuer = run["annulee"]
        if tuer:
            self.kill()


def installer() -> None:
    """À appeler une fois au démarrage : subprocess.run et Popen passent alors par _PopenSuivi."""
    subprocess.Popen = _PopenSuivi


@contextmanager
def tache(cle: str):
    run = {"annulee": False, "procs": []}
    with _verrou:
        _en_cours[cle] = run
    _local.run = run
    try:
        yield run
    finally:
        _local.run = None
        with _verrou:
            if _en_cours.get(cle) is run:
                del _en_cours[cle]


def en_cours(cle: str) -> bool:
    with _verrou:
        return cle in _en_cours


def annuler(cle: str) -> bool:
    """Marque la tâche `cle` comme annulée et tue ses programmes. Faux si elle ne tournait pas (en file d'attente)."""
    with _verrou:
        run = _en_cours.get(cle)
        if run is None:
            return False
        run["annulee"] = True
        procs = list(run["procs"])
    for p in procs:
        try:
            p.kill()
        except Exception:
            pass
    return True


def annulee() -> bool:
    """Vrai si la tâche du fil courant a été annulée."""
    run = getattr(_local, "run", None)
    return bool(run and run["annulee"])


def verifier() -> None:
    """Lève Annulee si la tâche du fil courant a été annulée (sans effet hors d'une tâche)."""
    if annulee():
        raise Annulee()
