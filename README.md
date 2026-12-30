# Seasons Atelier

L'atelier de création de Seasons : vidéos 9:16 ou 16:9 depuis YouTube, des captures de partition ou des rushes
tournés à la main (studio de montage par le texte), éditeur de posts (carrousels, stories) avec modèles et dossiers,
envoi à Postiz (« socials »).

## Comment une version arrive sur le NAS

1. Envoi sur `main` : GitHub construit l'image, lance `tests/fumee.sh` dedans et publie
   `ghcr.io/<compte>/atelier:main` (pour essayer).
2. Une étiquette `v0.15.0` publie `ghcr.io/<compte>/atelier:0.15.0` et `:latest`.
3. Dans Dockge, stack `atelier`, panneau `.env` : `ATELIER_IMAGE_VERSION=0.15.0`, puis **Update**.
   Revenir en arrière : remettre l'ancien numéro, **Update**.

## Appliquer une nouvelle version reçue

Version livrée en fichier `.patch`, depuis le dossier du dépôt :

```
git am "Atelier 0.15.0.patch"
git tag v0.15.0
git push
git push origin v0.15.0
```

(`git push --follow-tags` n'envoie pas une étiquette créée par `git tag v…` : il faut `git push origin v…`.)

## Arborescence

- `app/` : serveur FastAPI (Python 3.12) et pages (`app/static`, sans étape de construction).
- `Dockerfile`, `requirements.txt` : l'image (ffmpeg, OpenCV, Pillow).
- `deploiement/` : le compose de la stack Dockge et un exemple de `.env` (aucun secret dans ce dépôt).
- `tests/fumee.sh` : vérifications de base lancées sur chaque image avant publication.

Les réglages sont lus dans `ATELIER_<NOM>` (l'ancien préfixe `CLIPS_` est encore accepté).
Le studio de rushes demande à Whisper les horaires des mots : le conteneur Whisper doit utiliser le moteur
`faster_whisper` ou `openai_whisper` (variable `ASR_ENGINE`), sinon le studio l'indique clairement.
`ATELIER_GIPHY_CLE` (facultatif) active la recherche de stickers GIPHY dans l'éditeur vidéo ; sans elle,
on peut toujours importer ses propres GIF ou PNG.
Les tâches longues passent par trois files, une tâche à la fois chacune : préparation des projets (YouTube, rushes,
montage), création des vidéos, analyse des enregistrements d'écran. Chaque tâche en file ou en cours a un bouton
**Annuler** (accueil, page du projet, studio, page de partition). L'annulation tue aussitôt le ffmpeg en cours ; une
requête déjà partie vers Whisper, Gemini ou MeTube finit d'abord, et la tâche s'arrête juste après. Le travail déjà
fait est gardé : **Relancer** reprend à l'étape interrompue, un montage annulé revient au studio, une vidéo annulée
garde ses réglages. Un redémarrage du conteneur, lui, relance les tâches qui étaient en cours.
Les données (projets, posts, médias, polices) vivent dans `/data`, monté depuis le dossier du NAS.
Dans le code, « clip » désigne un extrait vidéo (les routes `/api/projets/…/clips/…` ne changent pas).
