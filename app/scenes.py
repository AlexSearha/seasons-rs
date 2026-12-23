"""Scènes des vidéos partition / piano roll, et montage en plans.

Une vidéo est découpée en plans ; chaque plan a sa scène :
- vues fixes : « statique » (Statique lumineux), « lanterne », « archive », « braises » ;
- caméras : « camera » (la caméra qui suit, d'origine), et les caméras 3D « survol », « orbite », « strates », « epaule ».
Toutes partent de la même analyse et des mêmes pages propres (la page sans la tête de lecture du logiciel).
Entre deux plans : cut, fondu, flash ou glissé (la caméra 3D passe d'une position à l'autre sans couper).
"""
import math

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import polices
import statique

FPS = 30
FIXES = ("statique", "lanterne", "archive", "braises")
CAMERAS_3D = ("survol", "orbite", "strates", "epaule")
SCENES = FIXES + ("camera",) + CAMERAS_3D
TRANSITIONS = ("cut", "fondu", "flash", "glisse")
NOMS = {"statique": "Statique lumineux", "lanterne": "Lanterne", "archive": "Archive", "braises": "Braises",
        "camera": "Caméra qui suit", "survol": "Survol", "orbite": "Orbite", "strates": "Strates", "epaule": "Caméra épaule"}
DUREE_TRANSITION = {"fondu": 12, "flash": 10, "glisse": 24}
BRAISE = np.array((46, 122, 224), np.float32)


# ---------------------------------------------------------------- plans
def plans_du_clip(c: dict) -> list[dict]:
    """Plans de l'extrait, triés ; le premier commence au début de l'extrait (t = None)."""
    reg = c["ecran"]
    plans = reg.get("plans") or [{"t": None, "scene": "statique" if reg.get("mode") == "statique" else "camera"}]
    out = []
    for k, pl in enumerate(sorted(plans, key=lambda x: -1 if x.get("t") is None else float(x["t"]))):
        t = None if k == 0 else float(pl["t"])
        if t is not None and not (c["debut"] + 0.3 < t < c["fin"] - 0.3):
            continue
        out.append({"t": t, "scene": pl.get("scene") if pl.get("scene") in SCENES else "statique",
                    "intensite": float(pl.get("intensite", 1.0)), "transition": pl.get("transition", "cut") if k else "cut"})
    return out


def nettoyer_plans(v, base_mode: str) -> list[dict]:
    if not isinstance(v, list):
        return [{"t": None, "scene": base_mode, "intensite": 1.0, "transition": "cut"}]
    plans = []
    for pl in v[:40]:
        if not isinstance(pl, dict):
            continue
        try:
            t = None if pl.get("t") is None else round(float(pl["t"]), 3)
            inten = round(max(0.3, min(2.0, float(pl.get("intensite", 1.0)))), 2)
        except (TypeError, ValueError):
            continue
        plans.append({"t": t, "scene": pl.get("scene") if pl.get("scene") in SCENES else "statique", "intensite": inten,
                      "transition": pl.get("transition") if pl.get("transition") in TRANSITIONS else "cut",
                      "raison": str(pl["raison"])[:240] if pl.get("raison") else None})
    plans.sort(key=lambda x: -1 if x["t"] is None else x["t"])
    if not plans or plans[0]["t"] is not None:
        plans.insert(0, {"t": None, "scene": base_mode, "intensite": 1.0, "transition": "cut"})
    plans[0]["t"] = None
    sortie, vus = [plans[0]], set()
    for pl in plans[1:]:
        if pl["t"] is None or round(pl["t"], 1) in vus:
            continue
        vus.add(round(pl["t"], 1)); sortie.append(pl)
    return sortie


def bornes(c: dict) -> list[tuple[int, int, dict]]:
    i0, i1 = int(round(c["debut"] * FPS)), int(round(c["fin"] * FPS))
    plans = plans_du_clip(c)
    debuts = [i0] + [int(round(p["t"] * FPS)) for p in plans[1:]]
    return [(debuts[k], debuts[k + 1] if k + 1 < len(debuts) else i1, plans[k]) for k in range(len(plans))]


