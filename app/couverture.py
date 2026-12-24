"""Couvertures.

Mode manuel (par défaut, gratuit) : l'appli télécharge l'image d'exemple et l'image à adapter, copie la consigne
et ouvre Gemini ou ChatGPT, puis tu réimportes l'image obtenue.
Mode automatique (seulement si ATELIER_GEMINI_IMAGE_CLE est renseignée, payant) : trois ingrédients : une image d'exemple (le style à imiter), une image à adapter (une image de l'extrait
ou une image importée) et le texte à écrire. Le modèle d'images de Gemini renvoie une proposition,
recadrée ici au format 9:16 (1080 x 1920).
"""
import io
from pathlib import Path

from PIL import Image

import services
from stockage import HAUTEUR, LARGEUR


TAILLES = {"9:16": (LARGEUR, HAUTEUR), "16:9": (1920, 1080)}


def recadrer(img: Image.Image, cx: float = 0.5, cy: float = 0.5, format_: str = "9:16") -> Image.Image:
    """Remplit le format voulu (comme object-fit: cover)."""
    L, H = TAILLES.get(format_, TAILLES["9:16"])
    w, h = img.size
    k = max(L / w, H / h)
    img = img.resize((max(L, round(w * k)), max(H, round(h * k))), Image.LANCZOS)
    x = round((img.width - L) * cx)
    y = round((img.height - H) * cy)
    return img.crop((x, y, x + L, y + H))


def _jpeg(img: Image.Image, qualite: int = 92) -> bytes:
    sortie = io.BytesIO()
    img.convert("RGB").save(sortie, "JPEG", quality=qualite)
    return sortie.getvalue()


def enregistrer_image(contenu: bytes, dest: Path, maxi: int = 2400) -> None:
    """Image importée : convertie en JPEG, `maxi` pixels au plus."""
    img = Image.open(io.BytesIO(contenu)).convert("RGB")
    k = maxi / max(img.size)
    if k < 1:
        img = img.resize((round(img.width * k), round(img.height * k)), Image.LANCZOS)
    dest.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest, "JPEG", quality=92)


def pour_ia(contenu: bytes, maxi: int = 1536) -> bytes:
    """Image réduite envoyée à l'IA (plus rapide, moins coûteux, même résultat)."""
    img = Image.open(io.BytesIO(contenu)).convert("RGB")
    k = maxi / max(img.size)
    if k < 1:
        img = img.resize((round(img.width * k), round(img.height * k)), Image.LANCZOS)
    return _jpeg(img, 90)


def consigne(texte: str, consignes: str, avec_exemple: bool = True, contexte: str = "", format_: str = "9:16") -> str:
    """Demande envoyée à l'IA, ou copiée pour la coller dans Gemini / ChatGPT avec les images 1-style et 2-a-modifier."""
    texte = " ".join(str(texte or "").split())
    if format_ == "16:9":
        lignes = ["Crée la miniature horizontale (format 16:9, 1920 x 1080 px) d'une vidéo YouTube. Réponds avec une seule image."]
    else:
        lignes = ["Crée la couverture verticale (format 9:16, 1080 x 1920 px) d'une vidéo courte (Reel Instagram, Short YouTube). "
                  "Réponds avec une seule image."]
    if contexte:
        lignes.append(f"Contexte : la vidéo s'intitule « {contexte} ».")
    if avec_exemple:
        lignes.append("IMAGE 1 (la première image jointe, « 1-style ») = référence de style. Reprends son esthétique : typographie (style de "
                      "police, graisse, casse), couleurs et effets du texte (contour, ombre, dégradé), taille et placement "
                      "du texte, étalonnage des couleurs, lumière, grain, ambiance et éléments graphiques.")
        lignes.append("IMAGE 2 (la deuxième image jointe, « 2-a-modifier ») = image à adapter. Garde son sujet et sa composition "
                      "reconnaissables, et applique-lui l'esthétique de l'image 1. Recadre-la en " + format_ + " sans déformer le sujet.")
    else:
        lignes.append("L'image jointe (« 2-a-modifier ») est l'image à adapter. Garde son sujet et sa composition "
                      "reconnaissables, donne-lui un rendu de couverture soigné et recadre-la en " + format_ + " sans déformer le sujet.")
    if texte:
        lignes.append(f"Écris ce texte, une seule fois, exactement comme ceci (orthographe et accents compris), et aucun "
                      f"autre texte : « {texte} ».")
    else:
        lignes.append("N'ajoute aucun texte.")
    if avec_exemple:
        lignes.append("Ne reprends aucun texte, logo ou filigrane de l'image 1.")
    if format_ == "16:9":
        lignes.append("Garde le texte gros et lisible même en petit, et laisse libre le coin en bas à droite (durée de la vidéo).")
    else:
        lignes.append("Garde le texte lisible et à l'écart des 12 % du haut et du bas de l'image (zones masquées par "
                      "l'interface des réseaux).")
    if consignes and consignes.strip():
        lignes.append("Consignes supplémentaires : " + consignes.strip())
    return "\n".join(lignes)


def en_couverture(contenu: bytes, format_: str = "9:16") -> bytes:
    """Image importée (faite à la main dans Gemini, ChatGPT...) : recadrée au format de la vidéo, en JPEG."""
    img = Image.open(io.BytesIO(contenu))
    img.load()
    return _jpeg(recadrer(img.convert("RGB"), format_=format_))


def generer(exemple: bytes, base: bytes, texte: str, consignes: str = "", format_: str = "9:16", contexte: str = "") -> bytes:
    """Renvoie la couverture proposée par l'IA, en JPEG au format de la vidéo."""
    parts = [
        {"text": consigne(texte, consignes, True, contexte, format_)},
        {"text": "IMAGE 1 (référence de style) :"},
        services.image_pour_gemini(pour_ia(exemple), "image/jpeg"),
        {"text": "IMAGE 2 (image à adapter) :"},
        services.image_pour_gemini(pour_ia(base), "image/jpeg"),
    ]
    resultat = services.gemini_image(parts, format_)
    try:
        img = Image.open(io.BytesIO(resultat))
        img.load()
    except Exception:
        raise services.ErreurService("L'image renvoyée par l'IA est illisible.")
    return _jpeg(recadrer(img.convert("RGB"), format_=format_))
