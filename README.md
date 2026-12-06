# NSE AI Stock Analyzer — Phase 1

A research prototype containing:
- NSE historical price ingestion through Yahoo Finance's `.NS` symbols
- PostgreSQL
- RSI, MACD and EMA features
- XGBoost classifier
- Out-of-sample backtesting
- Streamlit dashboard

## Prerequisites

Install:
- Python 3.11+
- Docker Desktop

## 1. Start PostgreSQL

```bash
docker compose up -d
```

## 2. Create Python environment

Windows PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
```

Windows CMD:

```cmd
python -m venv .venv
.venv\Scripts\activate
```

Linux/macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

## 3. Install dependencies

```bash
pip install -r requirements.txt
```

## 4. Configure environment

Copy `.env.example` to `.env`.

The default values already match `docker-compose.yml`.

## 5. Ingest data

Default basket:

```bash
python -m app.ingest
```

Single stock:

```bash
python -m app.ingest RELIANCE
```

## 6. Launch dashboard

```bash
streamlit run app/dashboard.py
```

## Model target

The Phase-1 model predicts whether the next trading day's close is higher
than today's close.

Features:
- 1-day return
- 5-day return
- 20-day return
- price/EMA20
- price/EMA50
- price/EMA200
- RSI(14)
- MACD
- MACD signal
- MACD histogram
- volume ratio

## Backtest

The test set is chronologically after the training set.

The simple strategy goes long when the predicted probability is >= 55%.
A 0.10% transaction-cost assumption is included on position changes.

## Limitations

This is not a production trading system.

It does not yet include:
- fundamentals
- news/sentiment
- sector strength
- market regime
- walk-forward retraining
- sophisticated slippage
- portfolio risk management
- broker execution

Use paper trading and additional validation before considering live capital.
