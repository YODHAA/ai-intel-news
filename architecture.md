# Namma AI News — System Architecture

> **Product:** Namma AI News  
> **Parent Company:** APNA ENTERPRISES (holds the Namma AI News company)  
> **Registered Address:** Hno: 50, 11th Main, 15th Cross, Shantinagar, Bengaluru Urban, 560030  
> **Contact:** +917905168944 | saurabhsingh4589@gmail.com  
> **Live URL:** https://ai-intel-news.vercel.app  

---

## 1. High-Level Architecture

Namma AI News is designed as a **single-function Python FastAPI application** (`app.py`) paired with **Vercel static CDN asset hosting** (`games/**`) so the entire platform stays well within Vercel's Hobby plan limits (1 Serverless Function) while delivering low-latency web, PWA, AI intelligence, Knowledge Bar, Admin Audit, and Godot 4 WebAssembly gaming experiences.

```mermaid
flowchart TD
    User["User Browser / Installed PWA"] --> VercelEdge["Vercel Edge CDN & Router (vercel.json)"]

    VercelEdge -->|"/games/**"| StaticCDN["Vercel Static CDN\n(Prompt Decay & Tech Pulse Grid\nGodot 4 HTML5 + WASM + PCK)\nCOOP: same-origin | COEP: require-corp"]
    VercelEdge -->|"/(.*)"| FastAPI["FastAPI Serverless Function (app.py)"]

    FastAPI --> UI["Server-Rendered SPA/PWA Views\n/, /knowledge, /pillowfort, /admin"]
    FastAPI --> IntelAPI["AI News Intel Engine\n/api/intel & /api/refresh"]
    FastAPI --> KnowAPI["AI Tech Knowledge Bar\n/api/knowledge & /api/knowledge/refresh"]
    FastAPI --> AuditAPI["Admin Audit & Telemetry\n/api/audit/visit & /api/admin/audit"]

    IntelAPI --> NewsFeeds["GDELT 2.0 + Google News\n+ 20+ AI/Tech RSS Feeds"]
    IntelAPI --> Gemini["Google Gemini (google-genai)\n+ Google Search Grounding\n+ Graceful Fallback"]

    KnowAPI --> TechBlogs["ByteByteGo, Aakash Gupta, AI Edge,\nEng Leadership, Substack,\nPRSIndia, Adloggs + AI Feeds"]
    KnowAPI --> Gemini

    AuditAPI --> AuditStore["Instance Audit Store\n(/tmp/ai_news_audit.json + memory)"]
    User <-->|"OAuth 2.0 Redirect\n(response_type=id_token)"| GoogleOAuth["Google Identity OAuth 2.0"]
```

---

## 2. Routing & Isolation Architecture (`vercel.json` + `app.py`)

A key architectural decision was **strict header isolation** between the main news portal (`/`) and the Godot 4 WebAssembly games (`/pillowfort` and `/games/**`):

| Route | Handler | Isolation Headers | Reason |
| --- | --- | --- | --- |
| `/` | `app.py` (`index`) | None (`Cache-Control: no-cache`) | Allows Google Sign-In profile avatars (`lh3.googleusercontent.com`) and third-party resources to load without CORP blocks. |
| `/knowledge` | `app.py` (`knowledge_page`) | None (`s-maxage=60`) | Plain-English 20+ article summaries gated behind Google Sign-In. |
| `/pillowfort` | `app.py` (`pillowfort_page`) | `COOP: same-origin`, `COEP: require-corp` | Enables `crossOriginIsolated` + `SharedArrayBuffer` required by Godot 4 WebAssembly threads inside the embedded `<iframe>`. |
| `/games/**` | Vercel Static CDN (`@vercel/static`) | `COOP: same-origin`, `COEP: require-corp`, `CORP: same-origin`, `immutable` | Streams 32 MB `.wasm` and `.pck` bundles directly from Vercel's CDN without bloating the Python serverless function. |
| `/admin` | `app.py` (`admin_page`) | `Cache-Control: no-store` | Passcode-protected Admin Audit dashboard. |
| `/sw.js`, `/manifest.json`, `/icon.svg` | `app.py` | Public cache | PWA installability & offline shell (`ai-news-v2` bypasses `/games/`). |

---

## 3. Authentication, Content Gating & Session Persistence

```mermaid
sequenceDiagram
    participant U as User (Browser / PWA)
    participant A as Namma AI News (/)
    participant G as Google OAuth 2.0
    participant S as Audit API (/api/audit/visit)

    U->>A: Visits /
    A->>A: Check localStorage + 1-year cookie (ai_news_google_user_v1)
    alt Not Signed In
        A-->>U: Show Sign-In Gate (hide feed, block /api/intel)
        U->>G: Redirect to accounts.google.com/o/oauth2/v2/auth (response_type=id_token)
        G-->>A: Redirect back to /#id_token=<JWT>
        A->>A: Decode JWT (name, email, picture) & persist to localStorage + cookie
        A->>S: POST /api/audit/visit (event: google_signin)
    end
    A-->>U: Unlock /, /knowledge, /pillowfort until explicit Sign out
```

