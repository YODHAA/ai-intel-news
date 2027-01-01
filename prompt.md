# Namma AI News — Master Product & Engineering Prompt Specification

> **Product:** Namma AI News  
> **Parent Company:** APNA ENTERPRISES (holds the Namma AI News company)  
> **Registered Address:** Hno: 50, 11th Main, 15th Cross, Shantinagar, Bengaluru Urban, 560030  
> **Contact:** +917905168944 | saurabhsingh4589@gmail.com  

This document captures the complete, end-to-end engineering specification reconstructed from every prompt given from initial creation through the current production release.

---

## 1. Core Application Architecture (Initial Foundation)

Build a single-file Python **FastAPI** web application (`app.py`) deployable to **Vercel** (`vercel.json` using `@vercel/python`) and **Docker** (`Dockerfile`):

- **Global AI News Aggregation:** Concurrently fetch live headlines from GDELT 2.0, multi-topic Google News RSS feeds, and 20+ curated AI/tech RSS feeds (TechCrunch AI, The Verge AI, MIT Tech Review, Wired AI, Ars Technica, VentureBeat, OpenAI, Google DeepMind, Google AI Blog, Hugging Face, NVIDIA, Microsoft AI, AWS ML, arXiv, Hacker News, BleepingComputer, The Hacker News, Reuters Tech).
- **Gemini AI Intelligence & RCA Engine:** Use Google Gemini (`google-genai`) with Google Search grounding (and automatic live-headline fallback when API quota is unavailable) to generate:
  - Top 15 prioritized global AI events classified as **Risks & Issues** (`bad`) or **Wins & Updates** (`good`).
  - **1–100 priority weightage** with reasoning and visual progress meters.
  - Plain-English **Simple Summary**, **Root Cause Analysis (Why It Happened)**, and **3–4 Action Playbook Steps**.
  - **3-Panel Breaking Tech Comic** for the #1 story.
  - **Trending Words, Tech Names & Jargon** buzz grid with global sentiment.
- **PWA Support:** Serve `/manifest.json`, `/sw.js`, and `/icon.svg` for offline caching and installability.

---

## 2. FX & App Install Options

- **FX Toggle (`✨ FX: On` / `🔇 FX: Off`):**
  - Persist preference in `localStorage`.
  - Synthesize subtle UI sound effects via Web Audio API (button clicks, filter switches, comic panel SFX pop, refresh chime) with zero external audio files.
  - Toggle visual micro-effects (card/panel hover lift, entrance animations, comic SFX pop).
- **Always-Accessible Install App Option (`📲 Install App`):**
  - Trigger the native browser `beforeinstallprompt` when available.
  - Display `✅ Installed` when running in standalone PWA mode.
  - On browsers without `beforeinstallprompt` (iOS Safari, macOS Safari, Firefox), display an inline install guide with platform-specific steps.

---

## 3. Google Sign-In Side Panel, OAuth Redirect & Content Gating

- **Google OAuth 2.0 Redirect Flow:**
  - Redirect users directly to `https://accounts.google.com/o/oauth2/v2/auth` (`response_type=id_token`, `scope=openid email profile`, `prompt=select_account`) using `GOOGLE_CLIENT_ID` from environment variables (or a fallback input in the panel).
  - Decode the returned `#id_token` JWT payload (`name`, `email`, `picture`), clean the URL hash, and update the UI.
- **Strict Content Gating:**
  - Hide all news, Knowledge Bar, and Pillowfort content until the user is signed in with Google; display a clean **Sign in required** gate instead and block data API fetches while signed out.
- **Persistent Login State:**
  - Maintain login state across page reloads, new tabs, and installed PWA launches using both `localStorage` and a 1-year `SameSite=Lax` cookie until the user explicitly clicks **Sign out**.
- **Clean Data-First Layout + Side Panel:**
  - Keep the main header focused strictly on data controls (`All`, `Risks & Issues`, `Wins & Updates`, `Refresh`) and a single `☰ Menu` / user-avatar button.
  - Move all non-data controls into the right-hand slide-over side panel: Account (Sign in / Sign out), FX toggle, Install App, Operational Triage Guide, Copy Embed Code, AI Tech Knowledge Bar link, Pillowfort Arcade link, Admin Audit link, and the 4-step How It Works overview.

---

## 4. Admin Audit Dashboard (`/admin`)

