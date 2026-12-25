# AGENTS.md — Stock Regression

Guide d'orientation pour toute IA reprenant ce dépôt depuis une conversation vierge.

## 1. Contexte & objectif

- **Projet** : **Stock Regression** (`https://github.com/Paul-Alexis22/stock-regression`), application web d'analyse de **droite de régression boursière long terme** (10 ans / 20 ans / depuis 2003 / depuis 1992 / Max / période libre).
- **Version actuelle** : **`v0.3.0`** (tags existants : `v0.2.0`, `v0.2.1`, `v0.3.0`).
- **Méthodologie de référence (Hiboo)** : fidèle aux deux vidéos méthodologiques Hiboo (Marie de Raismes & Guillaume Rouvier) :
  1. Pente et durée : https://youtu.be/gDPnfpviW2M
  2. Loi log-normale et canaux σ : https://youtu.be/m1CZGkBxn8w
- **Propriétaire & langue** : `Paul-Alexis22` (**data engineer**). **Toujours communiquer en français** dans les réponses, commentaires UI et messages de commit/documentation en français (identifiants de code en anglais).
- **Déploiement cible** : VPS via Docker derrière un reverse proxy HTTPS (Nginx/Caddy), à mettre en place ultérieurement.

## 2. Architecture & carte des fichiers

```text
stock-regression/
├── backend/
│   ├── main.py              # App FastAPI, routes API (/api/*), fichiers statiques (/static, /), version applicative
│   ├── models.py            # Schémas Pydantic (réponses, types d'horizons/modes/intervalles)
│   ├── regression.py        # Moteur mathématique Hiboo (OLS log/linéaire, ±1σ/±2σ, volatilité, stabilité 10A/20A)
│   ├── market_data.py       # Client Yahoo Finance (yfinance), caches mémoire LRU+TTL & single-flight (SANS BDD)
│   └── security.py          # SecurityHeadersMiddleware (CSP/Trusted Types, HSTS) & RateLimitMiddleware anti-spoofing
├── frontend/
│   ├── index.html           # Interface HTML5 sémantique (aucun script ni handler inline)
│   ├── css/styles.css       # Design system responsive clair/sombre (CSS vanilla pur)
│   └── js/
│       ├── chart.js         # Graphique Canvas HiDPI sans dépendance (log/linéaire, bleu/rouge Hiboo, tooltips)
│       └── app.js           # Contrôleur UI, autocomplétion locale 0 ms + cache client + AbortController
├── tests/
│   ├── conftest.py          # Fixtures (reset cache & rate limiter, api_client, build_synthetic_history)
│   ├── unit/
│   │   ├── test_regression.py
│   │   ├── test_market_data.py
│   │   └── test_security_components.py
│   └── integration/
│       ├── test_api_integration.py
│       └── test_security_integration.py
├── .github/workflows/ci.yml # CI GitHub Actions : Lint/Bandit/Node → Tests (>= 85 %) → Build Docker
├── Dockerfile               # Image prod non-root (appuser, XDG_CACHE_HOME=/tmp/.cache)
├── docker-compose.yml       # Orchestration durcie (read_only, tmpfs /tmp, cap_drop ALL, bind 127.0.0.1)
├── .dockerignore
├── .env.example             # Documentation des variables d'environnement
├── pyproject.toml           # Configuration pytest (marqueurs stricts) & ruff
├── requirements.txt         # Dépendances production uniquement (sans pytest/httpx)
├── requirements-dev.txt     # Dépendances dev/CI (pytest, pytest-cov, httpx, ruff, bandit)
└── README.md                # Documentation utilisateur + section "Historique des versions"
```

### Endpoints API principaux
- `GET /api/health` — Healthcheck Docker/VPS (exempté du rate limiting)
- `GET /api/stocks/popular` — Catalogue curaté de 29 valeurs (PEA / Europe / US / Indices)
- `GET /api/stocks/search?q=...&limit=10` — Recherche classée sans accents (catalogue local + `yf.Search` mis en cache)
- `GET /api/stocks/{symbol}/regression?horizon=20y&price_type=adj_close&mode=log&interval=1wk&ddof=2` — Calcul complet + stabilité 10A/20A + comparaisons multi-horizons (supporte aussi `horizon=custom&start_date=YYYY-MM-DD&end_date=YYYY-MM-DD`)

## 3. Invariants métier (Méthodologie Hiboo)

À préserver sauf demande explicite de l'utilisateur :

