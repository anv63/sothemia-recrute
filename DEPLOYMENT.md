# Deployment

SothemIA is a single Streamlit application (`app.py`) with an optional Flask API (`ats_api.py`). Chrome and chromedriver are no longer required.

## Local

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
sudo apt-get install -y poppler-utils tesseract-ocr tesseract-ocr-eng tesseract-ocr-fra
.venv/bin/python -m streamlit run app.py --server.address 127.0.0.1 --server.port 8501
```

Without Supabase secrets the app uses a local SQLite database (`resume_data.db`, or `SOTHEMA_DB_PATH`).

## Docker

```bash
docker build -t sothemia .
docker run --rm -p 8501:8501 --env-file ./secrets.env sothemia
```

The image is based on `python:3.12-slim`, installs Tesseract (eng, fra) and Poppler, and runs as a non-root user. Put it behind an HTTPS reverse proxy; never expose port 8501 directly to the internet. SQLite data inside the container is lost on restart, so use Supabase (or mount a volume) for anything persistent.

## Streamlit Community Cloud + Supabase

Follow the "Host the proof of concept" section of `README.md`: apply the migrations in `supabase/migrations/` in order (001 → 004), then add the `[supabase]` and optional `[groq]` secrets. `packages.txt` installs Poppler and Tesseract.

## Configuration

| Variable / secret | Purpose |
|---|---|
| `[supabase] url`, `service_role_key`, `storage_bucket` (or `SOTHEMA_SUPABASE_*`) | Hosted storage. Server-only. |
| `GROQ_API_KEY`, `GROQ_MODEL`, `GROQ_BASE_URL` (or `[groq]`) | SothemIA chat assistant (optional). The same key enables French/English voice dictation and interview analysis with Whisper (`GROQ_STT_MODEL`, default `whisper-large-v3-turbo`); browsers only allow the microphone over HTTPS. Interview recordings are converted and split with ffmpeg (installed by `packages.txt` and the Dockerfile); Groq's free tier limits the audio duration transcribed per hour. |
| `OPENAI_API_KEY`, `OPENAI_MODEL`, `OPENAI_BASE_URL` (or `OPENROUTER_API_KEY`, `OPENROUTER_MODEL`, `OPENROUTER_BASE_URL`) | Optional CV profile extraction through OpenAI or an OpenAI-compatible endpoint such as OpenRouter/Laguna. |
| `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` | Optional fallback CV profile extraction with Claude. |
| `GOOGLE_API_KEY`, `GOOGLE_MODEL` | Optional fallback CV profile extraction with Gemini. |
| `NACE_API_KEY`, `NACE_BASE_URL` (or `[nace] api_key`, `base_url`) | Optional Nace Document Parse OCR/layout provider. When configured, uploaded CVs are parsed by Nace first; local extraction remains the fallback. |
| `SOTHEMA_INGEST_API_TOKEN` | Bearer token for `ats_api.py`. |
| `HOST`, `PORT` | Bind address of `ats_api.py` when run directly (defaults to `127.0.0.1:5000`). |

## After deploying

1. Create the first administrator from the login page, then invite users from **Paramètres → Utilisateurs et rôles**.
2. Check **Paramètres → Base de données**: storage healthy, OCR engines available.
3. Test with synthetic CVs before any real applicant data.
