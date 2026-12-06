@echo off
call .venv\Scripts\activate
python -m app.ingest
streamlit run app/dashboard.py
