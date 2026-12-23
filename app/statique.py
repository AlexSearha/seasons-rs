"""Style « Statique lumineux » : la page de partition (ou le piano roll) reste fixe, sur un fond de nuit, et les notes
s'allument au passage de la tête de lecture, avec les couleurs de Guerre (Seasons).

1. Page propre : la tête de lecture du logiciel recouvre les notes. Comme la page ne bouge pas entre deux changements
   de page, on reconstruit chaque colonne à partir des images où la tête était ailleurs (cache dans pages/).
2. Mise en page : la page entière dans le cadre, ou découpée en « pages » à la hauteur du cadre si l'enregistrement
   est trop large (paysage dans du 9:16).
3. Par image : seule une bande autour de la tête est recalculée (lueur, traînée, tête fine), le reste est préparé.
"""
import math
import shutil
from pathlib import Path

import cv2
import numpy as np

from stockage import PROJETS

FPS = 30
# BGR. familles : couleurs des groupes d'instruments, de haut en bas (répétées s'il y a plus de groupes)
AMBIANCES = {
    "braise": dict(fond=(10, 14, 24), encre=(200, 227, 239), part=0.5, eclat=None, tete=(150, 200, 240), braises=0.22,
                   familles=[(39, 162, 201), (46, 122, 224), (44, 67, 184), (70, 150, 232), (120, 175, 225)]),
    "cendre": dict(fond=(17, 18, 20), encre=(196, 208, 216), part=0.0, eclat=(40, 120, 235), tete=(40, 120, 235), braises=0.16,
                   familles=[(196, 208, 216)]),
    "sang": dict(fond=(9, 8, 16), encre=(178, 204, 222), part=0.45, eclat=(30, 40, 210), tete=(120, 150, 230), braises=0.2,
                 familles=[(150, 190, 215), (60, 70, 190), (40, 50, 160), (90, 110, 200)]),
}
BRAISE = np.array((46, 122, 224), np.float32)


# ---------------------------------------------------------------- pages propres
def dossier_pages(pid: str) -> Path:
    return PROJETS / pid / "pages"


def effacer_pages(pid: str) -> None:
    shutil.rmtree(dossier_pages(pid), ignore_errors=True)


def segment(an: dict, i: int) -> int:
    """Numéro de la page (de l'enregistrement) qui contient l'image i."""
    return int(np.searchsorted(an["pages"], i, side="right"))


def bornes_segment(an: dict, s: int, n: int) -> tuple[int, int]:
    pages = [0] + [int(x) for x in an["pages"]] + [n]
    return pages[s], pages[s + 1]


def page_propre(pid: str, f: Path, an: dict, s: int, sw: int, sh: int, zone: tuple) -> np.ndarray:
    """Image de la zone utile pour la page s, sans la tête de lecture (BGR, taille de travail)."""
    from ecran import images
    x0, y0, x1, y1 = zone
    cache = dossier_pages(pid) / f"page-{s}-{sw}x{sh}.png"
    if cache.exists():
        img = cv2.imread(str(cache))
        if img is not None and img.shape[:2] == (y1 - y0, x1 - x0):
            return img
    n = len(an["xs_plein"])
    a, b = bornes_segment(an, s, n)
    duree = max(1, b - a) / FPS
    fps = min(4.0, max(0.5, 120 / duree))           # au plus ~120 images par page
    kx = sw / an["taille"][0]
    cols = np.arange(x1 - x0, dtype=np.float32)
    marge = max(6.0, 0.012 * (x1 - x0))
    somme = np.zeros((y1 - y0, x1 - x0, 3), np.float32)
    nombre = np.zeros(x1 - x0, np.float32)
    # on évite les toutes premières et dernières images (fondu du logiciel au changement de page)
    debut, fin = (a + 3) / FPS, max((a + 4) / FPS, (b - 3) / FPS)
    for k, img in enumerate(images(f, sw, sh, debut=debut, duree=fin - debut, fps=fps)):
        i = min(n - 1, int(round((debut + k / fps) * FPS)))
        x = an["xs_plein"][i]
        if np.isnan(x):
            continue
        loin = (np.abs(cols - (float(x) * kx - x0)) > marge).astype(np.float32)
        somme += img[y0:y1, x0:x1].astype(np.float32) * loin[None, :, None]
        nombre += loin
    if not nombre.any():
        img = next(images(f, sw, sh, debut=(a + b) / 2 / FPS, duree=0.2), None)
        return img[y0:y1, x0:x1].copy() if img is not None else np.zeros((y1 - y0, x1 - x0, 3), np.uint8)
    propre = somme / np.maximum(nombre, 1)[None, :, None]
    vides = np.nonzero(nombre == 0)[0]
    if vides.size:                                   # colonnes jamais vues sans la tête : la voisine la plus proche
        pleines = np.nonzero(nombre > 0)[0]
        voisines = pleines[np.clip(np.searchsorted(pleines, vides), 0, len(pleines) - 1)]
        propre[:, vides] = propre[:, voisines]
    propre = np.clip(propre, 0, 255).astype(np.uint8)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(cache), propre)
    return propre