- **Modèle par défaut** : loi log-normale (`mode="log"`), régression OLS sur `y = ln(P)` contre le temps exact en années (`(d - d_0).days / 365.25`), `ddof=2`.
- **Défauts UI/API** : horizon **`20y`**, dividendes réinvestis (**`adj_close`**), échelle logarithmique, pas hebdomadaire (`1wk`), bandes **`±1σ` et `±2σ`** affichées.
- **Formules clés** (`backend/regression.py`) :
  - Pente annuelle : `CAGR = exp(β) - 1`.
  - Volatilité Hiboo (largeur `1σ`) : `(exp(σ) - 1) * 100`. Repères calibrés sur les vidéos : Air Liquide ~10 %, L'Oréal ~15–19 %, moyenne marché ~28–30 %, OPmobility ~100 %.
  - Canaux multiplicatifs : `P̂(t) * exp(±k * σ)` (`k ∈ {1, 2}`).
  - Bruit flottant : `σ <= 1e-12` est traité comme `0.0` (évite des z-scores aberrants sur série parfaite).
- **5 zones de la cloche log-normale** (`classify_valuation`) :
  - `z <= -2.0` : Opportunité manifeste (~2,5 %)
  - `-2.0 < z <= -1.0` : En solde / Décote (~13,5 %)
  - `-1.0 < z < 1.0` : Zone normale (~68 %)
  - `1.0 <= z < 2.0` : Cher / Surévalué (~13,5 %)
  - `z >= 2.0` : Surévalué manifeste (~2,5 %)
- **Stabilité 10A vs 20A** (`evaluate_stability`) : seuil `±2,5 pts/an`, détection d'inversion de signe et alerte si historique `< 20 ans`.
- **3 conditions de fiabilité Hiboo** : historique ≥ 20 ans, pente portée par les bénéfices (et non un effet PER), absence de rupture de modèle économique.
- **Palette graphique Hiboo** : courbe du cours en **bleu**, droite centrale de régression en **rouge**.

## 4. Invariants techniques, sécurité & performance

### Frontend
- **Stack pure** : HTML5 / CSS3 / JavaScript vanilla uniquement. **Pas de Tailwind**, pas de framework JS, **pas de violet sur fond sombre**.
- **Zéro sink DOM XSS** : jamais d'`.innerHTML`, `.outerHTML`, `document.write(`, `eval(`, `new Function(` ni de scripts/handlers inline (`onclick=`, etc.). Utiliser `createElement`, `textContent`, `replaceChildren` (contrôlé automatiquement par `test_frontend_has_no_dangerous_dom_sinks_or_inline_scripts`).
- **Compatibilité CSP & Trusted Types** : le frontend doit rester compatible avec `script-src 'self'` et `require-trusted-types-for 'script'`.

### Backend — Sécurité (`backend/security.py`)
- `SecurityHeadersMiddleware` : CSP stricte (profil `DOCS_CSP` assoupli uniquement sur `/docs`, `/redoc`, `/openapi.json`), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, `COOP`/`CORP`, et `Strict-Transport-Security` (si `ENABLE_HSTS=true` ou HTTPS).
- **CORS** : désactivé par défaut (same-origin) ; `parse_cors_origins` rejette systématiquement `*`.
- **Rate limiting** : `SlidingWindowRateLimiter` (clés suivies bornées à `10000`) via `RateLimitMiddleware` sur `/api/*` hors `/api/health` (`429` + `Retry-After`).
- **Anti-spoofing IP** : `extract_client_ip()` ignore les en-têtes proxy si `TRUST_PROXY_HEADERS=false` ; lorsqu'il est à `true`, il privilégie **`X-Real-IP`** puis le **dernier hop** de `X-Forwarded-For` (ajouté par le reverse proxy), jamais le premier hop falsifiable.

### Backend — Données marché & performance (`backend/market_data.py`)
- **100 % cache mémoire (AUCUNE base de données / SQLite dans `backend/`)** :
  - `_cache` : historiques `(symbol, interval)` borné LRU+TTL (`CACHE_TTL_SECONDS=1800`, `CACHE_MAX_SIZE=256`).
  - `_search_cache` : requêtes de recherche `(norm_q, limit)` borné LRU+TTL (`SEARCH_CACHE_TTL_SECONDS=600`, `SEARCH_CACHE_MAX_SIZE=256`) — ne met jamais en cache une erreur réseau transitoire.
  - `_metadata_cache` : métadonnées ticker bornées LRU (`512` entrées).
  - `_inflight_locks` : déduplication *single-flight* par `(symbol, interval)` contre les requêtes concurrentes identiques.
