# Stock Regression

Application web d'analyse de **droite de régression boursière long terme (10 ans / 20 ans / depuis 2003)** fidèle à la méthodologie **Hiboo** (loi log-normale, dividendes réinvestis, canaux d'écarts-types $\pm 1\sigma$ / $\pm 2\sigma$, volatilité et test de stabilité 10 ans vs 20 ans).

Conçue pour être légère, sans clé API externe (données historiques Yahoo Finance via `yfinance`) et prête pour un déploiement ultérieur sur VPS avec Docker.

## Méthodologie Hiboo implémentée

Basée sur les deux vidéos méthodologiques de référence de Hiboo (Marie de Raismes & Guillaume Rouvier) :

1. **Loi log-normale & échelle logarithmique** : régression par moindres carrés ordinaires (OLS) sur $y_i = \ln(P_i)$ en fonction du temps exact en années $t_i$, donnant une droite centrale $\hat{P}(t) = e^{\alpha + \beta t}$ (tracée en rouge) autour du cours (en bleu) avec une pente annuelle $\text{CAGR} = e^\beta - 1$.
2. **Dividendes réinvestis par défaut (`Adj Close`)** : représente le rendement total réellement perçu par l'actionnaire, avec bascule instantanée vers le cours hors dividendes (`Close`, ajusté des splits).
3. **Canaux $\pm 1\sigma$ / $\pm 2\sigma$ et volatilité Hiboo** :
   - La volatilité affichée correspond à la taille d'un écart-type $e^{\sigma} - 1$ (repère marché moyen $\approx 28\text{–}30\ \%$ : ex. Air Liquide $\approx 10\ \%$, L'Oréal $\approx 15\text{–}19\ \%$, OPmobility $\approx 100\ \%$).
   - **5 zones de la cloche log-normale** : Opportunité manifeste ($< -2\sigma$, $\approx 2{,}5\ \%$ du temps), En solde ($-2\sigma$ à $-1\sigma$), Zone normale ($-1\sigma$ à $+1\sigma$, $\approx 68\ \%$ du temps), Cher ($+1\sigma$ à $+2\sigma$) et Surévalué manifeste ($> +2\sigma$, $\approx 2{,}5\ \%$ du temps).
4. **Horizons & test de stabilité** :
   - Accès direct **10 ans**, **20 ans** (défaut), **Depuis 2003** (repère actions Hiboo), **Depuis 1992** (repère indices), **Max**, ainsi qu'une **période personnalisée début → fin** pour analyser chaque décennie.
   - **Test automatique de stabilité 10 ans vs 20 ans** et rappel des **3 conditions de fiabilité Hiboo** (historique $\ge 20$ ans, pente portée par les bénéfices et non un effet PER, absence de rupture de modèle économique).

## Architecture

```text
stock-regression/
├── backend/
│   ├── main.py          # Serveur FastAPI + routes API + fichiers statiques
│   ├── models.py        # Schémas Pydantic
│   ├── regression.py    # Moteur mathématique Hiboo (OLS log-normal, ±1σ/±2σ, volatilité, stabilité)
│   ├── market_data.py   # Client Yahoo Finance (yfinance), caches LRU/TTL mémoire (historique, recherche, métadonnées) & single-flight
│   └── security.py      # Headers HTTP défensifs (CSP/Trusted Types, HSTS) & rate limiting anti-spoofing
├── frontend/
│   ├── index.html       # Interface HTML5 sémantique (zéro script inline)
│   ├── css/styles.css   # Design system responsive (clair/sombre)
│   └── js/
│       ├── chart.js     # Graphique Canvas HiDPI (bleu/rouge Hiboo, log & linéaire)
│       └── app.js       # Contrôleur UI, autocomplétion et diagnostics (zéro innerHTML)
├── tests/
│   ├── unit/            # Tests unitaires (mathématiques, cache/données, sécurité)
│   └── integration/     # Tests d'intégration FastAPI & sécurité HTTP
├── .github/workflows/
│   └── ci.yml           # Pipeline CI (Ruff, Bandit, Node check, Pytest >= 85 %, Docker build)
├── Dockerfile           # Image Docker de production (non-root, XDG_CACHE_HOME=/tmp/.cache)
└── docker-compose.yml   # Orchestration durcie prête pour VPS
```

## Démarrage local

### Avec Python (3.12+)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn backend.main:app --reload --port 8000
```

Ouvrez ensuite `http://localhost:8000`.

### Avec Docker (VPS ou local)

```bash
cp .env.example .env
docker compose up -d --build
```

## Endpoints API

