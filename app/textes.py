"""Titre, description et tags pour les réseaux, proposés par l'IA à partir d'un contexte.

Deux façons de faire :
- automatique : Gemini (la clé ATELIER_GEMINI_CLE, offre gratuite) renvoie trois propositions, affichées dans l'appli ;
- manuelle : la consigne est copiée pour être collée dans Gemini ou ChatGPT (sur le site, gratuit).
"""
import passages
import services

LANGUES = {
    "fr": "en français",
    "en": "en anglais",
    "fr+en": "en français, puis la même description traduite en anglais en dessous (séparée par une ligne vide)",
}
VUES = {"pianoroll": "un piano roll (notes MIDI qui défilent sous une tête de lecture)",
        "partition": "une partition d'orchestre qui défile sous une tête de lecture"}
LONGUEUR_TRANSCRIPTION = 3000


def par_defaut() -> dict:
    return {"contexte": "", "langue": "fr", "propositions": [], "statut": None, "message": None}


def nettoyer(v: dict, ancien: dict | None) -> dict:
    t = {**par_defaut(), **(ancien or {})}
    if "contexte" in v:
        t["contexte"] = str(v["contexte"] or "")[:3000]
    if v.get("langue") in LANGUES:
        t["langue"] = v["langue"]
    return t


def nettoyer_tags(v) -> list[str]:
    tags = []
    for x in v if isinstance(v, list) else []:
        x = " ".join(str(x).replace("#", "").split())[:40]
        if x and x.lower() not in (y.lower() for y in tags):
            tags.append(x)
    return tags[:20]


def _transcription(c: dict) -> str:
    lignes = (c.get("lignes") or {}).get("fr") or (c.get("lignes") or {}).get("en") or []
    texte = " ".join(str(l.get("texte") or "").strip() for l in lignes).strip()
    return texte[:LONGUEUR_TRANSCRIPTION] + (" [...]" if len(texte) > LONGUEUR_TRANSCRIPTION else "")


def _reseaux(c: dict) -> str:
    noms = {"instagram": "Instagram (Reel)", "youtube": "YouTube (Short ou vidéo)", "tiktok": "TikTok"}
    return ", ".join(noms[r] for r in (c.get("publication") or {}).get("reseaux") or [] if r in noms) or "Instagram, YouTube"


def contexte(p: dict, c: dict, presentation: str) -> list[str]:
    """Ce que l'IA sait de la vidéo : présentation de l'artiste, nature de la vidéo, contenu, contexte donné."""
    t = c.get("textesIA") or par_defaut()
    lignes = []
    if presentation.strip():
        lignes.append("Qui publie (à garder en tête, sans le recopier tel quel) :\n" + presentation.strip())
    duree = round(passages.duree(c))
    if p.get("type") == "ecran":
        reg = c.get("ecran") or {}
        vue = VUES.get(reg.get("vue"), VUES["pianoroll"])
        format_ = "verticale (Reel, Short)" if reg.get("format", "9:16") == "9:16" else "horizontale (YouTube)"
        lignes.append(f"La vidéo : {duree} secondes, {format_}. On voit {vue}, filmé par une caméra virtuelle qui suit "
                      f"la musique, sans voix. Titre du morceau ou du projet : « {p['titre']} ».")
        if reg.get("sousTitre"):
            lignes.append(f"Texte affiché sous le titre dans la vidéo : « {reg['sousTitre']} ».")
    else:
        nature = "un extrait musical" if p.get("type") == "musique" else "un extrait parlé"
        lignes.append(f"La vidéo : {nature} de {duree} secondes, tiré de « {p['titre']} ». Titre de l'extrait : « {c['titre']} ».")
        tr = _transcription(c)
        if tr:
            lignes.append("Ce qui est dit dans l'extrait (transcription) :\n" + tr)
    if t.get("contexte", "").strip():
        lignes.append("Contexte donné par l'artiste pour cette vidéo (prioritaire) :\n" + t["contexte"].strip())
    lignes.append("Réseaux visés : " + _reseaux(c) + ".")
    return lignes


