# Seasons Clips

Création de contenu pour Seasons : clips vidéo 9:16 depuis YouTube ou des captures de partition,
éditeur de posts (carrousels, stories) avec modèles, envoi à Postiz.

## Comment une version arrive sur le NAS

1. Le code est envoyé sur `main` : GitHub construit l'image, lance `tests/fumee.sh` dedans et publie
   `ghcr.io/<compte>/seasons-clips:main` (pour essayer).
2. Une étiquette `v0.10.2` publie `ghcr.io/<compte>/seasons-clips:0.10.2` et `:latest`.
3. Dans Dockge, stack `seasons-clips`, panneau `.env` : `CLIPS_IMAGE_VERSION=0.10.2`, puis **Update**.
   Revenir en arrière : remettre l'ancien numéro, **Update**.

## Arborescence

- `app/` : serveur FastAPI (Python 3.12) et pages (`app/static`, sans étape de construction).
- `Dockerfile`, `requirements.txt` : l'image (ffmpeg, OpenCV, Pillow).
- `deploiement/` : le compose de la stack Dockge et un exemple de `.env` (aucun secret dans ce dépôt).
- `tests/fumee.sh` : vérifications de base lancées sur chaque image avant publication.

Les données (projets, posts, médias, polices) vivent dans `/data`, monté depuis `/mnt/vol1/seasons-clips`.

## Appliquer une nouvelle version reçue en fichier .patchs

Depuis le dossier du dépôt :

```
git am "Seasons Clips 0.10.2.patch"
git tag v0.10.2
git push --follow-tags
```

GitHub construit l'image ; quand l'action est verte, mets `CLIPS_IMAGE_VERSION=0.10.2` dans le `.env` de la stack et clique sur **Update**.