# ---------------------------------------------------------------- rendu
class Statique:
    def __init__(self, reg: dict, an: dict, sw: int, sh: int, textes: list, taille: tuple | None = None):
        from ecran import FORMATS
        self.reg, self.an = reg, an
        self.W, self.H = W, H = taille or FORMATS[reg["format"]]
        e = min(W, H) / 1080                        # 1 en sortie finale ; plus petit pour l'aperçu animé
        z = an["zone"]
        self.zone = (int(z[0] * sw), int(z[1] * sh), int(z[2] * sw), int(z[3] * sh))
        self.ZW, self.ZH = self.zone[2] - self.zone[0], self.zone[3] - self.zone[1]
        self.kx = sw / an["taille"][0]
        self.textes = textes
        amb = AMBIANCES.get(reg.get("ambiance"), AMBIANCES["braise"])
        self.amb = amb
        self.fond = np.array(amb["fond"], np.float32)
        lum_fond = float(cv2.cvtColor(np.uint8([[an["fond"]]]), cv2.COLOR_BGR2GRAY)[0, 0])
        self.fond_clair = lum_fond > 127
        self.lum_fond = lum_fond
        # surface de la page dans le cadre
        a_titre = bool(reg.get("titre") or reg.get("sousTitre"))
        if H > W:
            haut, bas, marge = (260 if a_titre else 110) * e, H - 190 * e, 24 * e
        else:
            haut, bas, marge = (175 if a_titre else 60) * e, H - 95 * e, 60 * e
        AW, AH = W - 2 * marge, bas - haut
        entier = min(AW / self.ZW, AH / self.ZH)
        decoupe = AH / self.ZH
        cad = reg.get("cadrage", "auto")
        if cad == "auto":
            cad = "decoupe" if entier * self.ZH < 0.62 * AH and AW / decoupe < self.ZW else "entier"
        if cad == "decoupe" and AW / decoupe < self.ZW:
            self.k = decoupe
            self.CW = int(AW / decoupe)
        else:
            self.k = entier
            self.CW = self.ZW
        self.PW, self.PH = int(round(self.CW * self.k)), int(round(self.ZH * self.k))
        self.px = (W - self.PW) // 2
        self.py = int(haut + (AH - self.PH) // 2)
        # couleurs par groupe d'instruments, rangée par rangée
        coupes = sorted(float(c) for c in reg.get("familles") or [])
        rangs = (np.arange(self.PH) + 0.5) / self.PH
        groupe = np.searchsorted(np.array(coupes, np.float32), rangs)
        fam = np.array(amb["familles"], np.float32)[groupe % len(amb["familles"])]
        encre = np.array(amb["encre"], np.float32)
        self.c_encre = ((1 - amb["part"]) * encre + amb["part"] * fam)[:, None, :]
        self.c_eclat = (fam if amb["eclat"] is None else np.broadcast_to(np.array(amb["eclat"], np.float32), fam.shape))[:, None, :]
        # bords adoucis : haut et bas, et les côtés (cache un bord de fenêtre ou une barre de défilement prise dans la zone)
        lignes = np.clip(np.minimum(np.arange(self.PH), self.PH - 1 - np.arange(self.PH)) / max(8, self.PH * 0.035), 0, 1) ** 1.5
        cols = np.arange(self.PW, dtype=np.float32)
        cotes = np.clip((np.minimum(cols, self.PW - 1 - cols) - self.PW * 0.006) / max(6, self.PW * 0.02), 0, 1) ** 1.5
        self.bords = lignes[:, None].astype(np.float32)
        self.bords2d = (lignes[:, None] * cotes[None, :]).astype(np.float32)
        # fond du cadre : nuit, vignette, braises en bas
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        vign = 1 - 0.55 * np.clip(((xx - W / 2) / (W * 0.62)) ** 2 + ((yy - H * 0.5) / (H * 0.62)) ** 2, 0, 1)
        chaud = np.exp(-(((xx - W * 0.5) / (W * 0.7)) ** 2 + ((yy - H) / (H * 0.28)) ** 2))
        self.cadre = np.clip(self.fond * vign[..., None] + chaud[..., None] * BRAISE * amb["braises"], 0, 255).astype(np.float32)
        rng = np.random.default_rng(7)
        self.grains = [np.clip(128 + rng.normal(0, 5, (H // 2, W // 2, 1)), 0, 255).astype(np.uint8).repeat(2, 0).repeat(2, 1).repeat(3, 2)
                       for _ in range(4)]
        self.lueur = float(reg.get("lueur", 1.0))
        self.lam = 0.024 * W * float(reg.get("traine", 1.0))      # longueur de la traînée (px du cadre)
        self._cle, self._base, self._encre = None, None, None

    # --- préparé une fois par page et par fenêtre
    def fenetre(self, xt: float) -> int:
        if self.CW >= self.ZW:
            return 0
        pas = 0.84 * self.CW
        return int(np.clip((xt // pas) * pas - 0.08 * self.CW, 0, self.ZW - self.CW))

    def encre(self, propre: np.ndarray, x_fen: int) -> np.ndarray:
        gris = cv2.cvtColor(propre[:, x_fen:x_fen + self.CW], cv2.COLOR_BGR2GRAY).astype(np.float32)
        if self.fond_clair:   # encre foncée sur fond clair (partition)
            e = (self.lum_fond - gris) / max(30.0, self.lum_fond - 40)
        else:                 # notes claires sur fond sombre (piano roll)
            e = (gris - self.lum_fond) / max(30.0, 215 - self.lum_fond)
        e = np.clip(e, 0, 1)
        e = cv2.resize(e, (self.PW, self.PH), interpolation=cv2.INTER_CUBIC if self.k > 1 else cv2.INTER_AREA)
        return np.clip(e, 0, 1) * self.bords2d

    def preparer(self, cle, propre: np.ndarray, x_fen: int) -> None:
        if cle == self._cle:
            return
        e = self.encre(propre, x_fen)
        base = self.cadre.copy()
        zone = base[self.py:self.py + self.PH, self.px:self.px + self.PW]
        zone += e[..., None] * (self.c_encre * 0.92 - zone)
        self._cle, self._encre, self._base = cle, e, np.clip(base, 0, 255).astype(np.uint8)

    # --- par image
    def image(self, xt: float, energie: float, t: float, numero: int) -> np.ndarray:
        v = self._base.copy()
        x_fen = self._cle[1] if self._cle else 0
        if not np.isnan(xt):
            xo = (xt - x_fen) * self.k                               # position de la tête dans la page (px du cadre)
            lam = self.lam
            a = int(max(0, xo - 6 * lam)); b = int(min(self.PW, xo + 6))
            if b > a:
                xs = np.arange(a, b, dtype=np.float32)
                poids = np.where(xs <= xo + 3, np.exp(-np.maximum(0, xo - xs) / lam), 0)[None, :]
                gain = self.lueur * (0.65 + 0.7 * energie)
                e = self._encre[:, a:b]
                chaud = (e * poids)[..., None] * self.c_eclat * gain
                coeur = chaud * 1.1 + (e * poids ** 3)[..., None] * (110 * gain)
                # lueur floue, calculée au quart sur la bande élargie
                pad = int(14 * max(1.0, self.W / 1080) * 4)
                a2, b2 = max(0, a - pad), min(self.PW, b + pad)
                large = np.zeros((self.PH, b2 - a2, 3), np.float32)
                large[:, a - a2:a - a2 + (b - a)] = chaud
                q = cv2.resize(large, (max(1, (b2 - a2) // 4), max(1, self.PH // 4)), interpolation=cv2.INTER_AREA)
                halo = cv2.GaussianBlur(q, (0, 0), 3) * 2.4 + cv2.GaussianBlur(q, (0, 0), 10) * 3.0
                halo = cv2.resize(halo, (b2 - a2, self.PH))
                halo[:, a - a2:a - a2 + (b - a)] += coeur
                if self.reg.get("teteVisible", True) and 0 <= xo < self.PW:
                    xl = int(round(xo)) - a2
                    ligne = np.zeros((self.PH, b2 - a2), np.float32)
                    cv2.line(ligne, (xl, 0), (xl, self.PH - 1), 1.0, max(1, int(self.W / 1080)), cv2.LINE_AA)
                    lh = cv2.GaussianBlur(ligne, (0, 0), 4 * max(1.0, self.W / 1080))
                    halo += (ligne * 0.45 + lh * 0.7)[..., None] * np.array(self.amb["tete"], np.float32) * self.bords[..., None]
                y0, x0 = self.py, self.px + a2
                roi = v[y0:y0 + self.PH, x0:x0 + (b2 - a2)]
                v[y0:y0 + self.PH, x0:x0 + (b2 - a2)] = np.clip(roi.astype(np.float32) + halo, 0, 255).astype(np.uint8)
        if self.reg.get("respiration"):                               # zoom très lent, 1 à 2 %
            s = 1 + 0.018 * (1 - math.cos(2 * math.pi * t / 16)) / 2
            M = cv2.getRotationMatrix2D((self.W / 2, self.py + self.PH / 2), 0, s)
            v = cv2.warpAffine(v, M, (self.W, self.H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        for y0t, y1t, txt, al in self.textes:
            v[y0t:y1t] = (v[y0t:y1t] * (1 - al) + txt * al).astype(np.uint8)
        return cv2.addWeighted(v, 1, self.grains[numero % 4], 1, -128)
