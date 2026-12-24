"""Polices Google Fonts pour les sous-titres et les couvertures.

Les fichiers viennent du dépôt officiel google/fonts sur GitHub. Chaque police est
téléchargée à la première utilisation, puis « figée » dans la graisse choisie et
renommée « Atelier <Nom> <graisse> » : le rendu vidéo (libass), la couverture (Pillow)
et l'aperçu dans le navigateur utilisent ainsi exactement le même fichier.
"""
import os
import threading
import urllib.parse
import urllib.request
from pathlib import Path

from fontTools.ttLib import TTFont
from fontTools.varLib import instancer
from config import env

DEPOT = env("POLICES_DEPOT", "https://raw.githubusercontent.com/google/fonts/main").rstrip("/")
SYSTEME = Path(env("DOSSIER_POLICES", "/usr/share/fonts/truetype/dejavu"))

# id : (nom, catégorie, {graisse: chemin dans le dépôt}). Un même chemin pour plusieurs graisses = police variable.
def _var(chemin, *poids):
    return {p: chemin for p in poids}


CATALOGUE = {
    "montserrat": ("Montserrat", "Sans serif", _var("ofl/montserrat/Montserrat[wght].ttf", 400, 600, 700, 800, 900)),
    "poppins": ("Poppins", "Sans serif", {400: "ofl/poppins/Poppins-Regular.ttf", 700: "ofl/poppins/Poppins-Bold.ttf",
                                          900: "ofl/poppins/Poppins-Black.ttf"}),
    "inter": ("Inter", "Sans serif", _var("ofl/inter/Inter[opsz,wght].ttf", 400, 600, 700, 800, 900)),
    "roboto": ("Roboto", "Sans serif", _var("ofl/roboto/Roboto[wdth,wght].ttf", 400, 500, 700, 900)),
    "rubik": ("Rubik", "Sans serif", _var("ofl/rubik/Rubik[wght].ttf", 400, 500, 700, 900)),
    "worksans": ("Work Sans", "Sans serif", _var("ofl/worksans/WorkSans[wght].ttf", 400, 600, 700, 900)),
    "leaguespartan": ("League Spartan", "Sans serif", _var("ofl/leaguespartan/LeagueSpartan[wght].ttf", 400, 600, 700, 900)),
    "lexend": ("Lexend", "Sans serif", _var("ofl/lexend/Lexend[wght].ttf", 400, 600, 700, 800)),
    "oswald": ("Oswald", "Condensée", _var("ofl/oswald/Oswald[wght].ttf", 400, 500, 600, 700)),
    "bebasneue": ("Bebas Neue", "Condensée", {400: "ofl/bebasneue/BebasNeue-Regular.ttf"}),
    "anton": ("Anton", "Condensée", {400: "ofl/anton/Anton-Regular.ttf"}),
    "barlowcondensed": ("Barlow Condensed", "Condensée", {400: "ofl/barlowcondensed/BarlowCondensed-Regular.ttf",
                                                          700: "ofl/barlowcondensed/BarlowCondensed-Bold.ttf",
                                                          800: "ofl/barlowcondensed/BarlowCondensed-ExtraBold.ttf"}),
    "teko": ("Teko", "Condensée", _var("ofl/teko/Teko[wght].ttf", 400, 500, 600, 700)),
    "archivoblack": ("Archivo Black", "Condensée", {400: "ofl/archivoblack/ArchivoBlack-Regular.ttf"}),
    "playfairdisplay": ("Playfair Display", "Serif", _var("ofl/playfairdisplay/PlayfairDisplay[wght].ttf", 400, 700, 900)),
    "lora": ("Lora", "Serif", _var("ofl/lora/Lora[wght].ttf", 400, 600, 700)),
    "ebgaramond": ("EB Garamond", "Serif", _var("ofl/ebgaramond/EBGaramond[wght].ttf", 400, 600, 800)),
    "cormorantgaramond": ("Cormorant Garamond", "Serif", _var("ofl/cormorantgaramond/CormorantGaramond[wght].ttf", 400, 600, 700)),
    "cinzel": ("Cinzel", "Serif", _var("ofl/cinzel/Cinzel[wght].ttf", 400, 700, 900)),
    "bitter": ("Bitter", "Serif", _var("ofl/bitter/Bitter[wght].ttf", 400, 700, 900)),
    "dmserifdisplay": ("DM Serif Display", "Serif", {400: "ofl/dmserifdisplay/DMSerifDisplay-Regular.ttf"}),
    "abrilfatface": ("Abril Fatface", "Serif", {400: "ofl/abrilfatface/AbrilFatface-Regular.ttf"}),
    "tinos": ("Tinos", "Serif", {400: "ofl/tinos/Tinos-Regular.ttf", 700: "ofl/tinos/Tinos-Bold.ttf"}),
    "archivonarrow": ("Archivo Narrow", "Condensée", _var("ofl/archivonarrow/ArchivoNarrow[wght].ttf", 400, 500, 600, 700)),
    # italiques (proposées par le bouton « Italique » de l'éditeur de posts)
    "ebgaramonditalique": ("EB Garamond Italique", "Italique", _var("ofl/ebgaramond/EBGaramond-Italic[wght].ttf", 400, 600, 800)),
    "playfairdisplayitalique": ("Playfair Display Italique", "Italique", _var("ofl/playfairdisplay/PlayfairDisplay-Italic[wght].ttf", 400, 700, 900)),
    "loraitalique": ("Lora Italique", "Italique", _var("ofl/lora/Lora-Italic[wght].ttf", 400, 600, 700)),
    "cormorantgaramonditalique": ("Cormorant Garamond Italique", "Italique", _var("ofl/cormorantgaramond/CormorantGaramond-Italic[wght].ttf", 400, 600, 700)),
    "montserratitalique": ("Montserrat Italique", "Italique", _var("ofl/montserrat/Montserrat-Italic[wght].ttf", 400, 600, 700, 800, 900)),
    "interitalique": ("Inter Italique", "Italique", _var("ofl/inter/Inter-Italic[opsz,wght].ttf", 400, 600, 700, 800, 900)),
    "archivonarrowitalique": ("Archivo Narrow Italique", "Italique", _var("ofl/archivonarrow/ArchivoNarrow-Italic[wght].ttf", 400, 500, 600, 700)),
    "tinositalique": ("Tinos Italique", "Italique", {400: "ofl/tinos/Tinos-Italic.ttf", 700: "ofl/tinos/Tinos-BoldItalic.ttf"}),
    "specialelite": ("Special Elite", "Caractère", {400: "apache/specialelite/SpecialElite-Regular.ttf"}),
    "imfellenglish": ("IM Fell English", "Caractère", {400: "ofl/imfellenglish/IMFeENrm28P.ttf"}),
    "imfellenglishsc": ("IM Fell English SC", "Caractère", {400: "ofl/imfellenglishsc/IMFeENsc28P.ttf"}),
    "unifrakturmaguntia": ("UnifrakturMaguntia", "Caractère", {400: "ofl/unifrakturmaguntia/UnifrakturMaguntia-Book.ttf"}),
}