REGLES = """Règles pour donner envie de cliquer sans que ça sonne « écrit par une IA » :
- Première ligne de la description = l'accroche, moins de 110 caractères (c'est tout ce qu'on voit avant « plus ») : une tension, une question, un détail concret ou un contraste. Jamais « Dans cette vidéo ».
- Ensuite 1 à 3 phrases courtes, concrètes, à la première personne si c'est l'artiste qui parle. Termine par une invitation simple (une question ouverte qui appelle un commentaire, ou enregistrer, ou écouter la suite) plutôt qu'un ordre.
- Pas d'emojis. Pas de tiret long. Pas de point d'exclamation en série. Pas de mots creux ou publicitaires : « découvrez », « plongez », « incroyable », « épique », « voyage », « magique », « immersif », « ne manquez pas ».
- N'invente rien : aucune date, sortie, nom, chiffre ou fait qui ne figure pas dans le contexte.
- Hashtags Instagram : 3 à 5, sans espace, mélange de 1 ou 2 larges (#orchestralmusic) et de plus précis liés au contenu ; pas de hashtags génériques vides (#instagood, #viral, #fyp).
- Titre (YouTube, TikTok) : moins de 60 caractères, le mot-clé principal au début, une curiosité ou une promesse concrète, sans majuscules partout ni clickbait mensonger.
- Tags YouTube : 8 à 12 mots-clés ou expressions de recherche, du plus précis au plus large, sans #.
- Les trois propositions doivent avoir des angles vraiment différents (par exemple : coulisses de la composition, émotion ou histoire du morceau, détail technique qui intrigue)."""


def consigne(p: dict, c: dict, presentation: str, pour_site: bool) -> str:
    t = c.get("textesIA") or par_defaut()
    langue = LANGUES.get(t.get("langue"), LANGUES["fr"])
    debut = ("Tu es un community manager spécialisé dans les vidéos courtes de musique (compositeurs, orchestration, métal "
             "symphonique). Propose 3 versions du texte de publication pour la vidéo décrite ci-dessous, pensées pour un taux "
             f"de clic et d'interaction maximal. Description écrite {langue} ; hashtags et tags dans la langue la plus "
             "recherchée pour ce sujet.")
    morceaux = [debut, "", *contexte(p, c, presentation), "", REGLES]
    if pour_site:
        morceaux += ["", "Présente chaque version ainsi, sans autre commentaire :",
                     "VERSION n (angle)", "Titre : ...", "Description :", "...", "Hashtags : #... #...", "Tags YouTube : ..., ..."]
    return "\n".join(morceaux)


SCHEMA = {"type": "OBJECT", "properties": {"propositions": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
    "angle": {"type": "STRING"}, "titre": {"type": "STRING"}, "description": {"type": "STRING"},
    "hashtags": {"type": "ARRAY", "items": {"type": "STRING"}}, "tags": {"type": "ARRAY", "items": {"type": "STRING"}}},
    "required": ["angle", "titre", "description", "hashtags", "tags"]}}}, "required": ["propositions"]}


def proposer(p: dict, c: dict, presentation: str) -> list[dict]:
    rep = services.gemini_json({
        "contents": [{"role": "user", "parts": [{"text": consigne(p, c, presentation, pour_site=False)}]}],
        "generationConfig": {"temperature": 0.9, "responseMimeType": "application/json", "responseSchema": SCHEMA}})
    props = []
    for x in (rep.get("propositions") if isinstance(rep, dict) else None) or []:
        hashtags = ["#" + h.lstrip("#").replace(" ", "") for h in nettoyer_tags(x.get("hashtags"))][:6]
        props.append({"angle": str(x.get("angle") or "")[:60], "titre": str(x.get("titre") or "")[:100],
                      "description": str(x.get("description") or "").strip()[:2000],
                      "hashtags": hashtags, "tags": nettoyer_tags(x.get("tags"))[:15]})
    if not props:
        raise services.ErreurService("Gemini n'a renvoyé aucune proposition. Réessaie.")
    return props[:3]