- **Security:** Protect `/admin` and `POST /api/admin/audit` with a server-side secret (`ADMIN_PASSCODE` stored in Vercel Production Secrets, verified via `hmac.compare_digest`). Never hardcode, commit, or display the passcode anywhere in code, docs, or UI.
- **Audit Tracking (`POST /api/audit/visit`):**
  - Track each unique signed-in email ID, display name, total visit count, first visit timestamp, latest visit timestamp, and last IP address.
  - Track operational metrics: unique email count, signed-in visits, total page views, Intel API calls, manual refreshes, sources scanned, instance start time, and a rolling 50-event audit log.
  - Include live email/name search and **Export CSV** for audit compliance.

---

## 5. Responsive UI for Webpage & Installed App Modes

- Prevent horizontal overflow on desktop webpage mode, mobile viewports (`<= 640px`), and standalone PWA app mode (`display-mode: standalone`).
- Wrap card headers cleanly with `min-width: 0` on title containers, `overflow-wrap: anywhere` on cards/badges, and full-width stacked priority meters on narrow screens so High Priority badges never overflow their containers.

---

## 6. AI Tech Knowledge Bar (`/knowledge`)

- **Side Panel Link & Gated Page:** Link `📚 AI Tech Knowledge Bar` from the side panel, gated behind the same persistent Google Sign-In check.
- **Dynamic Multi-Source Aggregation (Guaranteed 20+ Articles):**
  - Fetch live RSS feeds and seed posts from ByteByteGo, Aakash Gupta (Product Growth), The AI Edge, Engineering Leadership, Substack, PRSIndia Blog, and Adloggs Blog, supplementing from top AI/tech feeds whenever needed so **at least 20 articles** are always returned.
  - Clicking **🔄 Refresh 20 Articles** (`POST /api/knowledge/refresh`) always fetches a fresh live batch with `Cache-Control: no-store`.
- **Common-Man Plain-English Format (Text-Only, No Card Images):**
  - **💡 Simple Summary (In Plain English)**
  - **❓ Why It's Needed (Where the Need Comes From)**
  - **🛠️ What Problem / Change It Solves**
  - **✅ Key Takeaways**
  - **🎯 Why It Matters to Everyday People**
  - **5+ `#hashtags`** displayed at the bottom of every article card.
  - Include live search, topic filter chips, and direct links to original articles.

---

## 7. Pillowfort Arcade Integration (`/pillowfort` & Self-Hosted Godot Web Games)

- Add a `🎮 Pillowfort Arcade` link in the side panel (positioned directly after `📚 AI Tech Knowledge Bar` and before `📖 Operational Triage Guide` and `🔗 Copy Embed Code`).
- Export two Google Labs Pillowfort games (**Prompt Decay** and **Tech Pulse Grid**) via Godot Engine 4 to Web (HTML5) under `games/Prompt-Decay/html_folder/` and `games/Tech-Pulse-Grid/html_folder/`.
- Serve `games/**` as static CDN assets in `vercel.json` (and via FastAPI `FileResponse` locally) with Godot 4's required cross-origin isolation headers (`Cross-Origin-Opener-Policy: same-origin`, `Cross-Origin-Embedder-Policy: require-corp`, `Cross-Origin-Resource-Policy: same-origin`).
- Embed both games inside `/pillowfort` with one-click switcher cards (**Play in Frame** + **Full Tab ↗**), custom URL loading, full-bleed mobile/PWA styling, and a Fullscreen + Landscape orientation mode.
- Keep `COOP`/`COEP` strictly isolated to `/pillowfort` and `/games/*` (never on `/`) so Google Sign-In profile avatars (`lh3.googleusercontent.com`) load cleanly on the main page without CORP blocks, and configure `sw.js` (`ai-news-v2`) to bypass `/games/`.

---

## 8. Branding, Legal/Business Footer & Repository Hygiene

- Rebrand the application across all pages, manifest, and documentation to **Namma AI News** by **APNA ENTERPRISES**.
- Display the registered business details (company name, physical address, contact phone, and business email) clearly in the app footer and side panel.
- Maintain a local gitignored `.env` template, sync secrets securely to Vercel Production, and push clean commits (zero keys or secrets) to `https://github.com/YODHAA/ai-intel-news` along with a professional `README.md` and `prompt.md`.
- Keep all prompts and architectural decisions logged in `prompt.md` (with zero secrets or passcodes).