VERROU = threading.Lock()
_dossier: Path | None = None


def initialiser(dossier: Path) -> None:
    global _dossier
    _dossier = dossier
    (dossier / "sources").mkdir(parents=True, exist_ok=True)
    (dossier / "pretes-atelier").mkdir(parents=True, exist_ok=True)


def dossier_pretes() -> Path:
    return _dossier / "pretes-atelier"  # polices figées sous le nom « Atelier … »


def liste() -> list[dict]:
    return [{"id": i, "nom": nom, "categorie": cat, "poids": sorted(f),
             **({"italique": i + "italique"} if i + "italique" in CATALOGUE else {}),
             **({"droite": i[:-len("italique")]} if i.endswith("italique") else {})} for i, (nom, cat, f) in CATALOGUE.items()]


def poids_proche(pid: str, poids: int) -> int:
    dispo = sorted(CATALOGUE[pid][2])
    return min(dispo, key=lambda p: (abs(p - int(poids)), -p))


def valide(pid: str) -> bool:
    return pid in CATALOGUE


def famille(pid: str, poids: int) -> str:
    """Nom de famille de la police figée (le même pour libass, Pillow et le navigateur)."""
    return f"Atelier {CATALOGUE[pid][0]} {poids}"


def _telecharger(chemin: str) -> Path:
    cible = _dossier / "sources" / Path(chemin).name
    if cible.exists():
        return cible
    url = f"{DEPOT}/{urllib.parse.quote(chemin)}"
    tmp = cible.with_name(cible.name + ".partiel")
    with urllib.request.urlopen(url, timeout=60) as r, open(tmp, "wb") as f:
        f.write(r.read())
    tmp.replace(cible)
    return cible


