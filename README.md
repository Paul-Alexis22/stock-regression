# Stock Regression

Application web d'analyse de **droite de régression boursière long terme (10 ans / 20 ans)** inspirée de la méthodologie **Hiboo** (régression log-linéaire + canaux d'écarts-types ±1σ / ±2σ).

Conçue pour être légère, sans clé API externe (données historiques Yahoo Finance via `yfinance`) et prête pour un déploiement ultérieur sur VPS avec Docker.

## Fonctionnalités

- **Recherche d'actions** : valeurs françaises/européennes (PEA / CAC 40 : `OR.PA`, `AI.PA`, `MC.PA`, `RMS.PA`, `ASML.AS`…), actions US (`MSFT`, `AAPL`, `NVDA`…), indices (`^FCHI`, `^GSPC`) et recherche en direct sur l'ensemble des tickers Yahoo Finance.
- **Horizons 10 ans et 20 ans** en accès direct (plus 5 ans, 15 ans et Max) + tableau comparatif multi-horizons.
- **Droite de régression style Hiboo** :
  - Régression **log-linéaire** par défaut sur $\ln(P_t)$ en fonction du temps exact en années (droite centrale + canaux multiplicatifs ±1σ et ±2σ parallèles en échelle logarithmique).
  - Option de comparaison en **régression linéaire arithmétique**.
  - Indicateurs clés : **pente annuelle (CAGR)**, **cours théorique**, **écart en % et en σ (z-score)**, **$R^2$** et amplitude du canal ±1σ.
  - Paramètres ajustables dans l'interface : série (`Close` ajusté splits vs `Adj Close` dividendes réinvestis) et pas d'échantillonnage (`1d`, `1wk`, `1mo`).
- **Graphique interactif natif (Canvas HiDPI)** : zéro dépendance CDN, échelle logarithmique exacte, survol interactif avec info-bulle détaillée, mode clair/sombre automatique.

## Architecture

```text
stock-regression/
├── backend/
│   ├── main.py          # Serveur FastAPI + routes API + fichiers statiques
│   ├── models.py        # Schémas Pydantic
│   ├── regression.py    # Moteur mathématique (OLS log-linéaire / linéaire, ±1σ, ±2σ, CAGR, R²)
│   └── market_data.py   # Client Yahoo Finance (yfinance) + cache mémoire TTL
├── frontend/
│   ├── index.html       # Interface HTML5 sémantique
│   ├── css/styles.css   # Design system responsive (clair/sombre)
│   └── js/
│       ├── chart.js     # Graphique Canvas HiDPI (log & linéaire)
│       └── app.js       # Contrôleur UI & autocomplétion
├── tests/               # Tests unitaires mathématiques et tests API
├── Dockerfile           # Image Docker de production
└── docker-compose.yml   # Orchestration prête pour VPS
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
- `GET /api/stocks/popular` — Liste des valeurs populaires (PEA / EU / US / Indices)
- `GET /api/stocks/search?q=loreal` — Autocomplétion de tickers
- `GET /api/stocks/{symbol}/regression?horizon=10y&mode=log&price_type=close&interval=1wk&ddof=2` — Calcul complet de la droite de régression, des canaux ±1σ / ±2σ et de la comparaison 5/10/20 ans

## Tests

```bash
pytest -v
```
