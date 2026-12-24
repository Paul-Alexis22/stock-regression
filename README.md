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
│   └── market_data.py   # Client Yahoo Finance (yfinance) + cache mémoire TTL
├── frontend/
│   ├── index.html       # Interface HTML5 sémantique
│   ├── css/styles.css   # Design system responsive (clair/sombre)
│   └── js/
│       ├── chart.js     # Graphique Canvas HiDPI (bleu/rouge Hiboo, log & linéaire)
│       └── app.js       # Contrôleur UI, autocomplétion et diagnostics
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
- `GET /api/stocks/popular` — Valeurs populaires (dont L'Oréal `OR.PA`, Air Liquide `AI.PA`, Dassault Aviation `AM.PA`, OPmobility `OPM.PA`…)
- `GET /api/stocks/search?q=loreal` — Autocomplétion de tickers
- `GET /api/stocks/{symbol}/regression?horizon=20y&price_type=adj_close&mode=log&interval=1wk` — Calcul complet de la droite de régression, des canaux $\pm 1\sigma$ / $\pm 2\sigma$, de la stabilité 10A/20A et du tableau multi-horizons (supporte aussi `horizon=custom&start_date=YYYY-MM-DD&end_date=YYYY-MM-DD`)

## Tests

```bash
pytest -v
```