def _renommer(police: TTFont, fam: str) -> None:
    nom_ps = "".join(c for c in fam if c.isalnum())[:60] + "-Regular"
    table = police["name"]
    for rec in list(table.names):
        if rec.nameID in (1, 2, 3, 4, 6, 16, 17, 21, 22, 25):
            table.removeNames(nameID=rec.nameID)
    for nid, valeur in ((1, fam), (2, "Regular"), (3, nom_ps), (4, fam), (6, nom_ps)):
        table.setName(valeur, nid, 3, 1, 0x409)
        table.setName(valeur, nid, 1, 0, 0)
    if "OS/2" in police:
        police["OS/2"].usWeightClass = 400
        police["OS/2"].fsSelection = (police["OS/2"].fsSelection & ~0b1100001) | 0b1000000  # « Regular »
    if "head" in police:
        police["head"].macStyle = 0


def fichier(pid: str, poids: int) -> Path:
    """Chemin de la police prête à l'emploi (téléchargée et figée au premier appel)."""
    if pid not in CATALOGUE:
        raise KeyError(pid)
    poids = poids_proche(pid, poids)
    cible = dossier_pretes() / f"{pid}-{poids}.ttf"
    if cible.exists():
        return cible
    with VERROU:
        if cible.exists():
            return cible
        source = _telecharger(CATALOGUE[pid][2][poids])
        police = TTFont(str(source))
        if "fvar" in police:
            position = {}
            for axe in police["fvar"].axes:
                v = poids if axe.axisTag == "wght" else axe.defaultValue
                position[axe.axisTag] = max(axe.minValue, min(axe.maxValue, v))
            police = instancer.instantiateVariableFont(police, position)
        for t in ("STAT", "fvar", "gvar", "avar", "HVAR", "MVAR", "cvar"):
            if t in police:
                del police[t]
        _renommer(police, famille(pid, poids))
        tmp = cible.with_name(cible.name + ".partiel")
        police.save(str(tmp))
        tmp.replace(cible)
    return cible


_METRIQUES: dict[str, float] = {}


def ratio_ligne(pid: str, poids: int) -> float:
    """Hauteur de ligne de la police (usWinAscent + usWinDescent) en multiple de sa taille.
    libass dimensionne le texte sur cette hauteur : on s'en sert pour que la taille réglée
    corresponde à la même taille de lettres dans la vidéo, l'aperçu et la couverture."""
    cle = f"{pid}-{poids_proche(pid, poids)}"
    if cle not in _METRIQUES:
        try:
            f = TTFont(str(fichier(pid, poids)), lazy=True)
            os2, upm = f["OS/2"], f["head"].unitsPerEm
            ratio = (os2.usWinAscent + os2.usWinDescent) / upm
            _METRIQUES[cle] = ratio if 0.6 < ratio < 3 else 1.2
        except Exception:
            return 1.2
    return _METRIQUES[cle]


def fichier_ou_secours(pid: str, poids: int) -> Path:
    try:
        return fichier(pid, poids)
    except Exception:
        return SYSTEME / "DejaVuSans-Bold.ttf"


def precharger(couples: list[tuple[str, int]]) -> None:
    for pid, poids in couples:
        try:
            fichier(pid, poids)
        except Exception:
            pass
