"""Import d'un modèle Canva (ou PowerPoint) exporté en .pptx vers un document de l'éditeur de posts.

Ce qui est repris : la taille des slides, l'ordre des calques, les images (avec leur recadrage et leur
transparence), les textes (police, graisse, italique, taille, couleur, espacement des lettres, interligne,
alignement, majuscules, mots d'une autre couleur), les formes (rectangles, ellipses, lignes, formes libres),
les groupes et les rotations. Les slides sont posées côte à côte : un élément que Canva a recopié sur deux
slides pour faire un carrousel « sans coupure » redevient un seul élément qui traverse les slides.
"""
import io
import posixpath
import re
import zipfile
from collections import Counter
from xml.etree import ElementTree as ET

from fastapi import HTTPException
from PIL import ImageFont

import polices
import posts

NS = {"p": "http://schemas.openxmlformats.org/presentationml/2006/main",
      "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
R_ID = "{%s}id" % NS["r"]
R_EMBED = "{%s}embed" % NS["r"]
RELS = "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship"
MOTS_GRAISSE = {"thin": 100, "hairline": 100, "extralight": 200, "ultralight": 200, "light": 300, "regular": 400,
                "book": 400, "normal": 400, "medium": 500, "semibold": 600, "demibold": 600, "bold": 700,
                "extrabold": 800, "ultrabold": 800, "black": 900, "heavy": 900}
MOTS_ITALIQUE = ("italic", "italics", "oblique")


def _q(tag: str) -> str:
    pre, nom = tag.split(":")
    return "{%s}%s" % (NS[pre], nom)


def _f(e, attr, defaut=0.0):
    try:
        return float(e.get(attr)) if e is not None and e.get(attr) is not None else defaut
    except ValueError:
        return defaut


def _vrai(v) -> bool:
    return str(v).lower() in ("1", "true")


# ---------------------------------------------------------------- polices
def police_du_nom(nom: str, gras: bool, italique: bool) -> tuple[str, int, bool, bool]:
    """« EB Garamond Semi-Bold » → (ebgaramond, 600, droit, trouvée). Les polices absentes du catalogue deviennent Inter."""
    mots = re.findall(r"[A-Za-z0-9]+", nom or "")
    poids, ital, reste = None, italique, []
    i = 0
    while i < len(mots):
        m = mots[i].lower()
        if i + 1 < len(mots) and (m + mots[i + 1].lower()) in MOTS_GRAISSE:
            poids = MOTS_GRAISSE[m + mots[i + 1].lower()]
            i += 2
            continue
        if m in MOTS_GRAISSE and i > 0:
            poids = MOTS_GRAISSE[m]
        elif m in MOTS_ITALIQUE and i > 0:
            ital = True
        else:
            reste.append(m)
        i += 1
    if poids is None:
        poids = 700 if gras else 400
    base = "".join(reste)
    trouvee = polices.valide(base)
    pid = base if trouvee else "inter"
    if ital and polices.valide(pid + "italique"):
        pid += "italique"
    return pid, polices.poids_proche(pid, poids), ital, trouvee


# ---------------------------------------------------------------- géométrie
class Repere:
    """Passe des coordonnées d'un groupe (EMU) aux pixels de la page."""

    def __init__(self, ox=0.0, oy=0.0, sx=1.0, sy=1.0):
        self.ox, self.oy, self.sx, self.sy = ox, oy, sx, sy

    def point(self, x, y):
        return self.ox + x * self.sx, self.oy + y * self.sy

    def enfant(self, xfrm):
        off, ext = xfrm.find("a:off", NS), xfrm.find("a:ext", NS)
        choff, chext = xfrm.find("a:chOff", NS), xfrm.find("a:chExt", NS)
        x, y = self.point(_f(off, "x"), _f(off, "y"))
        w, h = _f(ext, "cx") * self.sx, _f(ext, "cy") * self.sy
        cw, ch = _f(chext, "cx", 0) or _f(ext, "cx", 1) or 1, _f(chext, "cy", 0) or _f(ext, "cy", 1) or 1
        sx, sy = (w / cw if cw else self.sx), (h / ch if ch else self.sy)
        return Repere(x - _f(choff, "x") * sx, y - _f(choff, "y") * sy, sx, sy)


def _boite(xfrm, rep: Repere):
    if xfrm is None:
        return None
    off, ext = xfrm.find("a:off", NS), xfrm.find("a:ext", NS)
    x, y = rep.point(_f(off, "x"), _f(off, "y"))
    return {"x": x, "y": y, "l": max(1.0, _f(ext, "cx") * rep.sx), "h": max(1.0, _f(ext, "cy") * rep.sy),
            "rotation": _f(xfrm, "rot") / 60000, "miroirH": _vrai(xfrm.get("flipH")), "miroirV": _vrai(xfrm.get("flipV"))}


def _chemin(geom) -> tuple[str, bool]:
    """Forme libre → chemin SVG en coordonnées 0..1 de la boîte. Le booléen dit si c'est un simple rectangle plein."""
    morceaux, points = [], []
    for path in geom.findall("a:pathLst/a:path", NS):
        w, h = _f(path, "w", 0), _f(path, "h", 0)
        if not w or not h:
            continue
        for cmd in path:
            nom = cmd.tag.split("}")[1]
            pts = [(_f(pt, "x") / w, _f(pt, "y") / h) for pt in cmd.findall("a:pt", NS)]
            points += pts
            lettre = {"moveTo": "M", "lnTo": "L", "cubicBezTo": "C", "quadBezTo": "Q", "close": "Z"}.get(nom)
            if lettre is None:  # arcTo : rare chez Canva, on le remplace par une ligne
                continue
            morceaux.append(lettre + " ".join(f"{x:.4f} {y:.4f}" for x, y in pts))
    d = " ".join(morceaux)
    coins = {(round(x, 3), round(y, 3)) for x, y in points}
    rect = bool(points) and coins <= {(0, 0), (1, 0), (1, 1), (0, 1)} and len(coins) == 4 and "C" not in d and "Q" not in d
    return d, rect


def _couleur(e, theme: dict) -> tuple[str | None, float]:
    """Couleur et opacité d'un élément contenant solidFill / srgbClr / schemeClr."""
    if e is None:
        return None, 1.0
    c = e.find("a:srgbClr", NS)
    hexa = None
    if c is not None:
        hexa = "#" + c.get("val", "000000").lower()
    else:
        c = e.find("a:schemeClr", NS)
        if c is not None:
            hexa = theme.get(c.get("val"), "#000000")
        else:
            c = e.find("a:prstClr", NS)
            if c is not None:
                hexa = {"black": "#000000", "white": "#ffffff", "red": "#ff0000"}.get(c.get("val"), "#000000")
    if c is None:
        return None, 1.0
    alpha = c.find("a:alpha", NS)
    return hexa, (_f(alpha, "val", 100000) / 100000 if alpha is not None else 1.0)


def _remplissage(sppr, theme):
    if sppr is None:
        return None, 1.0
    if sppr.find("a:noFill", NS) is not None:
        return None, 1.0
    sf = sppr.find("a:solidFill", NS)
    if sf is not None:
        return _couleur(sf, theme)
    gf = sppr.find("a:gradFill", NS)
    if gf is not None:
        gs = gf.find("a:gsLst/a:gs", NS)
        return _couleur(gs, theme)
    return None, 1.0


def _trait(sppr, theme, px_emu):
    ln = sppr.find("a:ln", NS) if sppr is not None else None
    if ln is None or ln.find("a:noFill", NS) is not None:
        return None
    coul, _ = _couleur(ln.find("a:solidFill", NS), theme)
    if not coul:
        return None
    return {"couleur": coul, "epaisseur": round(max(0.5, _f(ln, "w", 12700) * px_emu), 2)}


# ---------------------------------------------------------------- texte
def _proprietes(rpr, defaut: dict, theme, pt_px) -> dict:
    p = dict(defaut)
    if rpr is None:
        return p
    if rpr.get("sz"):
        p["taille"] = _f(rpr, "sz") / 100 * pt_px
    if rpr.get("b") is not None:
        p["gras"] = _vrai(rpr.get("b"))
    if rpr.get("i") is not None:
        p["italique"] = _vrai(rpr.get("i"))
    if rpr.get("spc") is not None:
        p["espacement"] = _f(rpr, "spc") / 100 * pt_px
    if rpr.get("cap") is not None:
        p["majuscules"] = rpr.get("cap") == "all"
    lat = rpr.find("a:latin", NS)
    if lat is not None and lat.get("typeface") and not lat.get("typeface").startswith("+"):
        p["fonte"] = lat.get("typeface")
    sf = rpr.find("a:solidFill", NS)
    if sf is not None:
        p["couleur"], p["alpha"] = _couleur(sf, theme)
    return p


def _hauteur_bloc(texte: str, st: dict, largeur: float) -> float:
    """Hauteur approximative d'un bloc de texte (lignes coupées comme dans l'éditeur), mesurée avec la vraie police."""
    try:
        f = ImageFont.truetype(str(polices.fichier(st["police"], st["poids"])), max(1, int(round(st["taille"]))))
        mesure = lambda t: f.getlength(t) + st["espacement"] * len(t)
    except Exception:
        mesure = lambda t: len(t) * st["taille"] * 0.5
    lignes = 0
    for para in texte.replace("*", "").split("\n"):
        mots, courant = para.split(" "), ""
        n = 1
        for m in mots:
            essai = (courant + " " + m) if courant else m
            if courant and mesure(essai) > largeur:
                n += 1
                courant = m
            else:
                courant = essai
        lignes += n
    return lignes * st["taille"] * st["interligne"]


def _textes(sp, boite, theme, pt_px, px_emu, rapport) -> list[dict]:
    corps = sp.find("p:txBody", NS)
    if corps is None:
        return []
    bpr = corps.find("a:bodyPr", NS)
    l_ins = _f(bpr, "lIns", 91440) * px_emu
    r_ins = _f(bpr, "rIns", 91440) * px_emu
    t_ins = _f(bpr, "tIns", 45720) * px_emu
    b_ins = _f(bpr, "bIns", 45720) * px_emu
    echelle = 1.0
    na = bpr.find("a:normAutofit", NS) if bpr is not None else None
    if na is not None and na.get("fontScale"):
        echelle = _f(na, "fontScale") / 100000
    ancre = (bpr.get("anchor") if bpr is not None else None) or "t"
    sans_retour = bpr is not None and bpr.get("wrap") == "none"
    largeur = max(4.0, boite["l"] - l_ins - r_ins)
    lst = corps.find("a:lstStyle", NS)
    defaut = {"taille": 18 * pt_px, "gras": False, "italique": False, "espacement": 0.0, "majuscules": False,
              "fonte": "Inter", "couleur": "#000000", "alpha": 1.0}
    if lst is not None:
        defaut = _proprietes(lst.find("a:lvl1pPr/a:defRPr", NS), defaut, theme, pt_px)
    blocs = []
    for para in corps.findall("a:p", NS):
        ppr = para.find("a:pPr", NS)
        algn = (ppr.get("algn") if ppr is not None else None) or "l"
        base_para = _proprietes(ppr.find("a:defRPr", NS) if ppr is not None else None, defaut, theme, pt_px)
        runs = []
        for e in para:
            nom = e.tag.split("}")[1]
            if nom in ("r", "fld"):
                t = e.find("a:t", NS)
                runs.append((t.text or "" if t is not None else "", _proprietes(e.find("a:rPr", NS), base_para, theme, pt_px)))
            elif nom == "br":
                runs.append(("\n", _proprietes(e.find("a:rPr", NS), base_para, theme, pt_px)))
        fin = _proprietes(para.find("a:endParaRPr", NS), base_para, theme, pt_px)
        lns = ppr.find("a:lnSpc", NS) if ppr is not None else None
        blocs.append({"algn": algn, "runs": runs, "fin": fin, "lns": lns,
                      "avant": _f(ppr.find("a:spcBef/a:spcPts", NS), "val", 0) / 100 * pt_px if ppr is not None else 0,
                      "apres": _f(ppr.find("a:spcAft/a:spcPts", NS), "val", 0) / 100 * pt_px if ppr is not None else 0})

    def style(props):
        pid, poids, ital, trouvee = police_du_nom(props["fonte"], props["gras"], props["italique"])
        if not trouvee:
            rapport["polices"].add(props["fonte"])
        return {"police": pid, "poids": poids, "taille": props["taille"] * echelle, "espacement": props["espacement"] * echelle,
                "majuscules": props["majuscules"], "couleur": props["couleur"] or "#000000"}

    # chaque paragraphe : style dominant (le plus de lettres) + style « mis en avant » (une autre couleur ou police)
    paras = []
    for b in blocs:
        runs = [(t, style(p)) for t, p in b["runs"] if t]
        if not "".join(t for t, _ in runs).strip():
            st = style(b["fin"])
            paras.append({"texte": "", "style": st, "accent": None, "b": b})
            continue
        compte = Counter()
        for t, st in runs:
            compte[tuple(sorted(st.items()))] += len(t.strip()) or 0.1
        dominant = dict(compte.most_common(1)[0][0])
        autres = Counter()
        for t, st in runs:
            if st != dominant:
                autres[(st["couleur"], st["police"], st["poids"])] += len(t)
        accent = autres.most_common(1)[0][0] if autres else None
        morceaux = []
        for t, st in runs:
            t = t.replace("*", "\u2217")
            if accent and (st["couleur"], st["police"], st["poids"]) == accent and st != dominant and t.strip():
                lead, core, trail = re.match(r"(\s*)(.*?)(\s*)$", t, re.S).groups()
                morceaux.append(f"{lead}*{core}*{trail}")
            else:
                morceaux.append(t)
        texte = re.sub(r"\*(\s*)\*", r"\1", "".join(morceaux))  # deux passages en avant côte à côte : un seul
        paras.append({"texte": texte, "style": dominant, "accent": accent, "b": b})

    # paragraphes consécutifs de même style → un seul calque de texte
    calques, courant = [], None
    for pa in paras:
        b = pa["b"]
        st = pa["style"]
        lns = b["lns"]
        if lns is not None and lns.find("a:spcPts", NS) is not None:
            interligne = (_f(lns.find("a:spcPts", NS), "val") / 100 * pt_px) / max(1, st["taille"])
        elif lns is not None and lns.find("a:spcPct", NS) is not None:
            interligne = _f(lns.find("a:spcPct", NS), "val") / 100000 * 1.2
        else:
            interligne = 1.2
        cle = (st["police"], st["poids"], round(st["taille"], 1), round(st["espacement"], 1), st["majuscules"],
               st["couleur"], b["algn"], round(interligne, 2), pa["accent"])
        vide = not pa["texte"].strip()
        if courant and (courant["cle"] == cle or vide):
            courant["textes"].append(pa["texte"])
            continue
        courant = {"cle": cle, "style": st, "accent": pa["accent"], "algn": b["algn"], "interligne": interligne,
                   "textes": [pa["texte"]], "avant": b["avant"]}
        calques.append(courant)

    res = []
    y = boite["y"] + t_ins
    for bl in calques:
        while bl["textes"] and not bl["textes"][-1].strip():
            bl["textes"].pop()
        if not bl["textes"]:
            continue
        st = bl["style"]
        texte = "\n".join(bl["textes"])
        c = {"type": "texte", "nom": texte.replace("*", "").strip()[:40], "texte": texte,
             "police": st["police"], "poids": st["poids"], "taille": round(st["taille"], 2),
             "interligne": round(bl["interligne"], 3), "espacement": round(st["espacement"], 2),
             "couleur": st["couleur"], "majuscules": st["majuscules"],
             "align": {"ctr": "centre", "r": "droite", "just": "justifie", "dist": "justifie"}.get(bl["algn"], "gauche"),
             "accent": {"couleur": bl["accent"][0], "police": bl["accent"][1] if bl["accent"][1] != st["police"] else None,
                        "poids": bl["accent"][2] if bl["accent"][1] != st["police"] or bl["accent"][2] != st["poids"] else None}
             if bl["accent"] else {"couleur": "#e0702f", "police": None, "poids": None},
             "x": boite["x"] + l_ins, "l": largeur if not sans_retour else max(largeur, boite["l"] * 3),
             "rotation": boite["rotation"], "opacite": 1}
        y += bl["avant"]
        c["y"] = y
        h = _hauteur_bloc(texte, {**st, "interligne": c["interligne"]}, c["l"])
        c["h"] = max(1.0, h)
        y += h
        res.append(c)
    # ancrage vertical de la zone de texte (milieu / bas)
    if res and ancre in ("ctr", "b"):
        total = y - (boite["y"] + t_ins)
        libre = boite["h"] - t_ins - b_ins - total
        decal = libre / 2 if ancre == "ctr" else libre
        for c in res:
            c["y"] += decal
    # rotation : chaque bloc tourne autour du centre de la zone de texte
    if res and boite["rotation"]:
        import math
        a = math.radians(boite["rotation"])
        cx0, cy0 = boite["x"] + boite["l"] / 2, boite["y"] + boite["h"] / 2
        for c in res:
            cx, cy = c["x"] + c["l"] / 2, c["y"] + c["h"] / 2
            dx, dy = cx - cx0, cy - cy0
            nx, ny = cx0 + dx * math.cos(a) - dy * math.sin(a), cy0 + dx * math.sin(a) + dy * math.cos(a)
            c["x"], c["y"] = nx - c["l"] / 2, ny - c["h"] / 2
    return res


# ---------------------------------------------------------------- lecture du fichier
class Lecteur:
    def __init__(self, octets: bytes):
        try:
            self.z = zipfile.ZipFile(io.BytesIO(octets))
            self.pres = ET.fromstring(self.z.read("ppt/presentation.xml"))
        except Exception:
            raise HTTPException(422, "Ce fichier n'est pas un .pptx lisible. Dans Canva : Partager → Télécharger → PowerPoint (PPTX).")
        self.medias: dict[str, str] = {}
        self.theme = {"tx1": "#000000", "bg1": "#ffffff", "tx2": "#1f1f1f", "bg2": "#eeeeee"}
        try:
            th = ET.fromstring(self.z.read("ppt/theme/theme1.xml"))
            for nom in ("dk1", "lt1", "dk2", "lt2", "accent1", "accent2", "accent3", "accent4", "accent5", "accent6"):
                e = th.find(f".//a:clrScheme/a:{nom}", NS)
                if e is not None:
                    c = e.find("a:srgbClr", NS)
                    s = e.find("a:sysClr", NS)
                    v = c.get("val") if c is not None else (s.get("lastClr") if s is not None else None)
                    if v:
                        self.theme[nom] = "#" + v.lower()
            self.theme.update(tx1=self.theme.get("dk1", "#000000"), bg1=self.theme.get("lt1", "#ffffff"),
                              tx2=self.theme.get("dk2", "#1f1f1f"), bg2=self.theme.get("lt2", "#eeeeee"))
        except Exception:
            pass

    def rels(self, chemin: str) -> dict[str, str]:
        dossier, nom = posixpath.split(chemin)
        f = f"{dossier}/_rels/{nom}.rels"
        try:
            racine = ET.fromstring(self.z.read(f))
        except KeyError:
            return {}
        return {r.get("Id"): posixpath.normpath(posixpath.join(dossier, r.get("Target"))) for r in racine.iter(RELS)
                if r.get("TargetMode") != "External"}

    def slides(self) -> list[str]:
        rels = self.rels("ppt/presentation.xml")
        return [rels[s.get(R_ID)] for s in self.pres.findall("p:sldIdLst/p:sldId", NS) if s.get(R_ID) in rels]

    def media(self, chemin: str, rapport) -> str | None:
        if chemin in self.medias:
            return self.medias[chemin]
        try:
            octets = self.z.read(chemin)
            m = posts.ajouter_media(octets, posixpath.basename(chemin), "pptx")
            self.medias[chemin] = m["url"]
        except Exception:
            rapport["ignores"].append(f"image {posixpath.basename(chemin)} (format non pris en charge)")
            self.medias[chemin] = None
        return self.medias[chemin]


def importer(octets: bytes, nom: str) -> tuple[dict, dict]:
    lec = Lecteur(octets)
    sz = lec.pres.find("p:sldSz", NS)
    cx, cy = _f(sz, "cx", 9144000), _f(sz, "cy", 6858000)
    W = 1080 if cx <= cy * 1.2 else 1920
    H = round(W * cy / cx)
    for l_std, h_std in posts.FORMATS.values():  # 1349 px → 1350 : on retombe sur les formats d'Instagram
        if l_std == W and abs(h_std - H) <= 3:
            H = h_std
    px_emu = W / cx
    pt_px = 12700 * px_emu
    rapport = {"polices": set(), "ignores": [], "slides": 0}
    calques: list[dict] = []
    fond = None
    chemins = lec.slides()[: posts.PAGES_MAXI]
    if not chemins:
        raise HTTPException(422, "Aucune slide dans ce fichier")
    rapport["slides"] = len(chemins)

    for p, chemin in enumerate(chemins):
        racine = ET.fromstring(lec.z.read(chemin))
        rels = lec.rels(chemin)
        ox = p * W
        page = []
        bg = racine.find("p:cSld/p:bg/p:bgPr", NS)
        if bg is not None:
            coul, _ = _remplissage(bg, lec.theme)
            bf = bg.find("a:blipFill", NS)
            if bf is not None:
                url = lec.media(rels.get(bf.find("a:blip", NS).get(R_EMBED)), rapport) if bf.find("a:blip", NS) is not None else None
                if url:
                    page.append({"type": "image", "nom": "Fond", "media": url, "x": ox, "y": 0, "l": W, "h": H})
            elif coul:
                if fond is None:
                    fond = coul
                if coul != fond:
                    page.append({"type": "forme", "forme": "rect", "nom": "Fond", "remplissage": coul, "x": ox, "y": 0, "l": W, "h": H})
        arbre = racine.find("p:cSld/p:spTree", NS)
        rep = Repere(ox, 0, px_emu, px_emu)

        def parcourir(noeud, rep: Repere, groupe):
            for e in noeud:
                nom_tag = e.tag.split("}")[1]
                if nom_tag == "grpSp":
                    xfrm = e.find("p:grpSpPr/a:xfrm", NS)
                    sous = rep.enfant(xfrm) if xfrm is not None else rep
                    avant = len(page)
                    parcourir(e, sous, groupe)
                    if groupe is None and len(page) - avant >= 2:
                        gid = posts.nouvel_id()
                        for c in page[avant:]:
                            c.setdefault("groupe", gid)
                elif nom_tag in ("sp", "pic", "cxnSp"):
                    element(e, nom_tag, rep)
                elif nom_tag == "graphicFrame":
                    rapport["ignores"].append("tableau ou graphique")

        def element(e, tag, rep):
            sppr = e.find("p:spPr", NS)
            nv = e.find(".//p:cNvPr", NS)
            nom_el = (nv.get("descr") or nv.get("name") or "") if nv is not None else ""
            if nv is not None and _vrai(nv.get("hidden")):
                return
            boite = _boite(sppr.find("a:xfrm", NS) if sppr is not None else None, rep)
            if boite is None:
                return
            geom_p = sppr.find("a:prstGeom", NS)
            geom_c = sppr.find("a:custGeom", NS)
            prst = geom_p.get("prst") if geom_p is not None else None
            d, rect = (_chemin(geom_c) if geom_c is not None else ("", True))
            bf = e.find("p:blipFill", NS) if tag == "pic" else sppr.find("a:blipFill", NS)
            if bf is not None and bf.find("a:blip", NS) is not None:
                blip = bf.find("a:blip", NS)
                url = lec.media(rels.get(blip.get(R_EMBED)), rapport) if rels.get(blip.get(R_EMBED)) else None
                if not url:
                    return
                src = bf.find("a:srcRect", NS)
                r = {"x0": _f(src, "l") / 100000, "y0": _f(src, "t") / 100000,
                     "x1": 1 - _f(src, "r") / 100000, "y1": 1 - _f(src, "b") / 100000} if src is not None else \
                    {"x0": 0, "y0": 0, "x1": 1, "y1": 1}
                amf = blip.find("a:alphaModFix", NS)
                c = {"type": "image", "nom": re.sub(r"\.\w+$", "", nom_el)[:60] or "Image", "media": url, "recadrage": r,
                     "opacite": _f(amf, "amt", 100000) / 100000 if amf is not None else 1, **boite}
                if prst == "ellipse":
                    c["masque"] = {"type": "ellipse"}
                elif prst == "roundRect":
                    c["masque"] = {"type": "rect", "rayon": min(boite["l"], boite["h"]) * 0.1}
                elif geom_c is not None and not rect and d:
                    c["masque"] = {"type": "chemin", "d": d}
                t = _trait(sppr, lec.theme, px_emu)
                if t:
                    c["contour"] = t
                page.append(c)
            else:
                coul, alpha = _remplissage(sppr, lec.theme)
                trait = _trait(sppr, lec.theme, px_emu)
                if tag == "cxnSp" or prst in ("line", "straightConnector1"):
                    if trait:
                        page.append({"type": "forme", "forme": "ligne", "nom": "Ligne", "contour": trait, **boite,
                                     "h": max(boite["h"], 1)})
                elif coul or trait:
                    forme = {"type": "forme", "nom": nom_el[:60] or "Forme", "remplissage": coul, "contour": trait,
                             "opacite": alpha, **boite}
                    if prst == "ellipse":
                        forme["forme"] = "ellipse"
                    elif geom_c is not None and not rect and d:
                        forme.update(forme="chemin", d=d)
                    else:
                        forme["forme"] = "rect"
                        if prst == "roundRect":
                            forme["rayon"] = min(boite["l"], boite["h"]) * 0.1
                    page.append(forme)
            for t in _textes(e, boite, lec.theme, pt_px, px_emu, rapport):
                page.append(t)

        parcourir(arbre, rep, None)
        # un élément qui dépasse de sa slide sans y avoir été recopié reste coupé au bord de sa slide (comme dans Canva)
        for c in page:
            c["_page"] = p
        calques += page

    # carrousel sans coupure : les copies d'un même élément sur deux slides n'en font qu'une
    def signature(c):
        quoi = c.get("media") or c.get("texte") or (c.get("forme"), c.get("remplissage"), c.get("d", "")[:60])
        return (c["type"], str(quoi), round(c["x"] / 3), round(c["y"] / 3), round(c["l"] / 3), round(c["h"] / 3))

    vus: dict = {}
    for i, c in enumerate(calques):
        vus.setdefault(signature(c), []).append(i)
    garder = []
    for i, c in enumerate(calques):
        idx = vus[signature(c)]
        if i != idx[-1]:
            continue  # on garde la dernière copie (la plus haute dans l'ordre des calques)
        partage = len({calques[j]["_page"] for j in idx}) > 1
        p = c["_page"]
        depasse = c["x"] < p * W - 0.5 or c["x"] + c["l"] > (p + 1) * W + 0.5
        c["page"] = None if partage or not depasse else p
        garder.append(c)
    for c in garder:
        c.pop("_page", None)
        for k in ("x", "y", "l", "h"):
            c[k] = round(c[k], 2)

    doc = posts.nettoyer({"nom": re.sub(r"\.pptx?$", "", nom or "", flags=re.I)[:100] or "Modèle importé", "type": "modele",
                          "largeur": W, "hauteur": H, "pages": len(chemins), "fond": fond or "#000000", "calques": garder})
    doc["id"] = posts.nouvel_id()
    doc["revision"] = 1
    couleurs = Counter()
    for c in doc["calques"]:
        if c["type"] == "texte":
            couleurs[c["couleur"]] += len(c["texte"])
            couleurs[c["accent"]["couleur"]] += c["texte"].count("*") * 10
        elif c["type"] == "forme" and c.get("remplissage"):
            couleurs[c["remplissage"]] += 1
    doc["palette"] = [c for c, _ in couleurs.most_common(8)]
    posts.ecrire(doc)
    return doc, {"polices": sorted(rapport["polices"]), "ignores": rapport["ignores"][:20], "slides": rapport["slides"],
                 "calques": len(doc["calques"])}
