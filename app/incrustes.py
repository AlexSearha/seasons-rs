"""Textes incrustés par-dessus les vidéos partition / piano roll, dans le style du titre :
une petite ligne orange à la machine à écrire (lieu, date...), puis la phrase en IM Fell English, couleur crème,
avec une ombre douce derrière (pas de bandeau) et un léger halo. Entrée en fondu avec une légère montée.
Le texte reste fixe à l'écran pendant que la caméra bouge derrière, et passe d'un plan à l'autre sans coupure."""
import re
import secrets

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

import polices

POSITIONS = ("haut", "milieu", "bas")
CREME, BRAISE = (239, 227, 200), (224, 122, 46)
ENTREE, SORTIE = 0.6, 0.5          # secondes


def nettoyer(v) -> list[dict]:
    if not isinstance(v, list):
        return []
    out = []
    for x in v[:40]:
        if not isinstance(x, dict):
            continue
        try:
            t = round(float(x.get("t", 0)), 2)
            duree = round(max(1.0, min(30.0, float(x.get("duree", 4)))), 2)
        except (TypeError, ValueError):
            continue
        texte = str(x.get("texte") or "")[:160]
        surtitre = " ".join(str(x.get("surtitre") or "").split())[:60]
        if not texte.strip() and not surtitre:
            continue
        ident = str(x.get("id") or "")
        ident = ident if re.fullmatch(r"[0-9a-z]{4,16}", ident) else secrets.token_hex(4)   # identifiant stable
        out.append({"id": ident, "t": t, "duree": duree, "texte": texte, "surtitre": surtitre,
                    "position": x.get("position") if x.get("position") in POSITIONS else "bas"})
    return sorted(out, key=lambda x: x["t"])


def _police(pid: str, taille: int):
    return ImageFont.truetype(str(polices.fichier_ou_secours(pid, 400)), taille)


def _couper(texte: str, police, largeur: float, max_lignes: int = 3) -> list[str]:
    lignes = []
    for para in texte.replace("\r", "").split("\n"):
        mots, cour = para.split(), ""
        for m in mots:
            essai = f"{cour} {m}".strip()
            if cour and police.getlength(essai) > largeur:
                lignes.append(cour); cour = m
            else:
                cour = essai
        if cour:
            lignes.append(cour)
    return lignes[:max_lignes]


class Incrustes:
    def __init__(self, reg: dict, W: int, H: int):
        self.W, self.H = W, H
        self.liste = nettoyer(reg.get("textes"))
        self.cache = {}
        vertical = H > W
        self.k = (1.0 if vertical else 0.78) * min(W, H) / 1080
        self.centres = ({"haut": 0.30, "milieu": 0.52, "bas": 0.70} if vertical else {"haut": 0.30, "milieu": 0.52, "bas": 0.76})

    def actifs(self, t: float):
        return [(n, x) for n, x in enumerate(self.liste) if x["t"] <= t < x["t"] + x["duree"]]

    def _calque(self, n: int):
        """Bande pré-calculée : (y0, voile, halo RGB, texte RGB, alpha du texte), en float32."""
        if n in self.cache:
            return self.cache[n]
        x, W, H, k = self.liste[n], self.W, self.H, self.k
        f_sur = _police("specialelite", int(30 * k))
        f_txt = _police("imfellenglishsc", int(84 * k))
        lignes = _couper(x["texte"], f_txt, W * 0.84)
        pas = int(92 * k)
        haut_txt = (int(70 * k) if x["surtitre"] else 0) + max(1, len(lignes)) * pas
        bande_h = haut_txt + int(420 * k)
        c = Image.new("RGBA", (W, bande_h), (0, 0, 0, 0)); d = ImageDraw.Draw(c)
        y = (bande_h - haut_txt) / 2
        if x["surtitre"]:
            d.text((W / 2, y + 16 * k), x["surtitre"].upper(), font=f_sur, fill=(*BRAISE, 255), anchor="mm")
            d.line((W / 2 - 60 * k, y + 48 * k, W / 2 + 60 * k, y + 48 * k), fill=(*BRAISE, 200), width=2)
            y += 70 * k
        for i, l in enumerate(lignes):
            d.text((W / 2, y + pas / 2 + i * pas), l, font=f_txt, fill=(*CREME, 255), anchor="mm")
        a = np.array(c).astype(np.float32)
        alpha = a[..., 3:] / 255
        rgb = a[..., 2::-1]                                     # BGR
        halo = cv2.GaussianBlur(rgb * alpha, (0, 0), 14 * k) * 0.35
        # ombre douce : ellipse floue autour du texte
        voile = Image.new("L", (W, bande_h), 0)
        ImageDraw.Draw(voile).ellipse((-0.2 * W, bande_h * 0.18, 1.2 * W, bande_h * 0.82), fill=170)
        voile = np.array(voile.filter(ImageFilter.GaussianBlur(70 * k))).astype(np.float32)[..., None] / 255
        y0 = int(self.centres[x["position"]] * H - bande_h / 2)
        y0 = max(0, min(H - bande_h, y0))
        self.cache[n] = (y0, voile, halo, rgb, alpha)
        return self.cache[n]

    def appliquer(self, v: np.ndarray, t: float) -> np.ndarray:
        """Pose les textes actifs à l'instant t (image BGR uint8)."""
        act = self.actifs(t)
        if not act:
            return v
        v = v.astype(np.float32)
        for n, x in act:
            y0, voile, halo, rgb, alpha = self._calque(n)
            u_in = (t - x["t"]) / min(ENTREE, x["duree"] / 3)
            u_out = (x["t"] + x["duree"] - t) / min(SORTIE, x["duree"] / 3)
            a = min(1.0, u_in, u_out)
            a = max(0.0, a * a * (3 - 2 * a))
            dy = int(round((1 - min(1.0, max(0.0, u_in))) * 22 * self.k))      # légère montée à l'entrée
            h = rgb.shape[0]
            y = max(0, min(self.H - h, y0 + dy))
            zone = v[y:y + h]
            zone *= 1 - voile * 0.66 * a
            zone += halo * a
            al = alpha * a
            zone *= 1 - al
            zone += rgb * al
        return np.clip(v, 0, 255).astype(np.uint8)
