"""Analyse musicale d'un enregistrement (ou de ton mix, s'il a été envoyé) : de quoi monter avec la musique.

- flux spectral (les attaques), énergie par bandes de fréquences et brillance, 50 valeurs par seconde ;
- tempo (autocorrélation des attaques) puis suivi des temps (programmation dynamique, comme D. Ellis, 2007) ;
- mesure : 2, 3 ou 4 temps, et premiers temps, d'après les accents (attaques et graves) ;
- sections : nouveauté du timbre et de l'énergie (noyau en damier sur la matrice d'autosimilarité), par temps.
Tout est exprimé sur le temps de l'enregistrement d'écran ; le résultat est gardé en cache.
"""
import json
import subprocess
from pathlib import Path

import numpy as np

from stockage import PROJETS

SR = 22050
HOP = 441                      # 50 trames par seconde
NFFT = 2048
TAUX = SR / HOP
BANDES = [0, 120, 250, 500, 1000, 2000, 4000, 8000, 11025]   # Hz


def _decoder(f: Path, debut: float = 0.0) -> np.ndarray:
    cmd = ["ffmpeg", "-v", "error"]
    if debut > 0:
        cmd += ["-ss", f"{debut:.3f}"]
    cmd += ["-i", str(f), "-vn", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"]
    pcm = subprocess.run(cmd, capture_output=True, timeout=1800).stdout
    return np.frombuffer(pcm, np.float32)


def _spectre(son: np.ndarray):
    """Par trame : énergie par bande (log), flux spectral, brillance, niveau RMS (dB)."""
    n = max(0, (len(son) - NFFT) // HOP + 1)
    fen = np.hanning(NFFT).astype(np.float32)
    freqs = np.fft.rfftfreq(NFFT, 1 / SR)
    idx = [np.nonzero((freqs >= a) & (freqs < b))[0] for a, b in zip(BANDES[:-1], BANDES[1:])]
    bandes = np.zeros((n, len(idx)), np.float32)
    flux = np.zeros(n, np.float32)
    brillance = np.zeros(n, np.float32)
    rms = np.zeros(n, np.float32)
    prec = None
    pas = 2000
    for a in range(0, n, pas):                           # par paquets : peu de mémoire même pour un long morceau
        b = min(n, a + pas)
        cadres = np.lib.stride_tricks.as_strided(son[a * HOP:], shape=(b - a, NFFT), strides=(HOP * 4, 4)).copy()
        mag = np.abs(np.fft.rfft(cadres * fen, axis=1)).astype(np.float32)
        logm = np.log1p(mag * 10)
        for k, ix in enumerate(idx):
            bandes[a:b, k] = np.log1p(mag[:, ix].mean(1) * 100)
        d = np.diff(np.vstack([logm[:1] if prec is None else prec[None], logm]), axis=0)
        flux[a:b] = np.maximum(d, 0).mean(1)
        prec = logm[-1]
        tot = mag.sum(1) + 1e-9
        brillance[a:b] = (mag * freqs[None, :]).sum(1) / tot
        rms[a:b] = 20 * np.log10(np.sqrt((cadres ** 2).mean(1)) + 1e-6)
    return bandes, flux, brillance, rms


def _lisser(x: np.ndarray, n: int) -> np.ndarray:
    if n <= 1:
        return x
    return np.convolve(x, np.ones(n) / n, mode="same")


def _tempo(onset: np.ndarray) -> float:
    """Période des temps (en trames) : autocorrélation des attaques, avec une préférence douce autour de 110 BPM."""
    o = onset - onset.mean()
    n = len(o)
    m = 1 << int(np.ceil(np.log2(2 * n)))
    ac = np.fft.irfft(np.abs(np.fft.rfft(o, m)) ** 2, m)[:n]
    lags = np.arange(int(TAUX * 60 / 200), int(TAUX * 60 / 45))
    bpm = 60 * TAUX / lags
    poids = np.exp(-0.5 * (np.log2(bpm / 110) / 0.9) ** 2)
    score = ac[lags] * poids
    # on renforce par les multiples (un vrai tempo revient aussi à 2x sa période)
    score += 0.5 * np.array([ac[min(n - 1, 2 * l)] for l in lags]) * poids
    return float(lags[int(np.argmax(score))])


def _temps(onset: np.ndarray, periode: float, souplesse: float = 100.0) -> np.ndarray:
    """Suivi des temps par programmation dynamique : les temps tombent sur des attaques, à une période presque fixe."""
    n = len(onset)
    o = onset / (onset.std() + 1e-9)
    score = o.copy()
    precedent = np.full(n, -1)
    a, b = int(round(periode / 2)), int(round(2 * periode))
    ecarts = np.arange(a, b + 1)
    penalite = -souplesse * (np.log(ecarts / periode)) ** 2
    for t in range(b, n):
        cand = score[t - ecarts] + penalite
        k = int(np.argmax(cand))
        score[t] = o[t] + cand[k]
        precedent[t] = t - ecarts[k]
    # dernier temps : meilleur score dans la dernière période
    t = int(np.argmax(score[n - b:])) + n - b if n > b else int(np.argmax(score))
    temps = []
    while t >= 0:
        temps.append(t)
        t = precedent[t]
    return np.array(temps[::-1], dtype=np.float64)


def _mesure(temps: np.ndarray, onset: np.ndarray, graves: np.ndarray) -> tuple[int, int]:
    """(nombre de temps par mesure, décalage du premier temps) : les premiers temps portent plus d'accent et de graves."""
    if len(temps) < 12:
        return 4, 0
    idx = np.clip(temps.astype(int), 0, len(onset) - 1)
    accent = onset[idx] / (onset[idx].std() + 1e-9) + graves[idx] / (graves[idx].std() + 1e-9)
    accent = accent - accent.mean()
    meilleur, choix = -1e9, (4, 0)
    for m in (4, 3, 2):
        for ph in range(m):
            s = accent[ph::m].mean() - accent.mean()
            s *= {4: 1.1, 3: 1.0, 2: 0.85}[m]          # léger penchant pour 4 temps, le plus courant
            if s > meilleur:
                meilleur, choix = s, (m, ph)
    return choix


def _sections(temps: np.ndarray, bandes: np.ndarray, brillance: np.ndarray, rms: np.ndarray, largeur: int = 8):
    """Frontières de sections (indices de temps) : pics de nouveauté sur la matrice d'autosimilarité."""
    if len(temps) < 2 * largeur + 4:
        return np.array([], int), np.zeros(len(temps))
    bornes = np.r_[temps, len(rms) - 1].astype(int)
    feats = []
    for a, b in zip(bornes[:-1], bornes[1:]):
        b = max(b, a + 1)
        feats.append(np.r_[bandes[a:b].mean(0), brillance[a:b].mean() / 2000, rms[a:b].mean() / 20])
    F = np.array(feats, np.float32)
    F = (F - F.mean(0)) / (F.std(0) + 1e-6)
    F /= np.linalg.norm(F, axis=1, keepdims=True) + 1e-6
    S = F @ F.T
    L = largeur
    g = np.exp(-0.5 * (np.linspace(-2, 2, 2 * L)) ** 2)
    K = np.outer(g, g) * np.kron([[1, -1], [-1, 1]], np.ones((L, L)))
    n = len(F)
    nouv = np.zeros(n)
    for i in range(L, n - L):
        nouv[i] = (S[i - L:i + L, i - L:i + L] * K).sum()
    nouv = np.maximum(nouv, 0)
    if nouv.max() > 0:
        nouv /= nouv.max()
    pics = [i for i in range(1, n - 1) if nouv[i] >= nouv[i - 1] and nouv[i] > nouv[i + 1] and nouv[i] > 0.3]
    gardes = []
    for i in sorted(pics, key=lambda i: -nouv[i]):          # au moins 2 mesures (8 temps) entre deux sections
        if all(abs(i - j) >= 8 for j in gardes):
            gardes.append(i)
    return np.array(sorted(gardes), int), nouv


def source_audio(pid: str, p: dict, reg: dict) -> tuple[Path, float]:
    """(fichier, décalage) : le mix s'il a été envoyé (plus propre), sinon le son de l'enregistrement."""
    import ecran
    mix = ecran.fichier_mix(pid, reg)
    if mix:
        return mix, float(reg.get("decalage") or 0)
    return ecran.fichier_source(pid, p), 0.0


def analyser(pid: str, p: dict, reg: dict) -> dict:
    f, decalage = source_audio(pid, p, reg)
    cle = f"{f.name}|{decalage:.2f}|v1"
    cache = PROJETS / pid / "musique.npz"
    if cache.exists():
        try:
            d = np.load(cache, allow_pickle=False)
            if str(d["cle"]) == cle:
                return {k: d[k] for k in d.files}
        except Exception:
            pass
    # temps de l'enregistrement t  <->  temps du mix t + décalage
    debut_mix = max(0.0, decalage)
    son = _decoder(f, debut_mix)
    avance = max(0.0, -decalage)                    # le mix commence après le début de l'enregistrement
    if avance > 0:
        son = np.r_[np.zeros(int(avance * SR), np.float32), son]
    bandes, flux, brillance, rms = _spectre(son)
    onset = np.maximum(flux - _lisser(flux, int(TAUX)), 0)            # attaques relatives au fond
    graves = np.maximum(np.diff(bandes[:, :2].mean(1), prepend=bandes[0, :2].mean()), 0)
    periode = _tempo(_lisser(onset, 2))
    temps = _temps(_lisser(onset, 2), periode)
    m, phase = _mesure(temps, _lisser(onset, 2), _lisser(graves, 2))
    premiers = temps[phase::m]
    frontieres, nouv = _sections(temps, bandes, brillance, rms)
    res = {"cle": np.array(cle), "taux": np.array(TAUX), "bpm": np.array(60 * TAUX / periode), "mesure": np.array(m),
           "temps": (temps / TAUX).astype(np.float32), "premiers": (premiers / TAUX).astype(np.float32),
           "sections": (temps[frontieres] / TAUX).astype(np.float32) if len(frontieres) else np.zeros(0, np.float32),
           "nouveaute": nouv.astype(np.float32),
           "niveau": _lisser(rms, int(TAUX / 2)).astype(np.float32), "brillance": _lisser(brillance, int(TAUX)).astype(np.float32),
           "graves": _lisser(bandes[:, :2].mean(1), int(TAUX / 2)).astype(np.float32)}
    np.savez_compressed(cache, **res)
    return res


# ---------------------------------------------------------------- ce que l'écran dit de la musique
def _encre(page: np.ndarray, lum_fond: float, fond_clair: bool) -> np.ndarray:
    import cv2
    g = cv2.cvtColor(page, cv2.COLOR_BGR2GRAY).astype(np.float32)
    e = (lum_fond - g) / max(30.0, lum_fond - 40) if fond_clair else (g - lum_fond) / max(30.0, 215 - lum_fond)
    return np.clip(e, 0, 1)


def _barres(e: np.ndarray) -> list[int]:
    """Abscisses des barres de mesure (ou des lignes de mesure d'un piano roll) : traits verticaux présents sur
    une grande part de la hauteur, à la même abscisse sur toutes les portées."""
    import cv2
    B = (e > 0.1).astype(np.uint8)
    V = cv2.morphologyEx(B, cv2.MORPH_OPEN, np.ones((9, 1), np.uint8))
    col = V.mean(0).astype(np.float32)
    col = col - cv2.blur(col[None, :], (31, 1)).ravel() * 0.5
    seuil = max(0.08, 0.35 * float(np.percentile(col, 99.5)))
    pics = []
    for x in np.argsort(-col):
        if col[x] < seuil:
            break
        if all(abs(int(x) - y) > 15 for y in pics):
            pics.append(int(x))
    return sorted(pics)


class Ecran:
    """Pages propres et tête de lecture, pour lire mesures et orchestration sur l'écran."""
    def __init__(self, pid: str, p: dict, an: dict, reg: dict):
        import ecran
        import statique
        self.pid, self.an = pid, an
        self.sw, self.sh = ecran.taille_travail(p)
        self.f = ecran.fichier_source(pid, p)
        self.st = statique.Statique(reg, an, self.sw, self.sh, [])
        self.kx = self.sw / an["taille"][0]
        self.n = len(an["xs_plein"])
        self.encres = {}

    def encre(self, s: int) -> np.ndarray:
        import statique
        if s not in self.encres:
            page = statique.page_propre(self.pid, self.f, self.an, s, self.sw, self.sh, self.st.zone)
            self.encres[s] = _encre(page, self.st.lum_fond, self.st.fond_clair)
        return self.encres[s]

    def x(self, i: int) -> float:
        v = self.an["xs_plein"][max(0, min(self.n - 1, i))]
        return float(v) * self.kx - self.st.zone[0] if not np.isnan(v) else np.nan


def mesures_ecran(ec: "Ecran") -> np.ndarray:
    """Instants où la tête de lecture passe une barre de mesure (s), sur tout l'enregistrement."""
    import statique
    an = ec.an
    temps = []
    for s in range(len(an["pages"]) + 1):
        a, b = statique.bornes_segment(an, s, ec.n)
        if b - a < 30:
            continue
        xs = an["xs_plein"][a:b] * ec.kx - ec.st.zone[0]
        for xb in _barres(ec.encre(s)):
            k = np.nonzero(xs >= xb)[0]
            if len(k) and k[0] > 2:
                temps.append((a + k[0]) / 30)
    temps = np.array(sorted(temps), np.float32)
    if len(temps) > 1:
        garde = np.r_[True, np.diff(temps) > 0.4]
        temps = temps[garde]
    return temps


def activite_familles(ec: "Ecran", coupes: list[float], t: np.ndarray) -> np.ndarray:
    """Pour chaque instant de t (s) et chaque famille (bandes horizontales de la page, de haut en bas) : quantité de
    notes jouées juste sous la tête de lecture (les lignes de portée, présentes partout, sont retirées)."""
    import statique
    bornes = np.r_[0.0, sorted(coupes), 1.0]
    nf = len(bornes) - 1
    out = np.zeros((len(t), nf), np.float32)
    base = {}
    for k, tt in enumerate(t):
        i = int(round(tt * 30))
        x = ec.x(i)
        if np.isnan(x):
            continue
        s = statique.segment(ec.an, i)
        e = ec.encre(s)
        if s not in base:
            base[s] = np.median(e, axis=1, keepdims=True)                # lignes de portée : présentes sur toute la ligne
        h = e.shape[0]
        a, b = int(max(0, x - 10)), int(min(e.shape[1], x + 2))
        if b <= a:
            continue
        notes = np.maximum(e[:, a:b] - base[s], 0).mean(1)
        for f in range(nf):
            y0, y1 = int(bornes[f] * h), int(bornes[f + 1] * h)
            out[k, f] = notes[y0:y1].mean() if y1 > y0 else 0
    return out


def noms_familles(n: int, vue: str) -> list[str]:
    if vue == "pianoroll":
        return {1: ["les pistes"], 2: ["les pistes du haut", "les pistes du bas"],
                3: ["les pistes du haut", "les pistes du milieu", "les pistes du bas"]}.get(n, [f"le groupe {k + 1}" for k in range(n)])
    return {1: ["l'orchestre"], 2: ["le haut de l'orchestre", "le bas de l'orchestre"], 3: ["les bois", "les cuivres", "les cordes"],
            4: ["les bois", "les cuivres", "les percussions", "les cordes"],
            5: ["les bois", "les cuivres", "les percussions", "les voix", "les cordes"]}.get(n, [f"le groupe {k + 1}" for k in range(n)])


def mesures(pid: str, p: dict, an: dict, reg: dict, ec: "Ecran | None" = None) -> tuple[np.ndarray, str, dict]:
    """(instants des premiers temps, d'où ils viennent, analyse audio) : la partition si elle est lisible, sinon le son."""
    m = analyser(pid, p, reg)
    cache = PROJETS / pid / "mesures-ecran.npy"
    if cache.exists():
        me = np.load(cache)
    else:
        me = mesures_ecran(ec or Ecran(pid, p, an, reg))
        np.save(cache, me)
    if len(me) >= 8:
        d = np.diff(me)
        regulier = np.mean(np.abs(d - np.median(d)) < 0.35 * np.median(d))
        if regulier > 0.5:
            return me, "partition", m
    return m["premiers"], "son", m


def resume(m: dict) -> dict:
    return {"bpm": round(float(m["bpm"]), 1), "mesure": int(m["mesure"]), "temps": len(m["temps"]),
            "sections": [round(float(x), 2) for x in m["sections"]]}


if __name__ == "__main__":                            # essai : python3 musique.py <pid>
    import sys
    from stockage import lire, trouver_clip
    p = lire(sys.argv[1])
    print(json.dumps(resume(analyser(sys.argv[1], p, trouver_clip(p, 1)["ecran"])), indent=1))
