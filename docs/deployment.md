# Deployment & Configuration Guide

## 1. Environment Variables

All settings are loaded in [`relay/config.py`](../relay/config.py) from `.env` (locally) or environment variables (Docker / cloud):

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `GROQ_API_KEY` | One of Groq/Gemini | — | Groq API key |
| `GEMINI_API_KEY` | One of Groq/Gemini | — | Google Gemini API key (`GOOGLE_API_KEY` also accepted) |
| `RELAY_PROVIDER` | No | `auto` | `groq`, `gemini`, or `auto` |
| `GROQ_MODEL` | No | `openai/gpt-oss-120b` | Groq model ID |
| `GEMINI_MODEL` | No | `gemini-3.5-flash-lite` | Gemini model ID |
| `RELAY_REFUND_CAP` | No | `50.0` | Automated refund ceiling in USD |
| `RELAY_MAX_STEPS` | No | `8` | Hard step limit before automatic escalation |

---

## 2. Local Setup

```bash
git clone https://github.com/Susil-commits/Relay-autonomous-support-operations-agent.git
cd Relay-autonomous-support-operations-agent
python -m venv .venv
.venv/Scripts/activate        # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # Add your GROQ_API_KEY or GEMINI_API_KEY
python -m pytest -v           # Offline unit & guardrail tests (no API key needed)
streamlit run app.py
```

---

## 3. Docker (One-Command Run)

```bash
docker build -t relay-agent .
docker run --rm -p 8501:8501 --env-file .env relay-agent
```

---

## 4. Streamlit Community Cloud (Free Hosting)

1. Go to `share.streamlit.io` and click **New app**.
2. Select repository `Susil-commits/Relay-autonomous-support-operations-agent`, branch `main`, main file `app.py`.
3. Under **Advanced settings**:
   - Set **Python version** to `3.11`.
   - Add **Secrets** in TOML format (keep double quotes around all values):
     ```toml
     RELAY_PROVIDER = "groq"
     GROQ_API_KEY = "gsk_..."
     GROQ_MODEL = "openai/gpt-oss-120b"
     RELAY_REFUND_CAP = "50.0"
     RELAY_MAX_STEPS = "8"
     ```
4. Click **Deploy**. Pushes to `main` automatically redeploy the app.