- **No Client Secret Required:** Uses OpenID Connect implicit redirect (`response_type=id_token`) with `GOOGLE_CLIENT_ID` only.
- **Dual Persistence:** Stores the signed-in profile in both `localStorage` and a 1-year `SameSite=Lax` cookie so installed PWA sessions stay logged in across reloads and app restarts until the user explicitly clicks **Sign out**.
- **Zero-Leak Admin Auth:** `/api/admin/audit` verifies the submitted passcode against `os.environ["ADMIN_PASSCODE"]` (stored as a Vercel Production Secret) using constant-time `hmac.compare_digest`.

---

## 4. Data Pipelines

### 4.1 Global AI Intelligence (`/api/intel`, `/api/refresh`)
1. Concurrently fetches headlines via `asyncio.gather` + `httpx` from GDELT 2.0, 8 Google News multi-topic RSS feeds, and 20 direct AI/tech RSS feeds.
2. Deduplicates by normalized title and counts unique source domains.
3. Calls **Gemini (`gemini-3.5-flash-lite`)** with Google Search grounding to return structured JSON:
   - Top 15 prioritized items (`bad` / `good`, `1–100` weightage, plain-English summary, root cause analysis, 3–4 playbook steps).
   - 8 **Trending Words, Tech & Jargon** cards with world sentiment.
   - 3-panel **Breaking Tech Comic** for the #1 story.
4. Falls back automatically to `_build_fallback_report()` if Gemini quota or network fails.

### 4.2 AI Tech Knowledge Bar (`/api/knowledge`, `/api/knowledge/refresh`)
1. Concurrently fetches RSS feeds and seed URLs from ByteByteGo, Aakash Gupta (Product Growth), The AI Edge, Engineering Leadership, Substack, PRSIndia Blog, and Adloggs Blog.
2. Automatically supplements from top AI RSS feeds if fewer than 20 unique articles are found, guaranteeing **at least 20 articles** every time.
3. Summarizes each article in everyday plain English:
   - **Simple Summary**, **Why It's Needed**, **What Problem / Change It Solves**, **Key Takeaways**, **Why It Matters**, and **5+ `#hashtags`** (enforced by `_ensure_hashtags()`).
4. **Refresh 20 Articles** calls `POST /api/knowledge/refresh?t=<timestamp>` with `cache: 'no-store'` and `Cache-Control: no-store`.

---

## 5. Frontend & PWA UX Architecture

- **Data-First Main View:** Header contains only data filters (`All`, `Risks & Issues`, `Wins & Updates`), `Refresh`, and a single `☰ Menu` / user-avatar button.
- **Slide-Over Side Panel (`#authDrawer`):** Houses all non-data features:
  - Account (Google Sign-In / Profile / Sign out)
  - `✨ FX: On / Off` (Web Audio API synthesized sound effects + CSS micro-animations)
  - `📲 Install App` (native `beforeinstallprompt` + platform-specific fallback guide)
  - `📚 AI Tech Knowledge Bar` (`/knowledge`)
  - `🎮 Pillowfort Arcade` (`/pillowfort`)
  - `📖 Operational Triage Guide`
  - `🔗 Copy Embed Code`
  - `🛡️ Admin Audit` (`/admin`)
  - 4-step **How It Works** & **APNA ENTERPRISES** business details.
- **Responsive Webpage & App Modes:** Overflow-safe flex/grid cards (`flex-wrap: wrap`, `min-width: 0`, `overflow-wrap: anywhere`) for desktop browsers, mobile viewports (`<= 640px`), and standalone PWA windows (`display-mode: standalone`).

---

## 6. Repository Structure

```text
ai-intel-news/
├── app.py                  # FastAPI backend, AI pipelines, audit API, and HTML/CSS/JS views
├── vercel.json             # Vercel static CDN routing (/games/** + COOP/COEP) & Python build
├── requirements.txt        # Python dependencies (fastapi, httpx, feedparser, google-genai, etc.)
├── Dockerfile              # Optional containerized deployment
├── games/
│   ├── Prompt-Decay/html_folder/       # Godot 4 Web export (HTML, JS, WASM, PCK)
│   └── Tech-Pulse-Grid/html_folder/    # Godot 4 Web export (HTML, JS, WASM, PCK)
├── README.md               # Project overview, setup, and API reference
├── prompt.md               # Chronological specification of all prompts
├── architecture.md         # This system architecture document
├── .gitignore              # Ignores .env*, .vercel, __pycache__, .DS_Store, .venv/
└── .env                    # Local-only environment variables (gitignored, never committed)
```
