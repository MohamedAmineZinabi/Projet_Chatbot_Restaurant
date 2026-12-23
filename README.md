# SnackZinabi, chatbot de commande pour restaurant

Un assistant IA prend la commande du client par écrit ou à la voix. Dès que le client tape
« je confirme », la commande apparaît en temps réel sur l'écran du chef.

- **Backend** : FastAPI, MySQL, Groq (chat et transcription), recherche vectorielle FAISS
- **Frontend** : React, TypeScript, Vite, Tailwind, application Android via Capacitor

## Fonctionnement du chatbot

Le client écrit en français, en anglais, en arabe ou en darija (lettres arabes ou latines) et peut
changer de langue à tout moment. Le bot répond dans la langue du dernier message.

Le modèle de langage ne rédige aucune réponse, il ne peut donc pas inventer un plat ou un prix :

1. **Analyse** : une réponse courte (« grand », « aucune », « 5 ») est comprise sans IA. Sinon, une
   seule requête au LLM reformule le message en question autonome et en extrait un
   objet JSON strict (intention, articles, table, allergies...).
2. **Vérification** : le code n'accepte une valeur que si elle figure au menu **et** dans le message
   du client, ou si elle renvoie au dernier plat évoqué (« j'en veux deux »).
3. **Recherche** : mots du menu dans les quatre langues, puis embeddings multilingues. Sous le seuil
   de similarité, le bot dit qu'il ne sait pas.
4. **Réponse** : les textes viennent de [backend/replies.py](backend/replies.py), les prix et les
   totaux sont calculés à partir du menu.

La mémoire (commande, table, dernier plat évoqué, allergies, langue) est enregistrée en base pour
chaque `session_id`. Le LLM reçoit cette mémoire et les 8 derniers échanges. Une conversation sans
commande est effacée après `SESSION_TTL_HOURS` heures d'inactivité.

Une commande n'est enregistrée que si le client confirme un récapitulatif complet. Voir
[backend/ordering.py](backend/ordering.py).

Le menu ne contient ni boissons, ni allergènes, ni horaires : le bot le dit et renvoie vers l'équipe.
Pour qu'il puisse répondre, il faut ajouter ces données et le code qui les affiche.

## Démarrage

Prérequis : Docker Desktop, une clé [Gemini](https://aistudio.google.com/apikey) et une clé
[Groq](https://console.groq.com/keys), toutes deux gratuites.

1. Copier `.env.example` en `.env`.
2. Remplir `GEMINI_API_KEY`, `GROQ_API_KEY`, `SECRET_KEY`, `DB_PASSWORD` et `MYSQL_ROOT_PASSWORD`
   (la commande pour générer une valeur aléatoire est dans le fichier).
3. Lancer :

```
docker compose up -d --build --wait
```

| Service        | Adresse                      |
| -------------- | ---------------------------- |
| Application    | http://localhost:5173        |
| État de l'API  | http://localhost:8010/health |

Créer un compte, se connecter, puis ouvrir le mode client dans un onglet et le mode chef dans un
autre. Un compte correspond à un restaurant : il ne voit que ses propres commandes.

Arrêter avec `docker compose down`. Ajouter `-v` efface aussi la base de données.

> Une base créée par une ancienne version garde son ancien mot de passe MySQL : reprendre
> l'ancien `DB_PASSWORD` dans `.env`, ou repartir d'une base vide.

## Développement

Pour recharger le frontend à chaud :

```
docker compose up -d --build --wait backend
cd frontend
npm ci
npm run dev
```

Vite relaie `/api` et `/ws` vers le backend. Arrêter d'abord le conteneur `frontend` s'il tourne,
car il utilise le même port (`docker compose stop frontend`).

### Vérifications

```
docker compose --profile test run --rm --build tests
docker compose --profile test run --rm tests ruff check --no-cache .
docker compose --profile test run --rm tests mypy --cache-dir /tmp/mypy .
docker compose --profile test run --rm tests pip-audit -r requirements.txt
```

```
cd frontend
npm run typecheck
npm run lint
npm run build
npm audit
```

Le test de bout en bout mène de vraies conversations avec le backend en marche : quatre langues,
changement de langue, références, pièges. Il consomme environ 30 requêtes au LLM :

```
docker compose --profile test run --rm tests python tests/e2e.py
```

phpMyAdmin (http://localhost:8081) : `docker compose --profile tools up -d phpmyadmin`

## Configuration

Toutes les variables sont décrites dans [.env.example](.env.example). Les principales :

| Variable              | Rôle                                                                |
| --------------------- | ------------------------------------------------------------------- |
| `GEMINI_MODELS`       | Modèles de chat Gemini, essayés dans l'ordre                        |
| `GROQ_MODEL`          | Modèle utilisé si Gemini ne répond pas                              |
| `GROQ_FALLBACK_MODEL` | Modèle utilisé quand le quota du premier est épuisé                 |
| `ALLOWED_ORIGINS`     | Origines autorisées (CORS et WebSocket), `*` est refusé             |
| `SESSION_TTL_HOURS`   | Durée de vie d'une conversation sans commande (72 h par défaut)      |
| `ENABLE_DOCS`         | `true` pour exposer `/docs` en développement                        |

Les quotas gratuits varient selon le compte : voir Google AI Studio et la console Groq. Sur le palier
gratuit de Gemini, Google peut utiliser les messages pour améliorer ses produits : préférer le palier
payant avec de vrais clients. Les limites de
débit se règlent dans [backend/config.py](backend/config.py). Elles sont gardées en mémoire : le
backend doit tourner avec un seul worker, ou utiliser un stockage partagé comme Redis.

Le menu se trouve dans [backend/chatbot_snack.json](backend/chatbot_snack.json). Reconstruire le
backend après une modification.

## Application Android

L'application a besoin d'une API accessible en HTTPS :

```
cd frontend
$env:VITE_API_BASE_URL = "https://api.exemple.com"
npm run build
npx cap sync android
```

Ajouter `https://localhost` (origine de Capacitor) à `ALLOWED_ORIGINS` côté serveur.

## Mise en production

- Placer un reverse proxy HTTPS devant le port 5173 : le microphone l'exige hors `localhost`.
- Derrière ce proxy, nginx voit une seule adresse IP. Configurer `real_ip` dans
  [frontend/nginx.conf](frontend/nginx.conf), sinon tous les visiteurs partagent la même limite
  de connexion.
- Ne jamais committer `.env`. Une clé publiée par erreur doit être révoquée, même si le commit est
  supprimé ensuite.
