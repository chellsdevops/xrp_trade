#!/usr/bin/env bash
set -e
source .venv/bin/activate
python -m app.ingest
streamlit run app/dashboard.py
