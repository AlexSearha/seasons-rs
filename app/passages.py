"""Passages d'un extrait : un extrait peut réunir plusieurs morceaux de la vidéo d'origine, mis bout à bout
(par exemple 1:34 → 1:45 puis 3:34 → 3:56, coupe franche entre les deux).

Les passages sont rangés dans l'ordre de la vidéo et ne se chevauchent pas. `debut` et `fin` de l'extrait
restent le début du premier passage et la fin du dernier, pour tout ce qui n'a besoin que de l'étendue
(transcription autour de l'extrait, frise de la vidéo entière). Tout ce qui parle de la vidéo finale
passe par ce module : sa durée, et la conversion entre temps de la vidéo d'origine et temps de la vidéo finale.
"""

DUREE_MINI_PASSAGE = 0.5
DUREE_MINI_EXTRAIT = 3.0
NB_MAXI = 12


def liste(c: dict) -> list[dict]:
    ps = c.get("passages")
    if isinstance(ps, list) and len(ps) >= 2:
        return ps
    return [{"debut": c["debut"], "fin": c["fin"]}]


def multiple(c: dict) -> bool:
    return len(liste(c)) > 1


def duree(c: dict) -> float:
    return round(sum(p["fin"] - p["debut"] for p in liste(c)), 3)


def decalages(c: dict) -> list[float]:
    """Instant de la vidéo finale où commence chaque passage."""
    res, t = [], 0.0
    for p in liste(c):
        res.append(round(t, 3))
        t += p["fin"] - p["debut"]
    return res


def vers_sortie(c: dict, s: float) -> float | None:
    """Temps de la vidéo d'origine → temps de la vidéo finale (None si l'instant n'est dans aucun passage)."""
    for p, o in zip(liste(c), decalages(c)):
        if p["debut"] - 1e-6 <= s <= p["fin"] + 1e-6:
            return o + (s - p["debut"])
    return None


def vers_source(c: dict, u: float) -> float:
    """Temps de la vidéo finale → temps de la vidéo d'origine."""
    ps, os_ = liste(c), decalages(c)
    for p, o in zip(ps, os_):
        if u < o + (p["fin"] - p["debut"]) - 1e-6:
            return p["debut"] + max(0.0, u - o)
    return ps[-1]["fin"]


def morceaux_sortie(c: dict, debut: float, fin: float) -> list[tuple[float, float]]:
    """Parties d'un intervalle de la vidéo d'origine qui apparaissent dans la vidéo finale, en temps de sortie."""
    res = []
    for p, o in zip(liste(c), decalages(c)):
        d, f = max(debut, p["debut"]), min(fin, p["fin"])
        if f > d:
            res.append((o + d - p["debut"], o + f - p["debut"]))
    return res


def nettoyer(v, duree_video: float) -> list[dict]:
    """Passages reçus de la page : bornés à la vidéo, triés, fusionnés s'ils se touchent, au moins 0,5 s chacun."""
    ps = []
    for x in v if isinstance(v, list) else []:
        try:
            d, f = float(x["debut"]), float(x["fin"])
        except (TypeError, ValueError, KeyError):
            continue
        d, f = round(max(0.0, min(duree_video, d)), 3), round(max(0.0, min(duree_video, f)), 3)
        if f - d >= DUREE_MINI_PASSAGE:
            ps.append({"debut": d, "fin": f})
    ps.sort(key=lambda p: p["debut"])
    fusion = []
    for p in ps:
        if fusion and p["debut"] <= fusion[-1]["fin"] + 0.05:
            fusion[-1]["fin"] = max(fusion[-1]["fin"], p["fin"])
        else:
            fusion.append(dict(p))
    return fusion[:NB_MAXI]


def appliquer(c: dict, ps: list[dict]) -> None:
    """Range les passages dans l'extrait (un seul passage : on revient aux simples début et fin)."""
    c["debut"], c["fin"] = ps[0]["debut"], ps[-1]["fin"]
    if len(ps) > 1:
        c["passages"] = ps
    else:
        c.pop("passages", None)
