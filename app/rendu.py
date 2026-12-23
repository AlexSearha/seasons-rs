"""Sous-titres (SRT, ASS stylé) et création des vidéos verticales 9:16."""
import json
import math
import re
import subprocess
from pathlib import Path

import cv2
import numpy as np
from fastapi import HTTPException

import polices
from stockage import HAUTEUR, LARGEUR, PROJETS, chemin_source, lire, modifier_clip, trouver_clip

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
    """Lignes de l'extrait, horaires ramenés au début de l'extrait."""
    res = []
    for l in c["lignes"].get(langue, []):
        d, f = max(l["debut"], c["debut"]), min(l["fin"], c["fin"])
        if f - d >= 0.2 and l["texte"].strip():
            res.append({"debut": d - c["debut"], "fin": f - c["debut"], "texte": l["texte"].strip()})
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


def zone_recadrage(p: dict, pl: dict) -> tuple[int, int, int, int]:
    """Rectangle (largeur, hauteur, x, y) pris dans la vidéo d'origine pour un plan « plein écran »."""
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


def _filtre_plan(p: dict, pl: dict, entree: str, sortie: str, k: str = "") -> str:
    if pl.get("cadrage") == "centre":
        cw, ch, x, y = zone_recadrage(p, pl)
        return f"{entree}crop={cw}:{ch}:{x}:{y},scale={LARGEUR}:{HAUTEUR},setsar=1{sortie}"
    return (f"{entree}split[a{k}][b{k}];"
            f"[a{k}]scale={LARGEUR}:{HAUTEUR}:force_original_aspect_ratio=increase,crop={LARGEUR}:{HAUTEUR},"
            f"boxblur=30:2,eq=brightness=-0.08[fond{k}];"
            f"[b{k}]scale={LARGEUR}:{HAUTEUR}:force_original_aspect_ratio=decrease[av{k}];"
            f"[fond{k}][av{k}]overlay=(W-w)/2:(H-h)/2,setsar=1{sortie}")


def filtre_image(p: dict, c: dict, t: float | None = None) -> str:
    """Cadrage d'une image (pour la couverture) : celui du plan en cours à l'instant t de la vidéo d'origine."""
    return _filtre_plan(p, plan_a(c, c["debut"] if t is None else t), "[0:v]", "[v]")


def filtre_video(p: dict, c: dict) -> str:
    """Cadrage de toute la vidéo : un filtre par plan, puis les plans mis bout à bout."""
    coupes = [pl for pl in plans_de(c)[1:] if c["debut"] + 0.2 < pl["t"] < c["fin"] - 0.2]
    if not coupes:
        return _filtre_plan(p, plan_a(c, c["debut"]), "[0:v]", "[v]")
    bornes = [0.0] + [round(pl["t"] - c["debut"], 3) for pl in coupes] + [round(c["fin"] - c["debut"], 3)]
    plans = [plan_a(c, c["debut"])] + coupes
    n = len(plans)
    morceaux = [f"[0:v]fps=30,split={n}" + "".join(f"[s{i}]" for i in range(n))]
    for i, pl in enumerate(plans):
        fin = f":end={bornes[i + 1]}" if i < n - 1 else ""
        morceaux.append(_filtre_plan(p, pl, f"[s{i}]trim=start={bornes[i]}{fin},setpts=PTS-STARTPTS,", f"[p{i}]", str(i)))
    morceaux.append("".join(f"[p{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[v]")
    return ";".join(morceaux)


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
    p = lire(pid)
    c = trouver_clip(p, n)
    base = dossier_rendus(pid) / f"extrait-{n}"
    duree = round(c["fin"] - c["debut"], 3)
    filtre = filtre_video(p, c)
    langue = c.get("langueIncrustee", "aucune")
    if langue in ("fr", "en") and lignes_visibles(c, langue):
        st = c["sousTitres"]
        polices.fichier_ou_secours(st["police"], st["poids"])  # téléchargée avant le rendu
        ass = base.with_suffix(f".{langue}.ass")
        ass.write_text(fichier_ass(c, langue, st), "utf-8")
        chemin = str(ass).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
        filtre = filtre[:-3] + f"[w];[w]ass='{chemin}':fontsdir='{polices.dossier_pretes()}'[v]"
    sortie = base.with_suffix(".tmp.mp4")
    import volume
    modifier_clip(pid, n, message="Mesure du volume")
    vol = volume.reglage(["-ss", f"{c['debut']:.3f}", "-t", f"{duree:.3f}", "-i", str(chemin_source(p))], c.get("volume"))
    modifier_clip(pid, n, volumeInfo=vol)
    son = ["-af", ",".join(volume.filtres(vol))] if vol else []
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{c['debut']:.3f}", "-i", str(chemin_source(p)),
           "-t", f"{duree:.3f}", "-filter_complex", filtre, "-map", "[v]", "-map", "0:a?", *son,
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", "30",
           "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart",
           "-progress", "pipe:1", "-nostats", str(sortie)]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    derniere = 0.0
    for ligne in proc.stdout:
        if ligne.startswith("out_time_us=") and ligne.strip()[12:].isdigit():
            prog = min(0.99, int(ligne.strip()[12:]) / 1e6 / max(duree, 0.1))
            if prog - derniere >= 0.05:
                derniere = prog
                modifier_clip(pid, n, progression=round(prog, 2))
    proc.wait()
    if proc.returncode:
        raise RuntimeError("ffmpeg : " + proc.stderr.read()[-800:])
    sortie.replace(base.with_suffix(".mp4"))
    for lg in ("fr", "en"):
        (base.parent / f"extrait-{n}.{lg}.srt").write_text(fichier_srt(c, lg), "utf-8")