# ---------------------------------------------------------------- outils
def lueur(chaud, s1=3, s2=10, k1=2.4, k2=3.0):
    """Lueur floue calculée au quart de la taille."""
    h, w = chaud.shape[:2]
    q = cv2.resize(chaud, (max(1, w // 4), max(1, h // 4)), interpolation=cv2.INTER_AREA)
    return cv2.resize(cv2.GaussianBlur(q, (0, 0), s1) * k1 + cv2.GaussianBlur(q, (0, 0), s2) * k2, (w, h))


def calque_textes(reg: dict, W: int, H: int, titre=(239, 227, 200), sous=(224, 122, 46), site=(181, 156, 128)) -> list:
    """Titre, ligne orange et SEASONSNOVEL.COM, en bandes à mélanger (couleurs RGB)."""
    calque = Image.new("RGBA", (W, H), (0, 0, 0, 0)); dr = ImageDraw.Draw(calque)
    e = min(W, H) / 1080
    p_titre = ImageFont.truetype(str(polices.fichier_ou_secours("imfellenglishsc", 400)), max(8, int((72 if H > W else 60) * e)))
    machine = lambda t: ImageFont.truetype(str(polices.fichier_ou_secours("specialelite", 400)), max(6, int(t * e)))
    haut = (150 if H > W else 90) * e
    if reg.get("titre"):
        t = reg["titre"]
        dr.text((W / 2, haut), " ".join(t.upper()) if len(t) <= 12 else t.upper(), font=p_titre, fill=(*titre, 240), anchor="mm")
    if reg.get("sousTitre"):
        dr.text((W / 2, haut + (82 if H > W else 66) * e), reg["sousTitre"].upper(), font=machine(30 if H > W else 26), fill=(*sous, 240), anchor="mm")
    dr.text((W / 2, H - (120 if H > W else 60) * e), "SEASONSNOVEL.COM", font=machine(26 if H > W else 22), fill=(*site, 210), anchor="mm")
    a = np.array(calque)
    lignes = np.nonzero(a[..., 3].max(1))[0]
    bandes = []
    if lignes.size:
        for g in np.split(lignes, np.nonzero(np.diff(lignes) > 1)[0] + 1):
            y0, y1 = int(g[0]), int(g[-1]) + 1
            bandes.append((y0, y1, a[y0:y1, :, 2::-1].astype(np.float32), a[y0:y1, :, 3:].astype(np.float32) / 255))
    return bandes


def poser(v: np.ndarray, bandes: list) -> np.ndarray:
    for y0, y1, txt, al in bandes:
        v[y0:y1] = v[y0:y1] * (1 - al) + txt * al
    return v


def ressort(etat, cible, raideur, dt=1 / FPS):
    x, v = etat
    a = raideur * raideur * (cible - x) - 2 * raideur * v
    v = v + a * dt
    return (x + v * dt, v)


# ---------------------------------------------------------------- contexte partagé par toutes les scènes d'une vidéo
class Contexte:
    def __init__(self, pid: str, p: dict, c: dict, an: dict, echelle: float = 1.0):
        """echelle < 1 : aperçu animé (image plus petite, texture des caméras 3D allégée)."""
        import ecran
        self.ecran = ecran
        self.pid, self.p, self.c, self.an = pid, p, c, an
        self.reg = reg = c["ecran"]
        self.sw, self.sh = ecran.taille_travail(p)
        self.f = ecran.fichier_source(pid, p)
        self.W_final, self.H_final = ecran.FORMATS[reg["format"]]
        self.echelle = echelle
        self.W, self.H = (int(round(self.W_final * echelle / 4)) * 4, int(round(self.H_final * echelle / 4)) * 4)
        self.e = min(self.W, self.H) / 1080
        self.textes = calque_textes(reg, self.W, self.H)
        self.st = statique.Statique(reg, an, self.sw, self.sh, self.textes, (self.W, self.H))
        self.amb = self.st.amb
        self.pages = {}
        self.n = len(an["xs_plein"])
        self.x = None
        self._source, self._i_source = None, None
        self._texture = None
        self.lum = self.st.lum_fond

    def page(self, s: int) -> np.ndarray:
        if s not in self.pages:
            self.pages[s] = statique.page_propre(self.pid, self.f, self.an, s, self.sw, self.sh, self.st.zone)
        return self.pages[s]

    def etat(self, i: int):
        """Tête de lecture (px de la zone, ou nan), dernière position connue, page, énergie, attaque, hauteur d'activité."""
        i = max(0, min(self.n - 1, i))
        x = self.an["xs_plein"][i]
        xt = float(x) * self.st.kx - self.st.zone[0] if not np.isnan(x) else np.nan
        if not np.isnan(xt):
            self.x = xt
        if self.x is None:
            self.x = 0.0
        fy = float(self.an["focus"][min(i, len(self.an["focus"]) - 1)]) * self.sh / self.an["taille"][1] - self.st.zone[1]
        e = float(self.an["energie"][i]) if i < len(self.an["energie"]) else 0.5
        att = bool(self.an["attaques"][i]) if i < len(self.an["attaques"]) else False
        return xt, self.x, statique.segment(self.an, i), e, att, fy

    def source(self, i: int) -> np.ndarray:
        """Image de l'enregistrement (taille de travail) : lecture continue pendant le rendu."""
        if self._source is None or self._i_source is None or i < self._i_source or i > self._i_source + 90:
            self._source = self.ecran.images(self.f, self.sw, self.sh, debut=i / FPS)
            self._i_source, self._img = i - 1, None
        while self._i_source < i:
            img = next(self._source, None)
            if img is None:
                break
            self._img, self._i_source = img, self._i_source + 1
        return self._img

    def texture(self):
        if self._texture is None:
            self._texture = Texture(self)
        return self._texture

    def grain(self, v: np.ndarray, k: int) -> np.ndarray:
        v = np.clip(v, 0, 255).astype(np.uint8)
        return cv2.addWeighted(v, 1, self.st.grains[k % 4], 1, -128)


# ---------------------------------------------------------------- vues fixes
class Scene:
    trois_d = False

    def __init__(self, ctx: Contexte, plan: dict, i0: int, i1: int):
        self.ctx, self.plan, self.i0, self.i1 = ctx, plan, i0, i1
        self.k = plan.get("intensite", 1.0)

    def avancer(self, i: int) -> None:
        """Fait évoluer l'état (ressorts, particules) sans dessiner : pour l'aperçu."""

    def image(self, i: int, k: int) -> np.ndarray:
        raise NotImplementedError


class Fixe(Scene):
    def base(self, i: int, k: int):
        ctx, st = self.ctx, self.ctx.st
        xt, x, s, e, att, fy = ctx.etat(i)
        xf = st.fenetre(x)
        st.preparer((s, xf), ctx.page(s), xf)
        st.lueur = float(ctx.reg.get("lueur", 1.0)) * (self.k if self.plan["scene"] == "statique" else 1.0)
        return xt, x, xf, e, att


class StatiqueLumineux(Fixe):
    def image(self, i, k):
        xt, x, xf, e, att = self.base(i, k)
        return self.ctx.st.image(xt, e, (i - self.i0) / FPS, k)


class Lanterne(Fixe):
    """Toute la page dans la nuit ; une lumière de lanterne vacillante suit la tête de lecture."""
    def image(self, i, k):
        st, W, H = self.ctx.st, self.ctx.W, self.ctx.H
        xt, x, xf, e, att = self.base(i, k)
        t = (i - self.i0) / FPS
        v = st.image(xt, e, t, k).astype(np.float32)
        xo = st.px + (x - xf) * st.k
        xx = np.arange(W, dtype=np.float32)
        vac = 0.93 + 0.05 * math.sin(t * 7.3) + 0.03 * math.sin(t * 13.1 + 1)
        larg = 0.17 * W / max(0.5, self.k)
        lx = (0.09 / self.k) + 0.95 * vac * np.exp(-((xx - xo) / larg) ** 2) + 0.25 * np.exp(-((xx - xo) / (2.6 * larg)) ** 2)
        yy = np.arange(H, dtype=np.float32)
        ech = self.ctx.e
        dedans = np.clip(np.minimum((yy - (st.py - 40 * ech)) / (60 * ech), (st.py + st.PH + 260 * ech - yy) / (260 * ech)), 0, 1)
        v *= (1 - dedans[:, None] * (1 - np.clip(lx, 0, 1)[None, :]))[..., None]
        v += (np.exp(-((xx - xo) / (1.3 * larg)) ** 2)[None, :] * dedans[:, None])[..., None] * BRAISE * 0.10 * vac
        return np.clip(v, 0, 255).astype(np.uint8)


class Archive(Fixe):
    """Document d'époque : parchemin, encre brune, bords brûlés, crayon rouge, travelling très lent."""
    def __init__(self, ctx, plan, i0, i1):
        super().__init__(ctx, plan, i0, i1)
        W, H = ctx.W, ctx.H
        r = np.random.default_rng(11)

        def bruit(n, s):
            n = max(1, int(round(n * ctx.e)))
            b = cv2.resize(r.normal(0, 1, (max(2, H // n), max(2, W // n))).astype(np.float32), (W, H), interpolation=cv2.INTER_CUBIC)
            return cv2.GaussianBlur(b, (0, 0), max(0.6, s * ctx.e))
        tache = bruit(24, 20) * 14 + bruit(6, 3) * 5 + r.normal(0, 3, (H, W)).astype(np.float32)
        self.papier = np.array((112, 150, 176), np.float32)[None, None, :] + tache[..., None] * np.array((0.8, 0.95, 1.0), np.float32)
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        d = (np.abs((xx - W / 2) / (W * 0.5)) ** 8 + np.abs((yy - H / 2) / (H * 0.5)) ** 8) ** (1 / 8) + bruit(10, 6) * 0.025
        self.brule = (np.clip((d - 0.9) / 0.1, 0, 1) ** 1.5)[..., None] * 0.92
        self.textes = calque_textes(ctx.reg, W, H, (40, 28, 22), (150, 40, 40), (70, 55, 45))

    def image(self, i, k):
        ctx, st, W, H = self.ctx, self.ctx.st, self.ctx.W, self.ctx.H
        xt, x, xf, e, att = self.base(i, k)
        xo = (x - xf) * st.k
        cols = np.arange(st.PW, dtype=np.float32)[None, :]
        v = self.papier.copy()
        zone = v[st.py:st.py + st.PH, st.px:st.px + st.PW]
        recent = np.exp(-np.maximum(0, xo - cols) / (st.lam * 1.2)) * (cols <= xo + 2)
        encre, rouge = np.array((30, 38, 52), np.float32), np.array((40, 45, 150), np.float32)
        couleur = encre * (1 - recent[..., None]) + rouge * recent[..., None]
        zone += (st._encre * 0.92)[..., None] * (couleur - zone)
        if ctx.reg.get("teteVisible", True) and 0 <= xo < st.PW:
            lg = np.zeros((st.PH, st.PW), np.float32)
            cv2.line(lg, (int(xo), 0), (int(xo), st.PH - 1), 1.0, max(1, W // 540), cv2.LINE_AA)
            zone += (lg * 0.55 + cv2.GaussianBlur(lg, (0, 0), 3) * 0.3)[..., None] * (rouge - zone)
        v = poser(v, self.textes)
        xx = np.arange(W, dtype=np.float32)
        v *= (0.86 + 0.18 * np.exp(-((xx - st.px - xo) / (0.35 * W)) ** 2))[None, :, None]
        u = (i - self.i0) / max(1, self.i1 - self.i0)
        M = cv2.getRotationMatrix2D((W / 2 + 20 * u * self.k, H / 2), 0.3 * u * self.k, 1 + 0.035 * u * self.k)
        v = cv2.warpAffine(np.clip(v, 0, 255).astype(np.uint8), M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT).astype(np.float32)
        v = v * (1 - self.brule) + np.array((8, 10, 14), np.float32) * self.brule
        return ctx.grain(v, k)


class Braises(Fixe):
    """Statique lumineux + des escarbilles qui s'envolent lentement des notes jouées."""
    def __init__(self, ctx, plan, i0, i1):
        super().__init__(ctx, plan, i0, i1)
        self.parts = np.zeros((0, 7), np.float32)   # x, y, vx, vy, âge, vie, taille
        self.r = np.random.default_rng(5)
        self.echelle = ctx.W / 1080

    def avancer(self, i):
        ctx, st = self.ctx, self.ctx.st
        xt, x, s, e, att, fy = ctx.etat(i)
        xf = st.fenetre(x)
        st.preparer((s, xf), ctx.page(s), xf)
        xo = (x - xf) * st.k
        a = int(np.clip(xo - 4, 0, st.PW - 1)); b = int(np.clip(xo + 1, 1, st.PW))
        lignes = np.nonzero(st._encre[:, a:b].max(1) > 0.45)[0] if b > a else np.array([])
        n = self.r.poisson((2.5 + 6 * e) * self.k) if lignes.size and not np.isnan(xt) else 0
        if n:
            y = lignes[self.r.integers(0, lignes.size, n)].astype(np.float32) + st.py
            xx = st.px + xo + self.r.uniform(-4, 2, n)
            sc = self.echelle
            nouv = np.stack([xx, y, self.r.uniform(-12, 12, n) * sc, -self.r.uniform(30, 90, n) * sc, np.zeros(n),
                             self.r.uniform(1.4, 3.2, n), self.r.uniform(1.0, 2.6, n) * sc], 1)
            self.parts = np.concatenate([self.parts, nouv.astype(np.float32)])
        P = self.parts
        if len(P):
            t = i / FPS
            P[:, 2] += np.sin(t * 1.7 + P[:, 1] * 0.02) * 6 * self.echelle / FPS
            P[:, 0] += P[:, 2] / FPS; P[:, 1] += P[:, 3] / FPS
            P[:, 3] *= 0.995; P[:, 4] += 1 / FPS
            self.parts = P[P[:, 4] < P[:, 5]][-1500:]

    def image(self, i, k):
        st, W, H = self.ctx.st, self.ctx.W, self.ctx.H
        xt, x, xf, e, att = self.base(i, k)
        v = st.image(xt, e, (i - self.i0) / FPS, k).astype(np.float32)
        self.avancer(i)
        if len(self.parts):
            calque = np.zeros((H, W, 3), np.float32)
            for px, py, _, _, age, vie, taille in self.parts:
                u = age / vie
                viv = (1 - u) ** 1.4 * min(1, age * 6)
                col = (np.array((150, 225, 255)) * (1 - u) + np.array((40, 90, 220)) * u) * viv
                cv2.circle(calque, (int(px * 4), int(py * 4)), max(1, int(taille * 4)), tuple(float(z) for z in col), -1, cv2.LINE_AA, 2)
            v += calque + lueur(calque, 2, 6, 1.2, 1.4)
        return np.clip(v, 0, 255).astype(np.uint8)


class CameraQuiSuit(Scene):
    """La caméra d'origine : suit la tête, zoome avec le son, bascule (image de l'enregistrement habillée)."""
    def __init__(self, ctx, plan, i0, i1):
        super().__init__(ctx, plan, i0, i1)
        e = ctx.ecran
        reg = dict(ctx.reg); reg["mouvement"] = float(reg.get("mouvement", 1.0)) * self.k
        self.hab = e.Habillage(reg, ctx.an, ctx.sw, ctx.sh)
        self.cam = e.trajet(ctx.an, reg, i0, i1, ctx.sw, ctx.sh, ctx.W_final, ctx.H_final)
        self.kx = ctx.sw / ctx.an["taille"][0]

    def image(self, i, k):
        ctx = self.ctx
        src = ctx.source(i)
        if src is None:
            return np.zeros((ctx.H, ctx.W, 3), np.uint8)
        x = ctx.an["xs"][min(i, len(ctx.an["xs"]) - 1)]
        cam = self.cam[min(max(0, i - self.i0), len(self.cam) - 1)]
        v = self.hab.image(src, cam, None if np.isnan(x) else float(x) * self.kx)
        if v.shape[1] != ctx.W:
            v = cv2.resize(v, (ctx.W, ctx.H), interpolation=cv2.INTER_AREA)
        return v


# ---------------------------------------------------------------- caméras 3D
class Texture:
    """La page propre en texture (encre + lueur au passage de la tête), pour les caméras 3D."""
    def __init__(self, ctx: Contexte):
        self.ctx = ctx
        st = ctx.st
        self.S = min(2.0, 3200 / st.ZW) * (1.0 if ctx.echelle >= 1 else max(0.35, ctx.echelle * 1.1))
        self.TW, self.TH = int(st.ZW * self.S), int(st.ZH * self.S)
        self.U = self.TW / 2278                     # les distances de caméra ont été réglées pour 2278 px de large
        amb = ctx.amb
        coupes = np.array(sorted(ctx.reg.get("familles") or []), np.float32)
        rangs = (np.arange(self.TH) + 0.5) / self.TH
        self.groupe = np.searchsorted(coupes, rangs)
        if not coupes.size:                          # sans familles tracées : trois bandes égales (pour Strates)
            self.couches = np.minimum((rangs * 3).astype(int), 2)
        else:
            self.couches = self.groupe
        self.nb_couches = int(self.couches.max()) + 1
        fam = np.array(amb["familles"], np.float32)[self.groupe % len(amb["familles"])]
        encre = np.array(amb["encre"], np.float32)
        self.c_encre = ((1 - amb["part"]) * encre + amb["part"] * fam)[:, None, :]
        self.c_eclat = (fam if amb["eclat"] is None else np.broadcast_to(np.array(amb["eclat"], np.float32), fam.shape))[:, None, :]
        self.tete = np.array(amb["tete"], np.float32)
        self.seg = None

    def preparer(self, s: int) -> None:
        if s == self.seg:
            return
        st, ctx = self.ctx.st, self.ctx
        g = cv2.cvtColor(ctx.page(s), cv2.COLOR_BGR2GRAY).astype(np.float32)
        if st.fond_clair:
            e = (st.lum_fond - g) / max(30.0, st.lum_fond - 40)
        else:
            e = (g - st.lum_fond) / max(30.0, 215 - st.lum_fond)
        e = cv2.resize(np.clip(e, 0, 1), (self.TW, self.TH), interpolation=cv2.INTER_CUBIC).clip(0, 1)
        cols = np.arange(self.TW, dtype=np.float32); lig = np.arange(self.TH, dtype=np.float32)
        bx = np.clip((np.minimum(cols, self.TW - 1 - cols) - self.TW * 0.006) / (self.TW * 0.02), 0, 1)
        by = np.clip(np.minimum(lig, self.TH - 1 - lig) / (self.TH * 0.03), 0, 1)
        self.bords = (by[:, None] * bx[None, :]).astype(np.float32)
        self.e = e * self.bords
        self.couleur_toute = self.e[..., None] * self.c_encre
        self.seg = s

    def image(self, x: float, energie: float, couche=None, avec_tete=True) -> np.ndarray:
        """Texture colorée avec la lueur au passage de la tête (x en px de texture)."""
        if couche is None:
            base, e_c = self.couleur_toute, self.e
        else:
            m = (self.couches == couche)[:, None]
            e_c = self.e * m
            base = e_c[..., None] * self.c_encre
        lam = 26 * self.S * float(self.ctx.reg.get("traine", 1.0))
        a = int(max(0, x - 6 * lam)); b = int(min(self.TW, x + 6))
        tex = base.copy()
        if b > a:
            xs = np.arange(a, b, dtype=np.float32)
            poids = np.where(xs <= x + 3, np.exp(-np.maximum(0, x - xs) / lam), 0)[None, :]
            gain = float(self.ctx.reg.get("lueur", 1.0)) * (0.65 + 0.7 * energie)
            e = e_c[:, a:b]
            chaud = (e * poids)[..., None] * self.c_eclat * gain
            pad = int(60 * self.S)
            a2, b2 = max(0, a - pad), min(self.TW, b + pad)
            large = np.zeros((self.TH, b2 - a2, 3), np.float32); large[:, a - a2:b - a2] = chaud
            halo = lueur(large) + large * 1.1
            halo[:, a - a2:b - a2] += (e * poids ** 3)[..., None] * 110 * gain
            if avec_tete and self.ctx.reg.get("teteVisible", True):
                lg = np.zeros((self.TH, b2 - a2), np.float32)
                xl = int(round(x)) - a2
                if 0 <= xl < b2 - a2:
                    cv2.line(lg, (xl, 0), (xl, self.TH - 1), 1.0, max(1, int(self.S)), cv2.LINE_AA)
                    halo += (lg * 0.5 + cv2.GaussianBlur(lg, (0, 0), 3.5 * self.S) * 0.8)[..., None] * self.tete * self.bords[:, a2:b2, None]
            tex[:, a2:b2] += halo
        return np.clip(tex, 0, 255)


class Camera3D(Scene):
    """Base des caméras 3D : la page est un plan dans l'espace ; la caméra vise un point de la page."""
    trois_d = True

    def __init__(self, ctx, plan, i0, i1):
        super().__init__(ctx, plan, i0, i1)
        self.tex = ctx.texture()
        T = self.tex
        self.U = T.U
        W, H = ctx.W, ctx.H
        self.focal = (H / 2) / math.tan(math.radians(21))
        self.K = np.array([[self.focal, 0, W / 2], [0, self.focal, H / 2], [0, 0, 1]])
        self.cx = self.cy = None
        self.fond = self._fond()
        r = np.random.default_rng(4)
        n = 220
        U = self.U
        self.P = np.column_stack([r.uniform(-0.2, 1.2, n) * T.TW, r.uniform(-0.2, 1.2, n) * T.TH, -r.uniform(30, 1500, n) * U])
        self.V = np.column_stack([r.uniform(-8, 8, n), -r.uniform(4, 18, n), r.uniform(-4, 4, n)]) * U
        self.taille = r.uniform(0.8, 2.4, n)
        self.phase = r.uniform(0, 6.28, n)
        self.dernier_t = None

    def _fond(self):
        W, H = self.ctx.W, self.ctx.H
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        chaud = np.exp(-(((xx - W * 0.5) / (W * 0.8)) ** 2 + ((yy - H * 1.05) / (H * 0.35)) ** 2))
        vign = 1 - 0.5 * np.clip(((xx - W / 2) / (W * 0.7)) ** 2 + ((yy - H / 2) / (H * 0.6)) ** 2, 0, 1)
        fond = np.array(self.ctx.amb["fond"], np.float32)
        return np.clip(fond * vign[..., None] + chaud[..., None] * BRAISE * self.ctx.amb["braises"], 0, 255).astype(np.float32)

    # --- position de la caméra
    def suivre(self, i):
        ctx, T = self.ctx, self.tex
        xt, x, s, e, att, fy = ctx.etat(i)
        T.preparer(s)
        xs, ys = x * T.S, fy * T.S
        if self.cx is None:
            self.cx, self.cy = (xs, 0.0), (ys, 0.0)
        return xs, ys, e, att

    def camera(self, i):
        """(cible x, cible y, distance, yaw, pitch, roll) ; fait avancer les ressorts d'une image."""
        raise NotImplementedError

    def avancer(self, i):
        self.camera(i)

    @staticmethod
    def melanger(a, b, w):
        w = w * w * (3 - 2 * w)
        out = [a[k] + (b[k] - a[k]) * w for k in range(6)]
        out[2] = math.exp(math.log(a[2]) + (math.log(b[2]) - math.log(a[2])) * w)
        return tuple(out)

    def matrices(self, cam):
        cx, cy, dist, yaw, pitch, roll = cam
        h = np.array([math.sin(yaw), math.cos(yaw), 0.0])
        cible = np.array([cx, cy, 0.0])
        C = cible + dist * (math.sin(pitch) * h + math.cos(pitch) * np.array([0, 0, -1.0]))
        fwd = cible - C; fwd /= np.linalg.norm(fwd)
        up = -h if pitch > 1e-3 else np.array([0, -1.0, 0])
        r = np.cross(fwd, up); r /= np.linalg.norm(r)
        u = np.cross(r, fwd)
        c, s = math.cos(roll), math.sin(roll)
        r, u = c * r + s * u, -s * r + c * u
        return np.stack([r, -u, fwd]), C

    def homographie(self, R, C, z0=0.0):
        return self.K @ np.column_stack([R[:, 0], R[:, 1], R[:, 2] * z0 - R @ C])

    def plan_projete(self, tex, Hm, R, C, z0, brouillard):
        W, H, T = self.ctx.W, self.ctx.H, self.tex
        plan = cv2.warpPerspective(tex, Hm, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        masque = cv2.warpPerspective(np.ones((T.TH // 4, T.TW // 4), np.float32), Hm @ np.diag([4.0, 4.0, 1.0]), (W, H),
                                     flags=cv2.INTER_LINEAR, borderValue=0)
        # profondeur de chaque pixel (grille grossière), pour le brouillard et le flou du lointain
        pas = 8
        gy, gx = np.mgrid[0:H:pas, 0:W:pas].astype(np.float64)
        pts = np.linalg.inv(Hm) @ np.stack([gx.ravel(), gy.ravel(), np.ones(gx.size)])
        w = pts[2]
        X = np.stack([pts[0] / w, pts[1] / w, np.full(w.shape, z0)])
        d = (R[2] @ (X - C[:, None])).reshape(gx.shape)
        d[w.reshape(gx.shape) <= 0] = 1e9
        d = cv2.resize(d.astype(np.float32), (W, H), interpolation=cv2.INTER_LINEAR)
        loin = np.clip((d - brouillard[0] * self.U) / ((brouillard[1] - brouillard[0]) * self.U), 0, 1)
        petit = cv2.resize(plan, (W // 4, H // 4), interpolation=cv2.INTER_AREA)
        flou = cv2.resize(cv2.GaussianBlur(petit, (0, 0), 2.5), (W, H))
        kf = np.clip(loin * 1.4, 0, 1)[..., None]
        plan = plan * (1 - kf) + flou * kf
        return plan, (masque * (1 - 0.85 * loin))[..., None]

    def cendres(self, R, C, i):
        W, H, T = self.ctx.W, self.ctx.H, self.tex
        t = i / FPS
        if self.dernier_t is not None:
            self.P += self.V * max(0.0, min(0.2, t - self.dernier_t))
        self.dernier_t = t
        self.P[:, 1] = np.where(self.P[:, 1] < -0.2 * T.TH, 1.2 * T.TH, self.P[:, 1])
        q = R @ (self.P.T - C[:, None])
        z = q[2]; ok = z > 50 * self.U
        x = self.focal * q[0, ok] / z[ok] + W / 2; y = self.focal * q[1, ok] / z[ok] + H / 2
        calque = np.zeros((H // 2, W // 2, 3), np.float32)
        for xi, yi, zi, ti, ph in zip(x, y, z[ok], self.taille[ok], self.phase[ok]):
            if 0 <= xi < W and 0 <= yi < H:
                rayon = max(1, int(ti * self.focal / zi * 3 * self.U))
                viv = (0.5 + 0.5 * math.sin(t * 2 + ph)) * 0.8 + 0.2
                cv2.circle(calque, (int(xi * 2), int(yi * 2)), min(rayon, 40), tuple(float(c) * viv for c in (90, 150, 230)), -1, cv2.LINE_AA, 2)
        return cv2.resize(cv2.GaussianBlur(calque, (0, 0), 1.2), (W, H))

    BROUILLARD = (2600, 4200)

    def rendu(self, cam, i, k, separation=None):
        """Dessine la page vue par la caméra `cam`."""
        ctx, T = self.ctx, self.tex
        xt, x, s, e, att, fy = ctx.etat(i)
        T.preparer(s)
        R, C = self.matrices(cam)
        if separation:                         # strates : une couche par famille, à des profondeurs différentes
            v = self.fond.copy()
            n = T.nb_couches
            profs = [(c - (n - 1) / 2) * 260 * self.U * separation for c in range(n)]
            for c in sorted(range(n), key=lambda c: -float(R[2] @ (np.array([cam[0], cam[1], profs[c]]) - C))):
                Hm = self.homographie(R, C, profs[c])
                plan, vis = self.plan_projete(T.image(x * T.S, e, c, avec_tete=(c == 0)), Hm, R, C, profs[c], (2000, 4600))
                v += plan * vis
                cad = np.zeros((T.TH // 2, T.TW // 2), np.float32)
                cv2.rectangle(cad, (1, 1), (T.TW // 2 - 2, T.TH // 2 - 2), 1.0, 2)
                v += cv2.warpPerspective(cad, Hm @ np.diag([2.0, 2.0, 1.0]), (ctx.W, ctx.H), flags=cv2.INTER_LINEAR)[..., None] * BRAISE * 0.18 * separation
        else:
            Hm = self.homographie(R, C)
            plan, vis = self.plan_projete(T.image(x * T.S, e), Hm, R, C, 0.0, self.BROUILLARD)
            v = self.fond * (1 - vis) + (self.fond + plan) * vis
        v = v + self.cendres(R, C, i)
        v = poser(v, ctx.textes)
        return ctx.grain(v, k)

    def image(self, i, k):
        return self.rendu(self.camera(i), i, k)


class Survol(Camera3D):
    """Vol rasant au-dessus de la page, derrière la tête de lecture : la musique file vers l'horizon."""
    BROUILLARD = (1500, 3600)

    def camera(self, i):
        xs, ys, e, att = self.suivre(i)
        t, k, U = (i - self.i0) / FPS, self.k, self.U
        self.cx = ressort(self.cx, xs + 220 * U, 2.5)
        self.cy = ressort(self.cy, ys, 1.2)
        return (self.cx[0], self.cy[0], (1250 - 220 * e) * U, math.radians(-78 + 6 * k * math.sin(t * 0.5)),
                math.radians(63 + 3 * k * math.sin(t * 0.37)), math.radians(2.5 * k * math.sin(t * 0.6)))


class Orbite(Camera3D):
    """La caméra tourne lentement autour de la tête de lecture, inclinée, et respire avec la musique."""
    BROUILLARD = (1900, 4200)

    def camera(self, i):
        xs, ys, e, att = self.suivre(i)
        u = (i - self.i0) / max(1, self.i1 - self.i0)
        t, k, U = (i - self.i0) / FPS, self.k, self.U
        self.cx = ressort(self.cx, xs, 2.0)
        self.cy = ressort(self.cy, ys, 1.0)
        return (self.cx[0], self.cy[0], (1900 - 350 * e) * U, math.radians(-35 * k + 70 * k * u),
                math.radians(42 + 6 * math.sin(t * 0.4)), 0.0)


class Strates(Camera3D):
    """Chaque famille d'instruments sur son propre plan, à des profondeurs différentes."""
    def camera(self, i):
        xs, ys, e, att = self.suivre(i)
        t, k, U = (i - self.i0) / FPS, self.k, self.U
        self.cx = ressort(self.cx, xs + 80 * U, 2.2)
        self.cy = ressort(self.cy, self.tex.TH * 0.5, 1.0)
        return (self.cx[0], self.cy[0], (2300 - 300 * e) * U, math.radians(-50 + 22 * k * math.sin(t * 0.45)),
                math.radians(48 + 6 * math.sin(t * 0.3)), 0.0)

    def image(self, i, k):
        return self.rendu(self.camera(i), i, k, separation=self.k)


class Epaule(Camera3D):
    """Caméra à l'épaule, comme un reporter de guerre : tremblement, roulis, secousses sur les attaques."""
    BROUILLARD = (1700, 3800)

    def __init__(self, ctx, plan, i0, i1):
        super().__init__(ctx, plan, i0, i1)
        self.secousse = 0.0
        r = np.random.default_rng(9)
        self.bruit = [np.cumsum(r.normal(0, 1, max(60, i1 - i0 + 60))) for _ in range(4)]

    def camera(self, i):
        xs, ys, e, att = self.suivre(i)
        if att and e > 0.3:
            self.secousse = min(1.0, self.secousse + 0.6)
        self.secousse *= 0.9
        t, kk, U = (i - self.i0) / FPS, self.k, self.U
        j = max(0, min(len(self.bruit[0]) - 1, i - self.i0))
        lisse = lambda b: (b[j] - b[max(0, j - 25)]) / 25.0
        tremble = (0.6 + 1.6 * self.secousse) * kk
        self.cx = ressort(self.cx, xs + 60 * U, 3.5)
        self.cy = ressort(self.cy, ys, 2.0)
        return (self.cx[0] + 18 * U * lisse(self.bruit[3]) * tremble, self.cy[0], (1500 - 250 * e - 160 * self.secousse) * U,
                math.radians(-30 + 6 * math.sin(t * 0.3) + 3 * lisse(self.bruit[0]) * tremble),
                math.radians(48 + 2 * lisse(self.bruit[1]) * tremble),
                math.radians(-6 + 5 * e + 2.5 * lisse(self.bruit[2]) * tremble))


CLASSES = {"statique": StatiqueLumineux, "lanterne": Lanterne, "archive": Archive, "braises": Braises,
           "camera": CameraQuiSuit, "survol": Survol, "orbite": Orbite, "strates": Strates, "epaule": Epaule}


# ---------------------------------------------------------------- montage : enchaînement des plans
class Montage:
    def __init__(self, ctx: Contexte):
        self.ctx = ctx
        self.decoupe = bornes(ctx.c)
        self.scenes = {}

    def scene(self, n: int) -> Scene:
        if n not in self.scenes:
            a, b, plan = self.decoupe[n]
            self.scenes[n] = CLASSES[plan["scene"]](self.ctx, plan, a, b)
        return self.scenes[n]

    def numero(self, i: int) -> int:
        n = 0
        for k, (a, b, _) in enumerate(self.decoupe):
            if i >= a:
                n = k
        return n

    def avancer(self, i: int) -> None:
        """Image non dessinée (aperçu à 15 i/s) : les ressorts et les particules avancent quand même."""
        n = self.numero(i)
        a, b, plan = self.decoupe[n]
        self.scene(n).avancer(i)
        tr = plan["transition"] if n > 0 else "cut"
        if n > 0 and tr != "cut" and i - a < DUREE_TRANSITION.get(tr, 0):
            self.scene(n - 1).avancer(i)

    def image(self, i: int, k: int) -> np.ndarray:
        n = self.numero(i)
        a, b, plan = self.decoupe[n]
        sc = self.scene(n)
        for m in list(self.scenes):               # on libère les scènes passées (mémoire)
            if m < n - 1:
                del self.scenes[m]
        tr = plan["transition"] if n > 0 else "cut"
        duree = DUREE_TRANSITION.get(tr, 0)
        j = i - a
        if n == 0 or tr == "cut" or j >= duree:
            return sc.image(i, k)
        prec = self.scene(n - 1)
        w = (j + 1) / (duree + 1)
        if tr == "glisse" and prec.trois_d and sc.trois_d:
            ca, cb = prec.camera(i), sc.camera(i)
            cam = Camera3D.melanger(ca, cb, w)
            strates = sc if isinstance(sc, Strates) else prec if isinstance(prec, Strates) else None
            sep = None
            if strates is not None:
                sep = strates.k * (w if strates is sc else 1 - w)
            return (strates or sc).rendu(cam, i, k, separation=sep if sep and sep > 0.02 else None)
        if tr == "flash":
            v = sc.image(i, k).astype(np.float32)
            a_ = math.exp(-j / 3.0)
            v = v * (1 - 0.15 * a_) + (BRAISE * 0.8 + 50) * a_ * 0.5
            return np.clip(v, 0, 255).astype(np.uint8)
        # fondu (et glissé impossible : fondu)
        va = prec.image(i, k); vb = sc.image(i, k)
        w = w * w * (3 - 2 * w)
        return cv2.addWeighted(va, 1 - w, vb, w, 0)


def image_a(pid: str, p: dict, c: dict, an: dict, t: float) -> tuple[np.ndarray, int, int]:
    """Image de la vidéo finale à l'instant t (aperçu) : l'état des scènes est réchauffé juste avant."""
    ctx = Contexte(pid, p, c, an)
    m = Montage(ctx)
    i = int(round(max(c["debut"], min(c["fin"] - 0.05, t)) * FPS))
    n = m.numero(i)
    a = m.decoupe[n][0]
    sc = m.scene(n)
    for j in range(max(a, i - 45), i):            # ressorts, particules : on fait tourner l'état un instant
        sc.avancer(j)
    return sc.image(i, i - int(c["debut"] * FPS)), ctx.W, ctx.H


def scenes_utilisees(c: dict) -> set:
    return {pl["scene"] for pl in plans_du_clip(c)}


# ---------------------------------------------------------------- montage automatique (réfléchi)
RYTHMES = {"calme": 7.0, "equilibre": 5.0, "nerveux": 3.4}      # durée visée d'un plan (s)
ROLES = {"calme": "passage calme", "montee": "montée", "tutti": "tutti", "sommet": "sommet", "retombee": "retombée",
         "solo": "solo", "developpement": "développement"}


def _horloge(s: float) -> str:
    m = int(s // 60)
    return f"{m}:{s - 60 * m:04.1f}"


def montage_auto(pid: str, p: dict, an: dict, c: dict, rythme: str = "equilibre") -> tuple[list[dict], dict]:
    """Découpe l'extrait en plans à partir d'une vraie lecture de la musique.

    1. Mesures : lues sur la partition (passages de la tête sur les barres), sinon premiers temps détectés dans le son.
       Toutes les coupes tombent sur un début de mesure.
    2. Phrases : nouvelle phrase quand une famille entre ou sort, quand le niveau saute, au changement de page, ou à une
       frontière de section du son ; puis à la longueur visée (rythme) en mesures entières.
    3. Rôle de chaque plan : calme, montée, tutti, sommet, retombée, solo, développement.
    4. Grammaire : la scène sert le rôle (nuit et lanterne pour le calme, la caméra avance sur une montée, impact à
       l'épaule sur l'arrivée d'un tutti, familles isolées en strates sur un solo...), sans répétition ; transitions
       motivées (flash ou cut sur un impact, glissé entre deux caméras, fondu vers le calme).
    Renvoie (plans avec leur raison, résumé de l'analyse)."""
    import musique
    reg = c["ecran"]
    ec = musique.Ecran(pid, p, an, reg)
    mes, source, m = musique.mesures(pid, p, an, reg, ec)
    d0, d1 = c["debut"], c["fin"]
    bars = [float(x) for x in mes if d0 + 0.3 < x < d1 - 0.3]
    duree_mesure = float(np.median(np.diff(mes))) if len(mes) > 2 else 2.0
    bornes_ = [d0] + bars + [d1]
    nb = len(bornes_) - 1
    # --- caractéristiques par mesure
    coupes = sorted(reg.get("familles") or [])
    if not coupes:                                   # sans familles tracées : trois bandes égales
        coupes = [1 / 3, 2 / 3]
    noms = musique.noms_familles(len(coupes) + 1, reg.get("vue", "pianoroll"))
    taux = float(m["taux"])
    niveau = np.asarray(m["niveau"], np.float32)
    def niv(a, b):
        i0, i1 = int(a * taux), max(int(a * taux) + 1, int(b * taux))
        return float(niveau[i0:i1].mean()) if i1 <= len(niveau) else float(niveau[-50:].mean())
    E = np.array([niv(a, b) for a, b in zip(bornes_[:-1], bornes_[1:])])
    lo, hi = np.percentile(E, 10), np.percentile(E, 95)
    E = np.clip((E - lo) / max(1e-6, hi - lo), 0, 1)
    A = np.zeros((nb, len(noms)), np.float32)
    for k, (a, b) in enumerate(zip(bornes_[:-1], bornes_[1:])):
        t = np.linspace(a + 0.05, b - 0.05, max(2, int((b - a) * 4)))
        A[k] = musique.activite_familles(ec, coupes, t).mean(0)
    ref = np.maximum(np.percentile(A, 85, axis=0), 1e-4)
    actif = (A / ref) > 0.35                           # famille qui joue vraiment sur cette mesure
    pages = [float(x) / 30 for x in an["pages"]]
    sections = [float(x) for x in m["sections"]]
    # --- frontières de phrase (indices de mesure)
    force = np.zeros(nb + 1)
    for k in range(1, nb):
        t = bornes_[k]
        if any(abs(t - x) < 0.45 * duree_mesure for x in pages):
            force[k] += 2.0
        if any(abs(t - x) < 0.6 * duree_mesure for x in sections):
            force[k] += 1.6
        if k >= 1 and abs(E[k] - E[k - 1]) > 0.22:
            force[k] += 1.4 + 2 * abs(E[k] - E[k - 1])
        entrees = actif[k] & ~actif[k - 1]
        if k + 1 < nb:                                 # entrée tenue au moins deux mesures
            entrees &= actif[k + 1]
        sorties = ~actif[k] & actif[k - 1]
        force[k] += 1.2 * entrees.sum() + 0.6 * sorties.sum()
    cible = max(1, int(round(RYTHMES.get(rythme, 5.0) / duree_mesure)))
    mini = min(cible, max(1, int(np.ceil(2.5 / duree_mesure))))        # 2,5 s au moins par plan
    # 1. phrases : frontières fortes, espacées d'au moins `mini` mesures
    frontieres = []
    for k in sorted(range(1, nb), key=lambda j: -force[j]):
        if force[k] < 1.8:
            break
        if k >= mini and nb - k >= mini and all(abs(k - j) >= mini for j in frontieres):
            frontieres.append(k)
    segs = list(zip([0] + sorted(frontieres), sorted(frontieres) + [nb]))
    total = len(noms)
    avec_familles = bool(reg.get("familles"))
    q_lo, q_hi = float(np.percentile(E, 25)), float(np.percentile(E, 70))

    def role_de(a, b, prec_e):
        e_moy = float(E[a:b].mean())
        pente = float(E[b - 1] - E[a]) if b - a > 1 else 0.0
        if prec_e is not None:
            pente = max(pente, e_moy - prec_e) if e_moy > prec_e else min(pente, e_moy - prec_e)
        n_act = int((actif[a:b].mean(0) > 0.5).sum())
        if e_moy <= max(q_lo, 0.3):
            return "calme"
        if e_moy >= max(q_hi, 0.6):
            return "tutti" if total >= 2 and n_act == total else "sommet"
        if pente > 0.15:
            return "montee"
        if pente < -0.15:
            return "retombee"
        if n_act == 1 and total > 1:
            return "solo"
        return "developpement"

    # 2. rôles, fusion des phrases voisines de même rôle, découpe des phrases trop longues
    roles, prec_e = [], None
    for a, b in segs:
        roles.append(role_de(a, b, prec_e)); prec_e = float(E[a:b].mean())
    fusion = []
    for (a, b), r in zip(segs, roles):
        lim = (3 if r == "calme" else 2) * cible
        if fusion and fusion[-1][2] == r and b - fusion[-1][0] <= lim:
            fusion[-1] = (fusion[-1][0], b, r)
        else:
            fusion.append((a, b, r))
    plans_m = []
    for a, b, r in fusion:
        lim = (3 if r == "calme" else 2) * cible
        pas = (2 if r == "calme" else 1) * cible
        if b - a <= lim:
            plans_m.append((a, b, r, 0)); continue
        n_morceaux = max(2, int(round((b - a) / pas)))
        cuts = [a]
        for q in range(1, n_morceaux):                 # coupe à la frontière la plus forte près de la position régulière
            ideal = a + round(q * (b - a) / n_morceaux)
            fen = [j for j in range(ideal - 1, ideal + 2) if cuts[-1] + mini <= j <= b - mini]
            if fen:
                cuts.append(max(fen, key=lambda j: force[j]))
        cuts.append(b)
        for q, (x, y) in enumerate(zip(cuts[:-1], cuts[1:])):
            plans_m.append((x, y, r, q))
    # 3. scène, transition et raison de chaque plan
    SUITES = {"calme": ["lanterne", "archive", "statique"], "tutti": ["epaule", "braises", "orbite", "survol"],
              "sommet": ["epaule", "survol", "orbite"], "montee": ["survol", "orbite"], "retombee": ["orbite", "lanterne"],
              "solo": ["strates" if avec_familles and total >= 3 else "orbite", "orbite"],
              "developpement": ["orbite", "survol", "braises"]}
    POURQUOI = {
        "lanterne": "on plonge dans la nuit, la lumière ne suit que ce qui joue",
        "archive": "le calme se prolonge : on feuillette la partition comme un document d'époque",
        "statique": "on laisse la page respirer, seules les notes jouées s'allument",
        "epaule": "impact : caméra à l'épaule, secousses sur les attaques",
        "braises": "l'intensité tient : l'image brûle, des escarbilles s'envolent des notes",
        "orbite": "la caméra tourne autour de ce qui joue",
        "survol": "la caméra avance avec la musique, au ras de la page",
        "strates": "on détache les familles sur leurs propres plans",
    }
    plans, prec_scene, prec_E, dernier_flash = [], None, None, -99.0
    for j, (a, b, role, rang) in enumerate(plans_m):
        e_moy = float(E[a:b].mean())
        suite = SUITES[role]
        scene = suite[rang % len(suite)]
        if role == "tutti" and rang == 0 and prec_scene in ("epaule",):
            scene = "braises"
        if scene == prec_scene:
            scene = suite[(rang + 1) % len(suite)] if len(suite) > 1 else ("survol" if scene != "survol" else "orbite")
        if scene == prec_scene:
            scene = {"orbite": "survol", "survol": "orbite", "lanterne": "statique", "archive": "lanterne",
                     "statique": "lanterne", "braises": "orbite", "epaule": "braises", "strates": "orbite"}[scene]
        act = actif[a:b].mean(0) > 0.5
        avant = actif[plans_m[j - 1][0]:plans_m[j - 1][1]].mean(0) > 0.5 if j else act
        entrees = [noms[f] for f in range(total) if act[f] and not avant[f]]
        sorties = [noms[f] for f in range(total) if avant[f] and not act[f]]
        saut = e_moy - (prec_E if prec_E is not None else e_moy)
        t0 = d0 if j == 0 else bornes_[a]
        if j == 0:
            transition = "cut"
        elif role in ("tutti", "sommet") and rang == 0 and saut > 0.2:
            transition = "flash" if e_moy > 0.8 and t0 - dernier_flash > 12 else "cut"
        elif prec_scene in CAMERAS_3D and scene in CAMERAS_3D:
            transition = "glisse"
        elif role in ("calme", "retombee"):
            transition = "fondu"
        elif any(abs(t0 - x) < 0.45 * duree_mesure for x in pages):
            transition = "cut"
        else:
            transition = "cut" if abs(saut) > 0.12 else "fondu"
        if transition == "flash":
            dernier_flash = t0
        detail = []
        if entrees:
            detail.append(f"{' et '.join(entrees)} entre{'nt' if len(entrees) > 1 or entrees[0].startswith('les') else ''}")
        if sorties and role in ("calme", "retombee", "solo"):
            detail.append(f"{' et '.join(sorties)} se taise{'nt' if len(sorties) > 1 or sorties[0].startswith('les') else ''}")
        if role == "solo":
            lead = noms[int(np.argmax(act * A[a:b].mean(0)))]
            detail.insert(0, f"{lead} seul{'s' if lead.startswith('les') else ''}")
        nb_mes = b - a
        tete = ROLES[role].capitalize() if rang == 0 else f"{ROLES[role].capitalize()}, suite"
        raison = f"{tete} ({nb_mes} mesure{'s' if nb_mes > 1 else ''}{', ' + ', '.join(detail) if detail else ''}) : {POURQUOI[scene]}."
        if transition == "flash":
            raison += " Entrée en flash sur l'arrivée du forte."
        elif transition == "glisse":
            raison += " La caméra glisse depuis le plan précédent, sans couper."
        plans.append({"t": None if j == 0 else round(t0, 2), "scene": scene,
                      "intensite": round(float(np.clip(0.65 + 0.7 * e_moy, 0.6, 1.4)), 2),
                      "transition": transition, "raison": raison})
        prec_scene, prec_E = scene, e_moy
    resume = {"source": source, "mesures": len(bars) + 1, "dureeMesure": round(duree_mesure, 2),
              "bpm": round(float(m["bpm"]), 1), "familles": noms, "plans": len(plans),
              "reperes": [round(x, 2) for x in bars]}
    return plans, resume
