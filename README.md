# Market Indicators — Price-to-Book (P/B) Tracker

A lightweight web application built with **vanilla HTML, CSS, and JavaScript** on the frontend and a **zero-dependency, provider-agnostic Python** backend designed for **Vercel**.

## Features

- **Tabbed menu navigation**: Starts on **Indicators**, includes **Valuation** (Penman *Accounting for Value*, Chapter 3), plus **Overview** and **Watchlist** placeholder tabs ready to expand.
- **S&P 500 default graph**: Every initial page load or browser reload opens with the historical S&P 500 P/B ratio (10Y default, with 5Y / 10Y / 15Y toggles).
- **Searchable equity lookup**: Search any US SEC-reporting public equity by ticker or company name; selecting one replaces the chart with that company's ~10+ year split-adjusted historical P/B ratio.
- **Penman Chapter 3 Market Price Challenge (`Valuation` tab)**: Pulls 3 years of historical BPS, EPS & DPS (SEC EDGAR + Yahoo Finance) and 2-year forward consensus EPS & DPS (Nasdaq analyst estimates + Yahoo dividends) to compute No-Growth Value ($V_0^{NG}$), Value of Speculative Growth ($P_0 - V_0^{NG}$), implied residual-earnings growth rate ($g$), an editable pro forma table, and a required-return ($r$) sensitivity table.
- **100% free, zero-API-key default provider (`sec_yahoo`)**:
  - S&P 500 historical P/B: live Yahoo Finance `^GSPC` weekly prices paired with S&P Dow Jones historical book value per share and live BlackRock iShares Core S&P 500 (`IVV`) P/B calibration (with Multpl fallback)
  - Equity search & 10–15Y balance sheet book value: SEC EDGAR (`company_tickers.json` + XBRL `companyfacts`)
  - Weekly market prices & split adjustments: Yahoo Finance chart API
- **Provider-agnostic architecture**: Swap or add providers in `api/_providers/` without changing the frontend or API contract.

## Project Structure

```text
├── public/                 # Vanilla HTML, CSS, JS frontend (served statically by Vercel)
│   ├── index.html
│   ├── styles.css
│   ├── chart.js            # Zero-dependency interactive SVG chart
│   ├── app.js              # Menu tabs & Indicators P/B controller
│   └── valuation.js        # Penman Chapter 3 valuation tab controller
├── api/                    # Vercel Python serverless functions
│   ├── pb.py               # GET /api/pb?symbol=SP500&years=10
│   ├── search.py           # GET /api/search?q=apple
│   ├── valuation.py        # GET /api/valuation?symbol=AAPL&r=0.10
│   └── _providers/         # Pluggable data providers (ignored as routes by Vercel)
│       ├── __init__.py     # Registry & PB_PROVIDER factory
│       ├── base.py         # PBProvider abstract contract & models
│       ├── penman.py       # Pure Penman Chapter 3 residual earnings engine
│       ├── sec_yahoo.py    # Default free provider (no API key required)
│       └── fmp.py          # Optional FMP free-tier provider example
├── scripts/
│   ├── setup.sh            # Portable local runtime + venv bootstrap (uv + Python 3.12)
│   └── dev.sh              # Local dev server launcher
├── dev_server.py           # Mirrors Vercel's public/ + /api/* routing locally
├── tests/                  # Automated unit tests (unittest)
├── .python-version         # Pinned Python version (3.12)
├── pyproject.toml
├── requirements.txt
└── vercel.json
```

## Portable Local Setup (Including Python Itself)

You can clone this repository onto any Linux/macOS machine and bootstrap a completely self-contained Python 3.12 interpreter and virtual environment inside `.tools/` and `.venv/`:

```bash
./scripts/setup.sh
./scripts/dev.sh
```

Then open [http://127.0.0.1:8000](http://127.0.0.1:8000).

### How This Works with Vercel

- `.tools/` and `.venv/` are in `.gitignore`, so **never** committed to GitHub or uploaded to Vercel.
- On deployment, Vercel automatically provisions its own managed Linux Python runtime using `.python-version` and `requirements.txt`, deploys `public/` to its Edge CDN, and builds `api/pb.py` and `api/search.py` as serverless functions.
- Result: identical portable setup on any laptop, and zero-friction deploys on Vercel.

## Deploying to Vercel

1. Push this repository to GitHub.
2. In Vercel, click **Add New Project** and import your GitHub repo.
3. Leave the Framework Preset as **Other** — `vercel.json` configures `outputDirectory: "public"` and Python functions automatically.
4. *(Optional)* Set `SEC_USER_AGENT` in Vercel Environment Variables (e.g., `MyPBApp/1.0 (you@example.com)`) per SEC EDGAR fair-access guidelines.

## Switching or Adding a Data Provider

1. Create a new file in `api/_providers/` subclassing `PBProvider` (`search`, `get_sp500_pb`, `get_equity_pb`).
2. Register it in `PROVIDERS` inside `api/_providers/__init__.py`.
3. Set `PB_PROVIDER=<your_provider_name>` in `.env` (locally) or Vercel Environment Variables (production).

An optional Financial Modeling Prep adapter (`fmp`) is already included as a reference (`PB_PROVIDER=fmp`, `FMP_API_KEY=...`).

## Running Tests

```bash
.venv/bin/python -m unittest discover -s tests -v
```
