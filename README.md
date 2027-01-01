# Namma AI News — Global AI Intelligence, Knowledge Bar & Triage Platform

> **Operated by:** **APNA ENTERPRISES** (APNA ENTERPRISES holds the Namma AI News company)  
> **Registered Address:** Hno: 50, 11th Main, 15th Cross, Shantinagar, Bengaluru Urban, 560030  
> **Business Contact:** +917905168944 | saurabhsingh4589@gmail.com  

A fast, single-service **FastAPI** web & Progressive Web App (PWA) that scans global AI news feeds and engineering blogs, summarizes complex developments in plain English with **Root Cause Analysis (RCA)**, **1–100 priority scoring**, **action playbooks**, and a **3-panel breaking tech comic** — powered by **Google Gemini** with Google Search grounding.

**Live Production App:** https://ai-intel-news.vercel.app

---

## Features

- **Global AI Intelligence Feed (`/`)**
  - Aggregates headlines concurrently from GDELT 2.0, Google News multi-topic feeds, and 20+ curated AI/tech RSS sources (TechCrunch, The Verge, MIT Tech Review, OpenAI, Google DeepMind, Hugging Face, arXiv, Hacker News, and more).
  - Classifies events into **Risks & Issues** (`bad`) and **Wins & Updates** (`good`), ranks each `1–100`, explains the plain-English root cause, and provides step-by-step action playbooks.
  - Generates a **3-panel Breaking Tech Comic** for the #1 story and a **Trending Words, Tech & Jargon** buzz grid.
  - Automatic graceful fallback to live headlines if Gemini API quota is unavailable.
- **AI Tech Knowledge Bar (`/knowledge`)**
  - Dynamically fetches and summarizes **20+ articles** from curated engineering, AI, and product publications (ByteByteGo, Aakash Gupta Product Growth, The AI Edge, Engineering Leadership, Substack, PRSIndia, Adloggs, and top AI feeds).
  - Written for everyday readers with **Simple Summary**, **Why It's Needed**, **What Problem / Change It Solves**, **Key Takeaways**, **Why It Matters**, and **5+ `#hashtags`** per article.
  - Live search, topic filter chips, and zero-cache **Refresh 20 Articles** (`POST /api/knowledge/refresh`).
- **Pillowfort Arcade (`/pillowfort`)**
  - Embed and play Google Labs Pillowfort AI games directly inside the app via a share URL or `PILLOWFORT_URL` environment variable.
- **Google Sign-In & Persistent Sessions**
  - Full Google OAuth 2.0 redirect sign-in (`response_type=id_token`) accessible from the slide-over side panel.
  - Gates `/` , `/knowledge`, and `/pillowfort` behind sign-in and persists login state across reloads, tabs, and installed PWA sessions until explicit sign-out.
- **Side Panel & PWA Experience**
  - Keeps the main view focused on data while moving Account, **FX toggle** (Web Audio API sound effects + visual micro-animations), **Install App** (native PWA prompt + platform-specific install guide), **Operational Triage Guide**, **Embed snippet**, **AI Tech Knowledge Bar**, **Pillowfort Arcade**, **Admin Audit**, and **How It Works** into a slide-over drawer.
  - Responsive layout optimized for both desktop webpage mode and standalone mobile/desktop PWA app mode.
- **Admin Audit Dashboard (`/admin`)**
  - Protected by a server-side secret (`ADMIN_PASSCODE`, verified with constant-time `hmac.compare_digest`).
  - Tracks unique signed-in email addresses, visit counts, first/latest visit timestamps, last IP, page views, API calls, recent audit events, and supports **CSV export**.

---

## Tech Stack

- **Backend:** Python, FastAPI, Pydantic, `httpx`, `feedparser`, `google-genai`
- **Frontend:** Vanilla HTML/CSS/JS, PWA (`manifest.json` + `sw.js`), Web Audio API
- **Deployment:** Vercel (`vercel.json` with `@vercel/python`) or Docker (`Dockerfile`)

---

## Environment Variables

Create a local `.env` file (ignored by git) or configure these in your Vercel Project Settings:

| Variable | Required | Description |
| --- | --- | --- |
| `GOOGLE_CLIENT_ID` | Yes (for Google Sign-In) | Google OAuth 2.0 Web Client ID (`*.apps.googleusercontent.com`). Add `https://<your-domain>/` to Authorized Redirect URIs. |
| `ADMIN_PASSCODE` | Yes (for `/admin`) | Passcode required to unlock the `/admin` audit dashboard (store as a Secret). |
| `GEMINI_API_KEY` | Optional* | Google Gemini API key. If omitted, falls back to Vertex AI ADC (`GOOGLE_CLOUD_PROJECT` + `VERTEX_AI_LOCATION`). |
| `GOOGLE_CLOUD_PROJECT` | Optional | GCP project ID when using Vertex AI. |
| `VERTEX_AI_LOCATION` | Optional | Vertex AI region (default: `global`). |
| `PILLOWFORT_URL` | Optional | Default Google Labs Pillowfort game share URL for `/pillowfort`. |

---

## Local Development

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Run locally
uvicorn app:app --reload --port 8000
```

Open http://localhost:8000 in your browser.

---

## Deployment (Vercel)

```bash
vercel --prod --yes
```

All routes are handled by `app.py` via `vercel.json`.

---

## API Endpoints

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/` | Main AI News dashboard (PWA) |
| `GET` | `/knowledge` | AI Tech Knowledge Bar (20+ plain-English summaries) |
| `GET` | `/pillowfort` | Pillowfort Arcade embed view |
| `GET` | `/admin` | Passcode-protected Admin Audit dashboard |
| `GET` | `/api/intel` | Cached prioritized AI intelligence report |
| `POST` | `/api/refresh` | Force-refresh AI intelligence report |
| `GET` | `/api/knowledge` | Cached AI Tech Knowledge Bar report |
| `POST` | `/api/knowledge/refresh` | Force-refresh 20+ Knowledge Bar articles (`no-store`) |
| `POST` | `/api/audit/visit` | Record page view / signed-in email visit |
| `POST` | `/api/admin/audit` | Fetch audit metrics & email log (passcode required) |
| `GET` | `/health` | Health check (`{"status": "ok"}`) |
