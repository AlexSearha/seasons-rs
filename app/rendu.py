"""Sous-titres (SRT, ASS stylé) et création des vidéos des extraits, en 9:16 (vertical) ou 16:9 (paysage)."""
import json
import math
import re
import subprocess
from pathlib import Path

import cv2
import numpy as np
from fastapi import HTTPException

import passages
import polices
from stockage import PROJETS, chemin_source, dimensions, lire, modifier_clip, trouver_clip

CARACTERES_PAR_LIGNE = 26  # pour les fichiers .srt et le découpage des phrases longues
MARGE_REGLAGE = 15.0       # secondes de transcription gardées de part et d'autre d'un extrait
MARGE_COTES = 70           # marge gauche et droite des sous-titres incrustés (px sur 1080)


# ---------------------------------------------------------------- découpage du texte
def couper_texte(texte: str, maxi: int) -> list[str]:
    """Coupe un texte trop long pour un seul sous-titre en morceaux de longueur proche,
    de préférence après une ponctuation, sans laisser de petit bout isolé à la fin."""
    if len(texte) <= maxi * 1.1:
        return [texte]
    mots = texte.split()
    k = math.ceil(len(texte) / maxi)
    cible = len(texte) / k
    res, cour = [], ""
    for i, mot in enumerate(mots):
        essai = f"{cour} {mot}".strip()
        reste = len(" ".join(mots[i:]))
        if cour and len(res) < k - 1 and (len(essai) > maxi or (len(essai) > cible * 1.15) or
                                         (re.search(r"[.!?;:,]$", cour) and len(cour) > cible * 0.7)) and reste > maxi * 0.25:
            res.append(cour)
            cour = mot
        else:
            cour = essai
    if cour:
        res.append(cour)
    return res


def deux_lignes(texte: str, cpl: int) -> list[str]:
    if len(texte) <= cpl:
        return [texte]
    mots = texte.split(" ")
    meilleur, ecart = [texte], math.inf
    for k in range(1, len(mots)):
        a, b = " ".join(mots[:k]), " ".join(mots[k:])
        e = max(len(a), len(b))
        if e < ecart:
            ecart, meilleur = e, [a, b]
    return meilleur


def lignes_depuis_segments(segments: list[dict], debut: float, fin: float, langue: str) -> list[dict]:
    lignes = []
    for s in segments:
        if s["fin"] <= debut - MARGE_REGLAGE or s["debut"] >= fin + MARGE_REGLAGE:
            continue
        texte = re.sub(r"\s+", " ", str(s.get(langue) or "")).strip()
        if not texte:
            continue
        parts = couper_texte(texte, CARACTERES_PAR_LIGNE * 2)
        total = sum(len(x) for x in parts)
        t = s["debut"]
        for x in parts:
            f = t + (s["fin"] - s["debut"]) * len(x) / total
            lignes.append({"debut": round(t, 3), "fin": round(f, 3), "texte": x})
            t = f
    lignes.sort(key=lambda l: l["debut"])
    for a, b in zip(lignes, lignes[1:]):
        a["fin"] = min(a["fin"], b["debut"])
    return lignes


def lignes_visibles(c: dict, langue: str) -> list[dict]:
    """Lignes de l'extrait, horaires de la vidéo finale (passages mis bout à bout)."""
    res = []
    for l in c["lignes"].get(langue, []):
        if not l["texte"].strip():
            continue
        for d, f in passages.morceaux_sortie(c, l["debut"], l["fin"]):
            if f - d >= 0.2:
                res.append({"debut": round(d, 3), "fin": round(f, 3), "texte": l["texte"].strip()})
    res.sort(key=lambda l: l["debut"])
    return res


