#!/usr/bin/env bash
# Lance l'image, se connecte, crée un post, l'enregistre, le duplique, le range : s'arrête à la première erreur.
set -euo pipefail
IMAGE="${1:-atelier:test}"
NOM=atelier-fumee
docker rm -f $NOM >/dev/null 2>&1 || true
docker run -d --name $NOM -p 18096:8000 -e ATELIER_UTILISATEUR=essai -e ATELIER_MOT_DE_PASSE='Essai*12345' \
  -e ATELIER_DONNEES=/tmp/donnees -e ATELIER_URL_PUBLIQUE=http://localhost:18096 "$IMAGE" >/dev/null
trap 'docker logs $NOM | tail -40; docker rm -f $NOM >/dev/null' EXIT
for i in $(seq 1 40); do curl -sf -o /dev/null localhost:18096/connexion && break; sleep 1; done
A=(-sf -u 'essai:Essai*12345')
curl "${A[@]}" localhost:18096/api/reglages >/dev/null
curl "${A[@]}" -o /dev/null localhost:18096/posts
ID=$(curl "${A[@]}" -X POST -H 'Content-Type: application/json' -d '{"nom":"Essai","format":"4:5","pages":2,"dossier":"Tests"}' localhost:18096/api/posts | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
DOC=$(curl "${A[@]}" localhost:18096/api/posts/$ID)
echo "$DOC" | python3 -c '
import json,sys; d=json.load(sys.stdin)
d["calques"]=[{"type":"texte","texte":"Bonjour *Seasons*","police":"inter","x":10,"y":10,"l":500,"h":80,"zone":{"libelle":"Titre"}},
              {"type":"forme","forme":"rect","remplissage":"#e0702f","x":0,"y":0,"l":100,"h":100}]
print(json.dumps(d))' > /tmp/doc.json
curl "${A[@]}" -X PUT -H 'Content-Type: application/json' --data @/tmp/doc.json localhost:18096/api/posts/$ID | python3 -c 'import json,sys; d=json.load(sys.stdin); assert len(d["calques"])==2 and d["calques"][0]["zone"]["libelle"]=="Titre", d'
COPIE=$(curl "${A[@]}" -X POST -H 'Content-Type: application/json' -d '{"type":"post","nom":"Copie"}' localhost:18096/api/posts/$ID/dupliquer | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
curl "${A[@]}" -X POST -H 'Content-Type: application/json' -d '{"dossier":"Rangé"}' localhost:18096/api/posts/$COPIE/ranger | python3 -c 'import json,sys; assert json.load(sys.stdin)["dossier"]=="Rangé"'
curl "${A[@]}" -X POST -H 'Content-Type: application/json' -d '{"format":"9:16"}' localhost:18096/api/posts/$ID/decliner >/dev/null
N=$(curl "${A[@]}" localhost:18096/api/posts | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))')
[ "$N" = 3 ] || { echo "attendu 3 posts, trouvé $N"; exit 1; }
# sans clé GIPHY, la recherche répond par une explication (422), pas par une panne
CODE=$(curl -s -o /dev/null -w '%{http_code}' -u essai:Essai*12345 "localhost:18096/api/giphy?q=fire")
[ "$CODE" = 422 ] || { echo "GIPHY sans clé : attendu 422, reçu $CODE"; exit 1; }
# studio de rushes : création d'un projet, page du studio, état d'attente des rushes
RID=$(curl "${A[@]}" -X POST -H 'Content-Type: application/json' -d '{"titre":"Fumee rushes","format":"16:9"}' localhost:18096/api/rushes | python3 -c "import json,sys; print(json.load(sys.stdin)['id'])")
curl "${A[@]}" "localhost:18096/api/projets/$RID/studio" | grep -q '"rushes_envoi"' || { echo "Studio : état inattendu"; exit 1; }
curl "${A[@]}" -o /dev/null "localhost:18096/projet/$RID/studio" || { echo "Page du studio absente"; exit 1; }
# annuler : refusé (409) quand rien ne tourne, plutôt qu'une panne
CODE=$(curl -s -o /dev/null -w '%{http_code}' -u essai:Essai*12345 -X POST "localhost:18096/api/projets/$RID/annuler")
[ "$CODE" = 409 ] || { echo "Annuler sans tâche : attendu 409, reçu $CODE"; exit 1; }
CODE=$(curl -s -o /dev/null -w '%{http_code}' -u essai:Essai*12345 -X POST "localhost:18096/api/projets/$RID/rushes/lancer")
[ "$CODE" = 422 ] || { echo "Lancer sans rush : attendu 422, reçu $CODE"; exit 1; }
curl "${A[@]}" -X DELETE "localhost:18096/api/projets/$RID" >/dev/null || { echo "Suppression du projet de rushes impossible"; exit 1; }
for f in poster.js moteur-post.js konva.min.js accueil.html editeur.js editeur.html studio.js studio.html; do curl "${A[@]}" -o /dev/null localhost:18096/static/$f; done
curl "${A[@]}" localhost:18096/connexion | grep -q "Seasons Atelier"
python3 - <<'PY'
import urllib.request, base64
png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAACgAAAAeCAIAAADRv8uKAAAALklEQVR42u3NMQEAMAgAIF0kMxnWWIvg6QMFyOmKCy+OiMVisVgsFovFYrF49wEZiwGaRALO9QAAAABJRU5ErkJggg==")  # image 40 × 30
r = urllib.request.Request("http://localhost:18096/api/medias?nom=essai.png", data=png, method="POST",
    headers={"Authorization": "Basic " + base64.b64encode(b"essai:Essai*12345").decode()})
import json; m = json.load(urllib.request.urlopen(r)); assert m["l"] == 40, m
PY
echo "Tests de fumée : OK"
