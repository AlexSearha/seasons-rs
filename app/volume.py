"""Volume harmonisé : le niveau perçu de chaque vidéo est ramené vers −14 LUFS (la référence d'Instagram, YouTube...).

Le gain est appliqué d'un seul bloc, sans compression : les nuances de la musique restent intactes. Si la cible
ferait dépasser les crêtes au-delà de −1 dBTP, un limiteur doux en absorbe au plus 3 dB ; au-delà, on s'arrête
un peu sous la cible plutôt que d'écraser la musique.
"""
import json
import math
import re
import subprocess
import threading
from pathlib import Path

CIBLE = -14.0        # LUFS intégrés
CRETE = -1.0         # dBTP à ne pas dépasser sans limiteur
RATTRAPAGE = 3.0     # dB de crêtes que le limiteur peut absorber
MODES = ("harmonise", "original")

_CACHE: dict = {}
_VERROU = threading.Lock()


def _cle(entree: list) -> tuple:
    f = Path(entree[entree.index("-i") + 1]) if "-i" in entree else None
    try:
        st = f.stat() if f else None
        return (*entree, st.st_mtime if st else 0, st.st_size if st else 0)
    except OSError:
        return tuple(entree)


def mesurer(entree: list, avant: list | None = None) -> dict | None:
    """Niveau intégré (LUFS) et crête vraie (dBTP) du son désigné par les arguments ffmpeg `entree` (-ss, -t, -i ...),
    après les filtres `avant` s'il y en a."""
    cle = (*_cle(entree), *(avant or []))
    with _VERROU:
        if cle in _CACHE:
            return _CACHE[cle]
    try:
        r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-v", "info", *entree, "-vn",
                            "-af", ",".join([*(avant or []), "loudnorm=print_format=json"]), "-f", "null", "-"],
                           capture_output=True, text=True, timeout=900)
        blocs = re.findall(r"\{[^{}]*\}", r.stderr)
        d = json.loads(blocs[-1]) if blocs else {}
        res = {"lufs": float(d["input_i"]), "crete": float(d["input_tp"])}
        if not math.isfinite(res["lufs"]) or res["lufs"] < -70:   # silence : rien à harmoniser
            res = None
    except (subprocess.SubprocessError, ValueError, KeyError, OSError):
        res = None
    with _VERROU:
        if len(_CACHE) > 200:
            _CACHE.clear()
        _CACHE[cle] = res
    return res


def reglage(entree: list, mode: str | None) -> dict | None:
    """Gain à appliquer (None si volume d'origine ou son introuvable), avec de quoi l'expliquer."""
    if (mode or "harmonise") != "harmonise":
        return None
    m = mesurer(entree)
    if not m:
        return None
    voulu = CIBLE - m["lufs"]
    marge = CRETE - m["crete"]                 # gain possible sans toucher aux crêtes
    gain = voulu if voulu <= marge else min(voulu, marge + RATTRAPAGE)
    limiteur = gain > marge + 0.05
    r = {"avant": round(m["lufs"], 1), "gain": round(gain, 1), "apres": round(m["lufs"] + gain, 1),
         "cible": CIBLE, "limiteur": limiteur, "atteint": abs(voulu - gain) < 0.15}
    if limiteur:   # le limiteur retire aussi un peu de niveau : on mesure le résultat réel plutôt que de l'estimer
        apres = mesurer(entree, filtres(r))
        if apres:
            r["apres"] = round(apres["lufs"], 1)
            r["atteint"] = abs(CIBLE - apres["lufs"]) < 0.5
    return r


def filtres(r: dict | None) -> list[str]:
    if not r:
        return []
    f = [f"volume={r['gain']:.2f}dB"]
    if r["limiteur"]:
        f.append("alimiter=limit=0.84:attack=5:release=80:level=0")   # ≈ −1,5 dBFS, sans remonter le niveau
    return f


def reglage_passages(source: str, morceaux: list[tuple[float, float]], mode: str | None) -> dict | None:
    """Comme `reglage`, pour une vidéo faite de plusieurs passages : chaque passage est mesuré, puis les niveaux
    sont combinés (moyenne d'énergie pondérée par la durée ; crête la plus haute)."""
    entrees = [["-ss", f"{d:.3f}", "-t", f"{f - d:.3f}", "-i", source] for d, f in morceaux]
    if len(entrees) == 1:
        return reglage(entrees[0], mode)
    if (mode or "harmonise") != "harmonise":
        return None
    mesures = [(m, f - d) for m, (d, f) in zip((mesurer(e) for e in entrees), morceaux) if m]
    if not mesures:
        return None
    total = sum(t for _, t in mesures)
    lufs = 10 * math.log10(sum(t * 10 ** (m["lufs"] / 10) for m, t in mesures) / total)
    crete = max(m["crete"] for m, _ in mesures)
    voulu = CIBLE - lufs
    marge = CRETE - crete
    gain = voulu if voulu <= marge else min(voulu, marge + RATTRAPAGE)
    limiteur = gain > marge + 0.05
    apres = lufs + gain - (0.5 if limiteur else 0)   # le limiteur retire un peu de niveau (estimé, pas mesuré)
    return {"avant": round(lufs, 1), "gain": round(gain, 1), "apres": round(apres, 1), "cible": CIBLE,
            "limiteur": limiteur, "atteint": abs(CIBLE - apres) < 0.5}