- **Recherche rapide** : `_normalize_search_text()` (NFKD, sans accents/apostrophes/tirets), classement (ticker exact > préfixe ticker > préfixe nom > sous-chaîne). `yf.Search` est sauté pour 1 caractère ou un ticker populaire exact et appelé avec `news_count=0`, `lists_count=0`, `recommended=0`, `include_cb=False`, `timeout=YAHOO_TIMEOUT_SECONDS`.
- **Métadonnées rapides** : `_resolve_metadata()` utilise dans l'ordre le catalogue `POPULAR_BY_SYMBOL`, puis `_metadata_cache` + `ticker.history_metadata` (0 appel réseau supplémentaire), et ne retombe sur `ticker.info` que si le nom ou la devise manque encore.
- **Résilience Yahoo Finance** : chaîne de fallback `period="max"` → `start="1990-01-01"` → `period="20y"` → `period="10y"` avec `auto_adjust=False`, `actions=False` (conserve `Adj Close`), `timeout=YAHOO_TIMEOUT_SECONDS`, et extraction par colonnes (sans `df.iterrows()`).

### Docker & environnement
- Image prod : utilisateur non-root `appuser`, `read_only: true`, `tmpfs` `/tmp`, **`XDG_CACHE_HOME=/tmp/.cache`** (indispensable pour le cache SQLite interne de `yfinance`), `cap_drop: [ALL]`, `no-new-privileges:true`, port lié uniquement à `127.0.0.1:${PORT:-8000}:8000`, `ENABLE_DOCS=false` en prod.
- Garder `requirements.txt` sans dépendances de test (`pytest`/`httpx` restent dans `requirements-dev.txt`).

## 5. Commandes de référence (dev, lint, sécurité, tests)

Utiliser l'environnement virtuel local `.venv/` :

```bash
# Serveur local
.venv/bin/uvicorn backend.main:app --reload --port 8000

# Lint, sécurité statique & syntaxe JS
.venv/bin/ruff check backend tests
.venv/bin/bandit -r backend -ll
node --check frontend/js/chart.js && node --check frontend/js/app.js

# Tests (marqueurs stricts : unit, integration, security)
.venv/bin/pytest -m unit -v --cov=backend --cov-report=
.venv/bin/pytest -m "integration or security" -v --cov=backend --cov-append --cov-report=term-missing --cov-fail-under=85
```

- Seuil de couverture exigé par la CI : **85 %** (état `v0.3.0` : **77 / 77 tests verts**, couverture **95,81 %**).
- Vérifier les règles `ruff` (`E, F, W, I, S, B`, `S101` ignoré dans `tests/`, `extend-immutable-calls` pour `fastapi.Query` et `fastapi.Depends`) dans `pyproject.toml`.

## 6. Conventions Git & releases

- Workflow recommandé : créer une branche `feat/...` ou `fix/...` → vérifier en local → ouvrir une PR vers `main` → attendre que les 3 jobs CI (`.github/workflows/ci.yml`) soient verts → merger → poser un tag annoté `vX.Y.Z` sur `main`.
- **Ne pas pousser, merger ou taguer sur GitHub sans demande explicite de l'utilisateur.**
- Lors d'une release :
  1. Mettre à jour `version="..."` dans `backend/main.py`.
  2. Mettre à jour la section `## Historique des versions` dans `README.md`.
  3. Mettre à jour la version et les éventuels changements d'architecture dans ce fichier `AGENTS.md`.

## 7. Points volontairement différés (NE PAS implémenter sans demande)

- **Base de données (SQLite / PostgreSQL / Redis)** : **NE PAS introduire de BDD de sa propre initiative.** L'utilisateur est data engineer et souhaite concevoir et implémenter la couche base de données avec attention et pédagogie lorsqu'il sera devant son ordinateur. Tout doit rester en cache mémoire d'ici là.
- **Déploiement VPS** : configuration Nginx/Caddy (TLS 1.3 + `X-Real-IP`) et mise en ligne différées à la demande de l'utilisateur.
- **Idées d'évolutions futures déjà discutées** : cloche log-normale en bordure du graphique, projection +2/+3 ans & TRI de retour à la droite, décomposition BPA/PER, screener / carte radar 2D (pente vs volatilité), détecteur de rupture de régime, backtest *walk-forward*, portefeuille local (`localStorage`), mode duel, export PNG/CSV, tests E2E Playwright.