def _temps_srt(s: float) -> str:
    ms = max(0, round(s * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def _temps_ass(s: float) -> str:
    cs = max(0, round(s * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def fichier_srt(c: dict, langue: str) -> str:
    blocs = [f"{i}\n{_temps_srt(l['debut'])} --> {_temps_srt(l['fin'])}\n" + "\n".join(deux_lignes(l["texte"], CARACTERES_PAR_LIGNE)) + "\n"
             for i, l in enumerate(lignes_visibles(c, langue), 1)]
    return "\n".join(blocs)


def couleur_ass(hexa: str, opacite: float = 1.0) -> str:
    r, g, b = (int(hexa[i:i + 2], 16) for i in (1, 3, 5))
    a = round((1 - opacite) * 255)
    return f"&H{a:02X}{b:02X}{g:02X}{r:02X}"


def fichier_ass(c: dict, langue: str, st: dict) -> str:
    fam = polices.famille(st["police"], st["poids"])
    if st["fond"]:  # bandeau opaque derrière le texte
        contour, bord, style_bord = couleur_ass(st["couleurFond"], st["opaciteFond"]), max(6, round(st["taille"] * 0.16)), 3
    else:
        contour, bord, style_bord = couleur_ass(st["couleurContour"]), st["contour"], 1
    texte_c = couleur_ass(st["couleur"])
    taille = round(st["taille"] * polices.ratio_ligne(st["police"], st["poids"]), 2)
    LARGEUR, HAUTEUR = dimensions(c)
    tete = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {LARGEUR}
PlayResY: {HAUTEUR}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Defaut,{fam},{taille},{texte_c},{texte_c},{contour},&H00000000,0,0,0,0,100,100,0,0,{style_bord},{bord},0,5,{MARGE_COTES},{MARGE_COTES},0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    y = round(st["y"] * HAUTEUR)
    ev = []
    for l in lignes_visibles(c, langue):
        texte = l["texte"].upper() if st["majuscules"] else l["texte"]
        texte = re.sub(r"\s+", " ", texte).replace("{", "(").replace("}", ")").replace("\\", "/")
        ev.append(f"Dialogue: 0,{_temps_ass(l['debut'])},{_temps_ass(l['fin'])},Defaut,,0,0,0,,{{\\pos({LARGEUR // 2},{y})}}{texte}")
    return tete + "\n".join(ev) + "\n"


# ---------------------------------------------------------------- vidéo
def sonder(f: Path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(f)],
                       capture_output=True, text=True, timeout=120)
    if r.returncode:
        raise HTTPException(422, "Fichier vidéo illisible : " + r.stderr[-300:])
    info = json.loads(r.stdout)
    v = next((s for s in info["streams"] if s.get("codec_type") == "video"), None)
    if not v:
        raise HTTPException(422, "Aucune image dans ce fichier")
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        rot = int(sd.get("rotation", 0) or 0)
    w, h = int(v["width"]), int(v["height"])
    if abs(rot) in (90, 270):
        w, h = h, w
    return {"duree": float(info["format"].get("duration") or v.get("duration") or 0), "largeur": w, "hauteur": h,
            "codec": v.get("codec_name"), "audio": any(s.get("codec_type") == "audio" for s in info["streams"])}


def plans_de(c: dict) -> list[dict]:
    """Plans de l'extrait : le premier couvre le début, les suivants commencent à leur coupe (temps de la vidéo d'origine)."""
    return c.get("plans") or [{"t": None, "cadrage": c.get("cadrage", "flou"), "x": float(c.get("decalage", 0)), "y": 0.0, "zoom": 1.0}]


def plan_a(c: dict, t: float) -> dict:
    actif = plans_de(c)[0]
    for pl in plans_de(c)[1:]:
        if pl["t"] <= t + 1e-6:
            actif = pl
    return actif


def zone_recadrage(p: dict, pl: dict, dims: tuple[int, int] = (1080, 1920)) -> tuple[int, int, int, int]:
    """Rectangle (largeur, hauteur, x, y) pris dans la vidéo d'origine pour un plan « plein écran »."""
    LARGEUR, HAUTEUR = dims
    W, H = p["largeur"], p["hauteur"]
    if W / H > LARGEUR / HAUTEUR:
        bw, bh = H * LARGEUR / HAUTEUR, H
    else:
        bw, bh = W, W * HAUTEUR / LARGEUR
    z = max(1.0, min(3.0, float(pl.get("zoom", 1))))
    cw, ch = max(2, int(bw / z) // 2 * 2), max(2, int(bh / z) // 2 * 2)
    x = int((W - cw) * (0.5 + max(-1.0, min(1.0, float(pl.get("x", 0)))) / 2))
    y = int((H - ch) * (0.5 + max(-1.0, min(1.0, float(pl.get("y", 0)))) / 2))
    return cw, ch, x, y


def _filtre_plan(p: dict, pl: dict, entree: str, sortie: str, k: str = "", dims: tuple[int, int] = (1080, 1920)) -> str:
    LARGEUR, HAUTEUR = dims
    if pl.get("cadrage") == "centre":
        cw, ch, x, y = zone_recadrage(p, pl, dims)
        return f"{entree}crop={cw}:{ch}:{x}:{y},scale={LARGEUR}:{HAUTEUR},setsar=1{sortie}"
    z = max(1.0, min(3.0, float(pl.get("zoom", 1) or 1)))
    devant = f"scale={LARGEUR}:{HAUTEUR}:force_original_aspect_ratio=decrease"
    if z > 1.001:  # image entière agrandie (resserrement) : on garde le centre, dans la limite du cadre
        devant += (f",scale=trunc(iw*{z:.3f}/2)*2:trunc(ih*{z:.3f}/2)*2,"
                   f"crop=min(iw\\,{LARGEUR}):min(ih\\,{HAUTEUR})")
    return (f"{entree}split[a{k}][b{k}];"
            f"[a{k}]scale={LARGEUR}:{HAUTEUR}:force_original_aspect_ratio=increase,crop={LARGEUR}:{HAUTEUR},"
            f"boxblur=30:2,eq=brightness=-0.08[fond{k}];"
            f"[b{k}]{devant}[av{k}];"
            f"[fond{k}][av{k}]overlay=(W-w)/2:(H-h)/2,setsar=1{sortie}")


def filtre_image(p: dict, c: dict, t: float | None = None) -> str:
    """Cadrage et ambiance d'une image (pour la couverture) : le plan en cours à l'instant t de la vidéo d'origine."""
    amb = filtre_ambiance(c)
    pl = plan_a(c, c["debut"] if t is None else t)
    if not amb:
        return _filtre_plan(p, pl, "[0:v]", "[v]", dims=dimensions(c))
    return _filtre_plan(p, pl, "[0:v]", "[w]", dims=dimensions(c)) + f";[w]{amb}[v]"


def filtre_passage(p: dict, c: dict, debut: float, fin: float, entree: str, sortie: str, k: str = "") -> str:
    """Cadrage d'un passage (lu depuis l'entrée `entree`, qui commence à `debut`) : un filtre par plan, mis bout à bout."""
    coupes = [pl for pl in plans_de(c)[1:] if debut + 0.2 < pl["t"] < fin - 0.2]
    dims = dimensions(c)
    if not coupes:
        return _filtre_plan(p, plan_a(c, debut), f"{entree}fps=30,", sortie, k, dims)
    bornes = [0.0] + [round(pl["t"] - debut, 3) for pl in coupes] + [round(fin - debut, 3)]
    plans = [plan_a(c, debut)] + coupes
    n = len(plans)
    morceaux = [f"{entree}fps=30,split={n}" + "".join(f"[s{k}_{i}]" for i in range(n))]
    for i, pl in enumerate(plans):
        f = f":end={bornes[i + 1]}" if i < n - 1 else ""
        morceaux.append(_filtre_plan(p, pl, f"[s{k}_{i}]trim=start={bornes[i]}{f},setpts=PTS-STARTPTS,", f"[p{k}_{i}]", f"{k}_{i}", dims))
    morceaux.append("".join(f"[p{k}_{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0{sortie}")
    return ";".join(morceaux)


def filtre_video(p: dict, c: dict) -> str:
    """Cadrage de la vidéo d'un extrait d'un seul passage (entrée 0), sortie [v]."""
    return filtre_passage(p, c, c["debut"], c["fin"], "[0:v]", "[v]")


# ---------------------------------------------------------------- ambiance (filtre d'image, sous les textes)
AMBIANCES = ("aucune", "archive", "nb", "nuit", "chaud", "cinema")
SEPIA = ((0.393, 0.769, 0.189), (0.349, 0.686, 0.168), (0.272, 0.534, 0.131))


def ambiance_de(c: dict) -> dict:
    a = c.get("ambiance") or {}
    return {"preset": a.get("preset") if a.get("preset") in AMBIANCES else "aucune",
            "intensite": float(a.get("intensite", 0.7)), "grain": float(a.get("grain", 0)), "vignette": float(a.get("vignette", 0))}


def filtre_ambiance(c: dict) -> str:
    """Chaîne de filtres ffmpeg de l'ambiance (vide si aucune). Même réglages que l'aperçu de la page."""
    a = ambiance_de(c)
    i, f = max(0.0, min(1.0, a["intensite"])), []
    n = lambda x: f"{x:.4f}"
    pr = a["preset"]
    if pr == "archive" and i:
        m = [[(1 - i) * (r == k) + i * SEPIA[r][k] for k in range(3)] for r in range(3)]
        f.append("colorchannelmixer=" + ":".join(f"{c_}{k_}={n(m[r][k])}" for r, c_ in enumerate("rgb") for k, k_ in enumerate("rgb")))
        f.append(f"eq=contrast={n(1 + 0.12 * i)}:brightness={n(-0.03 * i)}")
    elif pr == "nb" and i:
        f.append(f"hue=s={n(1 - i)}")
        f.append(f"eq=contrast={n(1 + 0.15 * i)}")
    elif pr == "nuit" and i:
        f.append(f"eq=brightness={n(-0.1 * i)}:saturation={n(1 - 0.35 * i)}")
        f.append(f"colorbalance=rs={n(-0.08 * i)}:gs={n(-0.02 * i)}:bs={n(0.12 * i)}:rm={n(-0.05 * i)}:bm={n(0.08 * i)}")
    elif pr == "chaud" and i:
        f.append(f"colorbalance=rs={n(0.08 * i)}:bs={n(-0.08 * i)}:rm={n(0.08 * i)}:gm={n(0.02 * i)}:bm={n(-0.08 * i)}:rh={n(0.05 * i)}:bh={n(-0.05 * i)}")
        f.append(f"eq=saturation={n(1 + 0.12 * i)}")
    elif pr == "cinema" and i:
        f.append(f"eq=contrast={n(1 + 0.18 * i)}:saturation={n(1 - 0.12 * i)}")
        f.append(f"colorbalance=rs={n(-0.06 * i)}:bs={n(0.08 * i)}:rh={n(0.08 * i)}:gh={n(0.02 * i)}:bh={n(-0.06 * i)}")
    g = max(0.0, min(1.0, a["grain"]))
    if g > 0.01:
        f.append(f"noise=alls={round(4 + 26 * g)}:allf=t+u")
    v = max(0.0, min(1.0, a["vignette"]))
    if v > 0.01:
        f.append(f"vignette=angle={n(0.25 + 0.6 * v)}")
    return ",".join(f)


# ---------------------------------------------------------------- stickers (GIF ou PNG transparents posés sur la vidéo)
def dossier_stickers(pid: str) -> Path:
    d = PROJETS / pid / "stickers"
    d.mkdir(exist_ok=True)
    return d


def stickers_de(pid: str, c: dict, total: float) -> list[dict]:
    res = []
    for s in c.get("stickers") or []:
        f = dossier_stickers(pid) / s["fichier"]
        d, fin = max(0.0, s["debut"]), min(total, s["fin"])
        if f.exists() and fin - d >= 0.1:
            res.append({**s, "chemin": f, "debut": d, "fin": fin})
    return res


def image_video(f: Path, t: float, filtre: str | None = None) -> np.ndarray:
    """Image d'une vidéo à l'instant t (avec un filtre de cadrage éventuel), en BGR."""
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{max(0.0, t):.3f}", "-i", str(f), "-frames:v", "1"]
    cmd += ["-filter_complex", filtre, "-map", "[v]"] if filtre else []
    r = subprocess.run(cmd + ["-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, timeout=120)
    img = cv2.imdecode(np.frombuffer(r.stdout, np.uint8), cv2.IMREAD_COLOR) if r.stdout else None
    if img is None:
        raise HTTPException(500, "Impossible d'extraire l'image : " + r.stderr.decode(errors="ignore")[-300:])
    return img


def dossier_rendus(pid: str) -> Path:
    d = PROJETS / pid / "rendus"
    d.mkdir(exist_ok=True)
    return d


def video_finale(pid: str, n: int) -> Path:
    return dossier_rendus(pid) / f"extrait-{n}.mp4"


def rendre(pid: str, n: int) -> None:
    """Vidéo d'un extrait (9:16 ou 16:9) : chaque passage cadré, passages mis bout à bout (coupe franche), ambiance,
    stickers, puis sous-titres par-dessus. Le son suit les passages."""
    p = lire(pid)
    c = trouver_clip(p, n)
    base = dossier_rendus(pid) / f"extrait-{n}"
    ps = passages.liste(c)
    total = passages.duree(c)
    source = str(chemin_source(p))
    audio = bool(p.get("audio", True))
    LARGEUR, HAUTEUR = dimensions(c)
    entrees, morceaux = [], []
    for k, pa in enumerate(ps):
        entrees += ["-ss", f"{pa['debut']:.3f}", "-t", f"{pa['fin'] - pa['debut']:.3f}", "-i", source]
        morceaux.append(filtre_passage(p, c, pa["debut"], pa["fin"], f"[{k}:v]", f"[pv{k}]", str(k)))
    if len(ps) == 1:
        morceaux.append("[pv0]null[vc]")
    else:
        morceaux.append("".join(f"[pv{k}]" for k in range(len(ps))) + f"concat=n={len(ps)}:v=1:a=0[vc]")
    courant = "vc"
    amb = filtre_ambiance(c)
    if amb:
        morceaux.append(f"[{courant}]{amb}[va]")
        courant = "va"
    for j, s in enumerate(stickers_de(pid, c, total)):
        k = len(ps) + j
        entrees += (["-ignore_loop", "0"] if s["chemin"].suffix == ".gif" else ["-loop", "1"]) + ["-i", str(s["chemin"])]
        largeur = max(8, round(s["l"] * LARGEUR / 2) * 2)
        morceaux.append(f"[{k}:v]format=rgba,scale={largeur}:-1[sk{j}]")
        x, y = f"{s['x'] * LARGEUR:.1f}-w/2", f"{s['y'] * HAUTEUR:.1f}-h/2"
        morceaux.append(f"[{courant}][sk{j}]overlay=x={x}:y={y}:enable='between(t,{s['debut']:.3f},{s['fin']:.3f})'"
                        f":shortest=1:format=auto[st{j}]")
        courant = f"st{j}"
    langue = c.get("langueIncrustee", "aucune")
    if langue in ("fr", "en") and lignes_visibles(c, langue):
        st = c["sousTitres"]
        polices.fichier_ou_secours(st["police"], st["poids"])  # téléchargée avant le rendu
        ass = base.with_suffix(f".{langue}.ass")
        ass.write_text(fichier_ass(c, langue, st), "utf-8")
        chemin = str(ass).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
        morceaux.append(f"[{courant}]ass='{chemin}':fontsdir='{polices.dossier_pretes()}'[v]")
    else:
        morceaux.append(f"[{courant}]null[v]")

    import volume
    modifier_clip(pid, n, message="Mesure du volume")
    vol = volume.reglage_passages(source, [(pa["debut"], pa["fin"]) for pa in ps], c.get("volume")) if audio else None
    modifier_clip(pid, n, volumeInfo=vol)
    son = volume.filtres(vol)
    if audio:
        if len(ps) == 1:
            morceaux.append("[0:a]" + (",".join(son) if son else "anull") + "[a]")
        else:
            morceaux.append("".join(f"[{k}:a]" for k in range(len(ps))) + f"concat=n={len(ps)}:v=0:a=1"
                            + ("," + ",".join(son) if son else "") + "[a]")
    sortie = base.with_suffix(".tmp.mp4")
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *entrees,
           "-filter_complex", ";".join(morceaux), "-map", "[v]", *(["-map", "[a]"] if audio else []), "-t", f"{total:.3f}",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", "30",
           "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart",
           "-progress", "pipe:1", "-nostats", str(sortie)]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    derniere = 0.0
    for ligne in proc.stdout:
        if ligne.startswith("out_time_us=") and ligne.strip()[12:].isdigit():
            prog = min(0.99, int(ligne.strip()[12:]) / 1e6 / max(total, 0.1))
            if prog - derniere >= 0.05:
                derniere = prog
                modifier_clip(pid, n, progression=round(prog, 2))
    proc.wait()
    if proc.returncode:
        raise RuntimeError("ffmpeg : " + proc.stderr.read()[-800:])
    sortie.replace(base.with_suffix(".mp4"))
    for lg in ("fr", "en"):
        (base.parent / f"extrait-{n}.{lg}.srt").write_text(fichier_srt(c, lg), "utf-8")


def image_apercu(pid: str, c: dict, u: float) -> np.ndarray:
    """Image exacte de la vidéo finale à l'instant u (cadrage et ambiance, sans textes) : pour vérifier l'ambiance."""
    p = lire(pid)
    s = passages.vers_source(c, u)
    filtre = _filtre_plan(p, plan_a(c, s), "[0:v]", "[w]", dims=dimensions(c))
    amb = filtre_ambiance(c)
    filtre += f";[w]{amb}[v]" if amb else ";[w]null[v]"
    return image_video(chemin_source(p), s, filtre)