- `GET /api/health` — Vérification de santé du service
- `GET /api/stocks/popular` — Valeurs populaires (dont L'Oréal `OR.PA`, Air Liquide `AI.PA`, Dassault Aviation `AM.PA`, OPmobility `OPM.PA`…)
- `GET /api/stocks/search?q=loreal` — Autocomplétion de tickers
- `GET /api/stocks/{symbol}/regression?horizon=20y&price_type=adj_close&mode=log&interval=1wk` — Calcul complet de la droite de régression, des canaux $\pm 1\sigma$ / $\pm 2\sigma$, de la stabilité 10A/20A et du tableau multi-horizons (supporte aussi `horizon=custom&start_date=YYYY-MM-DD&end_date=YYYY-MM-DD`)

## Sécurité (prêt pour VPS)

- **Headers HTTP défensifs** (`backend/security.py`) : CSP stricte avec **Trusted Types** (`require-trusted-types-for 'script'`, `script-src 'self'`, `object-src 'none'`, `base-uri 'none'`, `frame-ancestors 'none'`), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, `Permissions-Policy`, `COOP`/`CORP` et HSTS activable derrière un reverse proxy HTTPS (`ENABLE_HSTS=true`, `TRUST_PROXY_HEADERS=true`).
- **Zéro sink DOM XSS** : aucun `innerHTML`, `outerHTML` ou handler inline dans le frontend (`frontend/js/*.js`, `frontend/index.html`).
- **CORS restrictif & anti-abus** : aucune origine wildcard (`*`) par défaut (`CORS_ORIGINS` configurable), rate limiting glissant par IP (`RATE_LIMIT_PER_MINUTE=60`) résistant au spoofing `X-Forwarded-For` (priorité à `X-Real-IP`, sinon dernier hop ajouté par le reverse proxy), et caches mémoire LRU+TTL bornés sans base de données (`CACHE_MAX_SIZE=256`, `SEARCH_CACHE_MAX_SIZE=256`, métadonnées via `history_metadata` + déduplication *single-flight*).
- **Conteneur Docker durci** : utilisateur non-root `appuser`, système de fichiers `read_only: true` avec `tmpfs` sur `/tmp` et `XDG_CACHE_HOME=/tmp/.cache` (pour le cache SQLite `yfinance`), `cap_drop: [ALL]`, `no-new-privileges:true`, liaison sur `127.0.0.1` uniquement (à exposer via Nginx/Caddy HTTPS) et `.dockerignore`.

## Tests & Pipeline CI

Installer les dépendances de développement :

```bash
pip install -r requirements-dev.txt
```

Exécuter la pipeline complète en local :

```bash
# Lint & audit de sécurité statique
ruff check backend tests
bandit -r backend -ll
node --check frontend/js/chart.js && node --check frontend/js/app.js

# Tests unitaires (mathématiques, cache/données, sécurité)
pytest -m unit -v

# Tests d'intégration HTTP & sécurité
pytest -m "integration or security" -v

# Suite complète avec rapport de couverture (seuil CI : 85 %)
pytest --cov=backend --cov-report=term-missing --cov-fail-under=85
```

Le workflow GitHub Actions [`.github/workflows/ci.yml`](.github/workflows/ci.yml) exécute automatiquement ces vérifications ainsi que le build Docker sur chaque `push` et `pull_request` vers `main`.

## Historique des versions

- **`v0.3.0`** — Optimisation recherche & chargement (100 % cache mémoire, sans base de données) : lecture de `history_metadata` pour éviter le 2ᵉ appel réseau `ticker.info`, caches mémoire LRU+TTL dédiés à la recherche et aux métadonnées, recherche sans accents/apostrophes classée par pertinence, verrou *single-flight* contre les requêtes concurrentes identiques, appels `yf.Search`/`history` allégés avec timeout configurable, autocomplétion locale 0 ms + annulation `AbortController` côté frontend et 77 tests (95,8 % de couverture).
- **`v0.2.1`** — Durcissement sécurité VPS & pipeline CI/tests : headers HTTP défensifs (CSP stricte + Trusted Types, COOP/CORP, HSTS), zéro `innerHTML`/script inline côté frontend, rate limiting anti-spoofing (`X-Real-IP` puis dernier hop de `X-Forwarded-For`), conteneur Docker durci (`read_only: true`, `XDG_CACHE_HOME=/tmp/.cache`, `cap_drop: [ALL]`, liaison `127.0.0.1`), allègement de `requirements.txt`, suite de tests unitaires/intégration/sécurité et workflow GitHub Actions.
- **`v0.2.0`** — Calibrage complet sur la méthodologie Hiboo : régression OLS log-normale (pente CAGR, volatilité Hiboo `exp(σ) − 1`, canaux $\pm 1\sigma$ / $\pm 2\sigma$, 5 zones de cloche), dividendes réinvestis par défaut (`Adj Close`), horizons 10 ans / 20 ans / Depuis 2003 / Depuis 1992 / Max / période personnalisée, test automatique de stabilité 10 ans vs 20 ans et tableau multi-horizons cliquable.
