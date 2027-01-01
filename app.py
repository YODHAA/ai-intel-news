import asyncio
import hmac
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from urllib.parse import quote_plus, urlparse

import feedparser
import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

app = FastAPI(title="Namma AI News")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

RSS_FEEDS = [
    ("TechCrunch AI", "https://techcrunch.com/category/artificial-intelligence/feed/"),
    ("The Verge AI", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml"),
    ("MIT Tech Review", "https://www.technologyreview.com/topic/artificial-intelligence/feed"),
    ("Wired AI", "https://www.wired.com/feed/tag/ai/latest/rss"),
    ("Ars Technica AI", "https://feeds.arstechnica.com/arstechnica/technology-lab"),
    ("VentureBeat AI", "https://venturebeat.com/category/ai/feed/"),
    ("OpenAI News", "https://openai.com/news/rss.xml"),
    ("Google DeepMind", "https://deepmind.google/blog/rss.xml"),
    ("Google AI Blog", "https://blog.google/technology/ai/rss/"),
    ("Hugging Face Blog", "https://huggingface.co/blog/feed.xml"),
    ("NVIDIA Blog", "https://blogs.nvidia.com/feed/"),
    ("Microsoft AI Blog", "https://blogs.microsoft.com/ai/feed/"),
    ("AWS ML Blog", "https://aws.amazon.com/blogs/machine-learning/feed/"),
    ("arXiv cs.AI", "https://rss.arxiv.org/rss/cs.AI"),
    ("arXiv cs.LG", "https://rss.arxiv.org/rss/cs.LG"),
    ("arXiv cs.CL", "https://rss.arxiv.org/rss/cs.CL"),
    ("Hacker News AI", "https://hnrss.org/newest?q=AI+OR+LLM+OR+OpenAI+OR+Anthropic+OR+Gemini"),
    ("BleepingComputer", "https://www.bleepingcomputer.com/feed/"),
    ("The Hacker News", "https://feeds.feedburner.com/TheHackersNews"),
    ("Reuters Tech", "https://www.reutersagency.com/feed/?best-topics=tech"),
]


GOOGLE_NEWS_TOPICS = [
    "artificial intelligence breakthrough OR release",
    "AI outage OR incident OR failure OR lawsuit",
    "AI security vulnerability OR breach OR jailbreak",
    "AI regulation OR policy OR safety governance",
    "AI chips NVIDIA GPU datacenter compute",
    "LLM OpenAI Anthropic Google DeepMind Meta AI",
    "AI agents open source model benchmark",
    "AI robotics autonomous enterprise funding",
]


class IntelItem(BaseModel):
    title: str = "Untitled AI Event"
    category: Literal["bad", "good"] = Field(
        default="good",
        description="'bad' for incidents, outages, vulnerabilities, failures; 'good' for breakthroughs, releases, positive milestones",
    )
    weightage: int = Field(default=50, ge=1, le=100, description="Priority weightage from 1 (low) to 100 (critical)")
    weightage_reason: str = Field(default="", description="Why this weightage score was assigned")
    short_summary: str = Field(default="", description="Concise 2-3 sentence summary")
    root_cause_analysis: str = Field(default="", description="Root cause analysis explaining why this bad event or good thing happened")
    playbook_steps: list[str] = Field(default_factory=list, description="3-4 concrete, actionable playbook steps to respond to or capitalize on this event")
    source: str = "Global News"
    url: str = ""


class TrendingTerm(BaseModel):
    term: str = ""
    type: Literal["word", "tech", "jargon"] = "jargon"
    plain_meaning: str = ""
    world_sentiment: Literal["hyped", "worried", "mixed"] = "mixed"
    public_commentary: str = ""


class ComicPanel(BaseModel):
    character: str = "Byte-Bot"
    avatar: str = "🤖"
    caption: str = ""
    dialogue: str = ""
    sound_effect: str = "WHOA!"


class ComicStrip(BaseModel):
    issue_title: str = "TODAY'S BIGGEST AI STORY!"
    panels: list[ComicPanel] = Field(default_factory=list)


class IntelReport(BaseModel):
    generated_at: str
    articles_scanned: int = 0
    unique_sources_scanned: int = 0
    comic_strip: ComicStrip | None = None
    trending_buzz: list[TrendingTerm] = Field(default_factory=list)
    items: list[IntelItem]


_cached_report: IntelReport | None = None
_cached_knowledge: "KnowledgeReport | None" = None
_AUDIT_FILE = Path("/tmp/ai_news_audit.json")

KNOWLEDGE_FEEDS = [
    ("ByteByteGo", "https://blog.bytebytego.com/feed"),
    ("Product Growth (Aakash Gupta)", "https://www.news.aakashg.com/feed"),
    ("The AI Edge", "https://aiedge.substack.com/feed"),
    ("Engineering Leadership", "https://newsletter.eng-leadership.com/feed"),
    ("PRSIndia Blog", "https://prsindia.in/blog/feed/"),
    ("PRSIndia", "https://prsindia.in/feed/"),
    ("Adloggs Blog", "https://adloggs.com/blog/feed/"),
    ("Adloggs", "https://adloggs.com/feed/"),
]

KNOWLEDGE_SEED_URLS = [
    ("Substack Featured", "https://substack.com/home/post/p-230765919"),
    ("ByteByteGo", "https://blog.bytebytego.com/p/how-uber-evaluates-a-million-agentic"),
    ("Engineering Leadership", "https://newsletter.eng-leadership.com/p/software-engineering-career-paths"),
    ("PRSIndia Blog", "https://prsindia.in/blog/start-minutes-grocery-delivery-mobile-app"),
    ("Adloggs Blog", "https://adloggs.com/blog/delivery-partners-for-business-deliver-orders-to-customers/"),
]


class KnowledgeArticle(BaseModel):
    title: str = "Untitled Article"
    source: str = "Tech Blog"
    url: str = ""
    image_url: str = ""
    topic: str = "AI & Tech"
    tldr: str = ""
    why_needed: str = ""
    what_it_solves: str = ""
    key_takeaways: list[str] = Field(default_factory=list)
    why_it_matters: str = ""
    hashtags: list[str] = Field(default_factory=list)


class KnowledgeReport(BaseModel):
    generated_at: str
    articles_scanned: int = 0
    sources_scanned: int = 0
    items: list[KnowledgeArticle] = Field(default_factory=list)
_SERVER_STARTED_AT = datetime.now(timezone.utc).isoformat()
_audit_state: dict | None = None


def _load_audit_state() -> dict:
    global _audit_state
    if _audit_state is not None:
        return _audit_state
    default_state = {
        "users": {},
        "metrics": {
            "total_page_views": 0,
            "total_signed_in_visits": 0,
            "total_api_intel_calls": 0,
            "total_refresh_calls": 0,
        },
        "recent_events": [],
    }
    try:
        if _AUDIT_FILE.exists():
            loaded = json.loads(_AUDIT_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                default_state.update(loaded)
    except Exception:
        pass
    _audit_state = default_state
    return _audit_state


def _save_audit_state(state: dict) -> None:
    try:
        _AUDIT_FILE.write_text(json.dumps(state), encoding="utf-8")
    except Exception:
        pass


def _client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for", "")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


class AuditVisitPayload(BaseModel):
    email: str = ""
    name: str = ""
    event: str = "visit"


class AdminAuthPayload(BaseModel):
    passcode: str = ""


def _extract_entry_image(entry) -> str:
    for media in entry.get("media_content", []) or []:
        url = media.get("url")
        if url and str(url).startswith("http"):
            return str(url)
    for thumb in entry.get("media_thumbnail", []) or []:
        url = thumb.get("url")
        if url and str(url).startswith("http"):
            return str(url)
    for enc in entry.get("enclosures", []) or []:
        url = enc.get("href") or enc.get("url")
        if url and str(url).startswith("http") and ("image" in str(enc.get("type", "")) or re.search(r"\.(png|jpe?g|webp|gif)(\?|$)", str(url), re.I)):
            return str(url)
    html_blob = entry.get("summary", "") or ""
    for c in entry.get("content", []) or []:
        html_blob += " " + (c.get("value") or "")
    m = re.search(r'<img[^>]+src=["\'](https?://[^"\']+)["\']', html_blob, re.I)
    return m.group(1) if m else ""


async def _fetch_single_feed(
    client: httpx.AsyncClient, source_name: str, feed_url: str, limit: int
) -> list[dict[str, str]]:
    try:
        resp = await client.get(feed_url)
        resp.raise_for_status()
        parsed = feedparser.parse(resp.text)
        return [
            {
                "source": source_name,
                "title": entry.get("title", "").strip(),
                "summary": entry.get("summary", "")[:220].strip(),
                "url": entry.get("link", ""),
                "image_url": _extract_entry_image(entry),
            }
            for entry in parsed.entries[:limit]
        ]
    except Exception:
        return []


async def _fetch_gdelt(client: httpx.AsyncClient) -> list[dict[str, str]]:
    """Fetch recent global AI articles from GDELT 2.0 (monitors thousands of worldwide outlets)."""
    url = (
        "https://api.gdeltproject.org/api/v2/doc/doc"
        "?query=(%22artificial%20intelligence%22%20OR%20%22LLM%22%20OR%20%22OpenAI%22%20OR%20%22Anthropic%22%20OR%20%22Gemini%22)%20sourcelang:eng"
        "&mode=artlist&maxrecords=150&sort=datedesc&format=json"
    )
    try:
        resp = await client.get(url)
        resp.raise_for_status()
        articles = resp.json().get("articles", [])
        return [
            {
                "source": a.get("domain", "GDELT"),
                "title": (a.get("title") or "").strip(),
                "summary": "",
                "url": a.get("url", ""),
            }
            for a in articles
            if a.get("title")
        ]
    except Exception:
        return []


async def fetch_rss_headlines(limit_per_feed: int = 4) -> tuple[list[dict[str, str]], int]:
    """Concurrently fetch AI headlines from GDELT, Google News multi-topic aggregators, and direct RSS feeds."""
    google_news_feeds = [
        (
            f"Google News ({topic.split()[0]})",
            f"https://news.google.com/rss/search?q={quote_plus(topic)}&hl=en-US&gl=US&ceid=US:en",
        )
        for topic in GOOGLE_NEWS_TOPICS
    ]
    async with httpx.AsyncClient(timeout=3.5, follow_redirects=True) as client:
        tasks = [
            _fetch_gdelt(client),
            *[_fetch_single_feed(client, name, url, limit_per_feed) for name, url in RSS_FEEDS],
            *[_fetch_single_feed(client, name, url, 20) for name, url in google_news_feeds],
        ]
        results = await asyncio.gather(*tasks)

    seen_titles: set[str] = set()
    unique_domains: set[str] = set()
    all_items: list[dict[str, str]] = []
    for sublist in results:
        for item in sublist:
            title_key = item["title"].lower()[:80]
            if not title_key or title_key in seen_titles:
                continue
            seen_titles.add(title_key)
            domain = urlparse(item.get("url", "")).netloc or item.get("source", "")
            if domain:
                unique_domains.add(domain.lower().removeprefix("www."))
            all_items.append(item)

    return all_items, len(unique_domains)


def _build_fallback_report(
    headlines: list[dict[str, str]], unique_sources: int
) -> IntelReport:
    """Build a live report directly from fetched global headlines when Gemini quota is exhausted."""
    bad_keywords = ("outage", "breach", "hack", "lawsuit", "vulnerability", "fail", "bug", "ban", "risk", "leak", "crash", "down")
    items: list[IntelItem] = []
    for idx, h in enumerate(headlines[:15]):
        title = h.get("title", "AI Update")
        is_bad = any(k in title.lower() for k in bad_keywords)
        score = max(45, 92 - idx * 3)
        items.append(
            IntelItem(
                title=title,
                category="bad" if is_bad else "good",
                weightage=score,
                weightage_reason="Ranked from live global AI feeds (Gemini API quota fallback mode).",
                short_summary=h.get("summary") or f"Breaking AI update reported by {h.get('source', 'Global News')}: {title}.",
                root_cause_analysis="Live headline mode active while Gemini API quota resets. Open the source link for full technical details.",
                playbook_steps=[
                    "Open the linked primary source to review full details.",
                    "Assess whether this impacts your current AI tools, models, or workflows.",
                    "Share key takeaways with your team or bookmark for follow-up.",
                ],
                source=h.get("source", "Global News"),
                url=h.get("url", ""),
            )
        )
    top_title = items[0].title if items else "AI World Moves Fast Today!"
    comic = ComicStrip(
        issue_title=top_title[:70],
        panels=[
            ComicPanel(
                character="Captain AI",
                avatar="🦸‍♀️",
                caption="THE BREAKING HEADLINE",
                dialogue=f"Hold everything! {top_title}",
                sound_effect="ZAP!",
            ),
            ComicPanel(
                character="Detective RCA",
                avatar="🕵️",
                caption="GLOBAL SIGNALS",
                dialogue=f"We just scanned {len(headlines)} live articles across {unique_sources} sources worldwide!",
                sound_effect="WHOA!",
            ),
            ComicPanel(
                character="Byte-Bot",
                avatar="🤖",
                caption="YOUR NEXT MOVE",
                dialogue="Tap the top stories below to stay ahead—full AI deep-dive resumes automatically when API quota refreshes!",
                sound_effect="BOOM!",
            ),
        ],
    )
    buzz = [
        TrendingTerm(term="Agentic AI", type="jargon", plain_meaning="AI that can plan and complete multi-step tasks on its own.", world_sentiment="hyped", public_commentary="Teams worldwide are testing AI agents for coding and workflows."),
        TrendingTerm(term="MCP", type="tech", plain_meaning="A universal plug-in standard that connects AI models to external tools.", world_sentiment="hyped", public_commentary="Developers love how it simplifies connecting AI to apps and databases."),
        TrendingTerm(term="AI Safety", type="word", plain_meaning="Rules and safeguards to keep AI systems reliable and secure.", world_sentiment="mixed", public_commentary="Global debate continues between fast innovation and strong guardrails."),
        TrendingTerm(term="Open Weights", type="jargon", plain_meaning="AI models whose trained parameters are publicly downloadable.", world_sentiment="hyped", public_commentary="Startups celebrate lower costs and local privacy."),
    ]
    return IntelReport(
        generated_at=datetime.now(timezone.utc).isoformat(),
        articles_scanned=len(headlines),
        unique_sources_scanned=unique_sources,
        comic_strip=comic,
        trending_buzz=buzz,
        items=items,
    )


async def generate_intel_report() -> IntelReport:
    """Use Gemini on Vertex AI with Google Search grounding + RSS headlines to produce prioritized RCA intel."""
    project_id = os.environ.get("GOOGLE_CLOUD_PROJECT", "antigravity-build-agent-2026")
    location = os.environ.get("VERTEX_AI_LOCATION", "global")

    headlines, unique_sources = await fetch_rss_headlines()
    headlines_text = "\n".join(
        f"- [{h['source']}] {h['title']} ({h['url']})"
        for h in headlines[:120]
    )

    prompt = f"""You are an AI Intelligence & Root Cause Analysis (RCA) Agent.
Analyze the latest AI news, incidents, outages, security issues, and breakthroughs using both Google Search for the very latest events today and the RSS headlines below.

RSS Headlines:
{headlines_text or "No RSS headlines fetched; rely on Google Search."}

Select the top 15 most important global AI events from across the world's leading grounded sources (mix of 'bad' events like outages, security vulnerabilities, regulatory crackdowns, or model failures, and 'good' events like major releases, research breakthroughs, or infrastructure milestones).
For each item:
1. Classify as 'bad' or 'good'.
2. Assign a priority weightage (1-100, where 90-100 is critical/industry-shifting, 70-89 is high impact, 40-69 is moderate, <40 is low).
3. Provide a short_summary (2-3 crisp sentences in simple, everyday plain English that a non-technical reader can easily understand—avoid heavy jargon).
4. Provide a root_cause_analysis explaining in plain English *why* this happened (the simple real-world reason behind it).
5. Provide playbook_steps: a list of 3-4 simple, practical steps anyone or any team can take right away to stay safe (if 'bad') or benefit (if 'good').
6. Sort items by weightage descending.
7. Also extract "trending_buzz": 8 trending AI words, tech names, or technical jargons that people around the world are currently talking about and commenting on. For each, give its "type" ("word", "tech", or "jargon"), a super simple "plain_meaning" for a non-technical person, "world_sentiment" ("hyped", "worried", or "mixed"), and "public_commentary" (1 short sentence on what people worldwide are saying about it).
8. Also create "comic_strip": turn the #1 highest-weightage breaking tech/AI news story into a fun, punchy 3-panel comic book strip for everyday readers! Include an exciting "issue_title" and 3 "panels" (Panel 1: The Breaking Moment, Panel 2: The Twist / Root Cause, Panel 3: The Takeaway / What's Next). Each panel has "character" (e.g. "Captain AI", "Detective RCA", "Byte-Bot"), "avatar" (a fun emoji like "🦸‍♀️", "🕵️", "🤖"), "caption" (short narrator box), "dialogue" (fun 1-sentence speech bubble), and "sound_effect" (e.g. "ZAP!", "WHOA!", "BOOM!", "EUREKA!").

Return ONLY valid JSON matching this schema:
{{
  "comic_strip": {{
    "issue_title": "...",
    "panels": [
      {{
        "character": "Captain AI",
        "avatar": "🦸‍♀️",
        "caption": "...",
        "dialogue": "...",
        "sound_effect": "ZAP!"
      }}
    ]
  }},
  "trending_buzz": [
    {{
      "term": "...",
      "type": "word" | "tech" | "jargon",
      "plain_meaning": "...",
      "world_sentiment": "hyped" | "worried" | "mixed",
      "public_commentary": "..."
    }}
  ],
  "items": [
    {{
      "title": "...",
      "category": "bad" | "good",
      "weightage": 85,
      "weightage_reason": "...",
      "short_summary": "...",
      "root_cause_analysis": "...",
      "playbook_steps": ["Step 1...", "Step 2...", "Step 3..."],
      "source": "...",
      "url": "..."
    }}
  ]
}}"""

    api_key = os.environ.get("GEMINI_API_KEY")
    if api_key:
        client = genai.Client(api_key=api_key)
    else:
        client = genai.Client(vertexai=True, project=project_id, location=location)
    try:
        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt,
            config=types.GenerateContentConfig(
                tools=[types.Tool(google_search=types.GoogleSearch())],
                temperature=0.2,
            ),
        )
    except Exception:
        try:
            response = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=prompt,
                config=types.GenerateContentConfig(temperature=0.2),
            )
        except Exception:
            return _build_fallback_report(headlines, unique_sources)

    raw_text = (response.text or "").strip()
    start = raw_text.find("{")
    end = raw_text.rfind("}")
    if start != -1 and end != -1:
        raw_text = raw_text[start : end + 1]

    try:
        data = json.loads(raw_text)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to parse model response as JSON: {exc}") from exc

    items: list[IntelItem] = []
    for raw_item in data.get("items", []):
        if not isinstance(raw_item, dict):
            continue
        if "short_summary" not in raw_item and "summary" in raw_item:
            raw_item["short_summary"] = raw_item["summary"]
        if raw_item.get("category") not in ("bad", "good"):
            raw_item["category"] = "good"
        try:
            items.append(IntelItem(**raw_item))
        except Exception:
            continue
    items.sort(key=lambda x: x.weightage, reverse=True)

    trending_buzz: list[TrendingTerm] = []
    for raw_term in data.get("trending_buzz", []):
        if not isinstance(raw_term, dict) or not raw_term.get("term"):
            continue
        if raw_term.get("type") not in ("word", "tech", "jargon"):
            raw_term["type"] = "jargon"
        if raw_term.get("world_sentiment") not in ("hyped", "worried", "mixed"):
            raw_term["world_sentiment"] = "mixed"
        try:
            trending_buzz.append(TrendingTerm(**raw_term))
        except Exception:
            continue

    comic_strip: ComicStrip | None = None
    raw_comic = data.get("comic_strip")
    if isinstance(raw_comic, dict) and raw_comic.get("panels"):
        panels = []
        for p in raw_comic.get("panels", [])[:3]:
            if isinstance(p, dict):
                try:
                    panels.append(ComicPanel(**p))
                except Exception:
                    continue
        if panels:
            comic_strip = ComicStrip(
                issue_title=str(raw_comic.get("issue_title") or "TODAY'S BIGGEST AI STORY!"),
                panels=panels,
            )

    return IntelReport(
        generated_at=datetime.now(timezone.utc).isoformat(),
        articles_scanned=len(headlines),
        unique_sources_scanned=unique_sources,
        comic_strip=comic_strip,
        trending_buzz=trending_buzz,
        items=items,
    )


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/intel")
async def get_intel() -> JSONResponse:
    global _cached_report
    state = _load_audit_state()
    state["metrics"]["total_api_intel_calls"] = state["metrics"].get("total_api_intel_calls", 0) + 1
    _save_audit_state(state)
    if _cached_report is None:
        _cached_report = await generate_intel_report()
    return JSONResponse(
        content=_cached_report.model_dump(),
        headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=900"},
    )


@app.post("/api/refresh")
async def refresh_intel() -> JSONResponse:
    global _cached_report
    state = _load_audit_state()
    state["metrics"]["total_refresh_calls"] = state["metrics"].get("total_refresh_calls", 0) + 1
    _save_audit_state(state)
    _cached_report = await generate_intel_report()
    return JSONResponse(
        content=_cached_report.model_dump(),
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/audit/visit")
async def record_audit_visit(payload: AuditVisitPayload, request: Request) -> JSONResponse:
    state = _load_audit_state()
    now = datetime.now(timezone.utc).isoformat()
    ip = _client_ip(request)
    ua = (request.headers.get("user-agent") or "")[:180]
    email = (payload.email or "").strip().lower()
    name = (payload.name or "").strip()[:120]
    event_type = (payload.event or "visit").strip()[:40]

    state["metrics"]["total_page_views"] = state["metrics"].get("total_page_views", 0) + 1

    if email and "@" in email:
        state["metrics"]["total_signed_in_visits"] = state["metrics"].get("total_signed_in_visits", 0) + 1
        users = state.setdefault("users", {})
        existing = users.get(email)
        if existing:
            existing["visit_count"] = existing.get("visit_count", 0) + 1
            existing["latest_visit"] = now
            if name:
                existing["name"] = name
            existing["last_ip"] = ip
            existing["last_user_agent"] = ua
        else:
            users[email] = {
                "email": email,
                "name": name or email.split("@")[0],
                "visit_count": 1,
                "first_visit": now,
                "latest_visit": now,
                "last_ip": ip,
                "last_user_agent": ua,
            }

    events = state.setdefault("recent_events", [])
    events.insert(
        0,
        {
            "timestamp": now,
            "event": event_type,
            "email": email or "anonymous",
            "ip": ip,
            "user_agent": ua,
        },
    )
    del events[50:]
    _save_audit_state(state)
    return JSONResponse({"ok": True}, headers={"Cache-Control": "no-store"})


@app.post("/api/admin/audit")
async def get_admin_audit(payload: AdminAuthPayload) -> JSONResponse:
    expected = os.environ.get("ADMIN_PASSCODE", "")
    if not expected or not hmac.compare_digest(payload.passcode or "", expected):
        raise HTTPException(status_code=401, detail="Invalid admin passcode")

    state = _load_audit_state()
    users = sorted(
        state.get("users", {}).values(),
        key=lambda u: u.get("latest_visit", ""),
        reverse=True,
    )
    metrics = dict(state.get("metrics", {}))
    metrics["unique_email_count"] = len(users)
    metrics["server_started_at"] = _SERVER_STARTED_AT
    metrics["cached_articles_scanned"] = _cached_report.articles_scanned if _cached_report else 0
    metrics["cached_unique_sources"] = _cached_report.unique_sources_scanned if _cached_report else 0
    metrics["cached_items_count"] = len(_cached_report.items) if _cached_report else 0

    return JSONResponse(
        {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "metrics": metrics,
            "users": users,
            "recent_events": state.get("recent_events", []),
        },
        headers={"Cache-Control": "no-store"},
    )


@app.get("/admin")
def admin_page() -> HTMLResponse:
    html = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Admin Audit • Namma AI News</title>
  <style>
    :root { --bg: #f8f9fa; --card: #ffffff; --border: #dadce0; --text: #202124; --muted: #5f6368; --accent: #1a73e8; --bad: #d93025; --good: #188038; }
    * { box-sizing: border-box; }
    body { margin: 0; font-family: "Google Sans", Roboto, -apple-system, BlinkMacSystemFont, "Segoe UI", Arial, sans-serif; background: var(--bg); color: var(--text); line-height: 1.5; }
    .wrap { max-width: 1100px; margin: 0 auto; padding: 24px 16px; }
    header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 20px; border-bottom: 1px solid var(--border); padding-bottom: 14px; }
    h1 { margin: 0; font-size: 1.4rem; }
    .card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 18px; margin-bottom: 16px; box-shadow: 0 1px 2px rgba(60,64,67,0.08); }
    .lock-box { max-width: 380px; margin: 80px auto; text-align: center; }
    input { width: 100%; padding: 10px 12px; border: 1px solid var(--border); border-radius: 8px; font-size: 0.95rem; margin-bottom: 10px; }
    button { background: var(--card); color: var(--text); border: 1px solid var(--border); padding: 8px 16px; border-radius: 20px; cursor: pointer; font-size: 0.875rem; font-weight: 500; }
    button.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
    button:hover { opacity: 0.92; }
    .kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 12px; margin-bottom: 18px; }
    .kpi { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px; }
    .kpi-label { font-size: 0.78rem; text-transform: uppercase; color: var(--muted); font-weight: 600; }
    .kpi-val { font-size: 1.6rem; font-weight: 700; color: var(--accent); margin-top: 4px; }
    table { width: 100%; border-collapse: collapse; font-size: 0.88rem; }
    th, td { text-align: left; padding: 10px 12px; border-bottom: 1px solid var(--border); }
    th { font-size: 0.76rem; text-transform: uppercase; color: var(--muted); background: #f8f9fa; }
    .err { color: var(--bad); font-size: 0.85rem; margin-top: 6px; }
    .toolbar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; justify-content: space-between; margin-bottom: 12px; }
    .pill { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 0.75rem; font-weight: 600; background: #e8f0fe; color: var(--accent); }
  </style>
</head>
<body>
  <div class="wrap">
    <div id="lockView" class="card lock-box">
      <h1 style="margin-bottom:6px;">🔐 Admin Audit</h1>
      <p style="color:var(--muted); font-size:0.88rem; margin:0 0 16px;">Enter admin passcode to view audit logs and metrics.</p>
      <form onsubmit="unlockAdmin(event)">
        <input id="passcodeInput" type="password" autocomplete="current-password" placeholder="Admin passcode" required />
        <button class="primary" type="submit" style="width:100%;">Unlock Dashboard</button>
      </form>
      <div id="lockErr" class="err"></div>
      <div style="margin-top:14px;"><a href="/" style="color:var(--accent); font-size:0.85rem; text-decoration:none;">← Back to Namma AI News</a></div>
    </div>

    <div id="dashView" style="display:none;">
      <header>
        <div>
          <h1>🛡️ Admin Audit Dashboard</h1>
          <div id="dashMeta" style="font-size:0.82rem; color:var(--muted);"></div>
        </div>
        <div style="display:flex; gap:8px; flex-wrap:wrap;">
          <button onclick="loadAudit()">🔄 Refresh</button>
          <button onclick="exportCsv()">⬇️ Export CSV</button>
          <button onclick="lockAdmin()">🔒 Lock</button>
          <a href="/"><button type="button">← App</button></a>
        </div>
      </header>

      <div id="kpiGrid" class="kpi-grid"></div>

      <div class="card">
        <div class="toolbar">
          <h2 style="margin:0; font-size:1.05rem;">Unique Email Visits (Audit Trail)</h2>
          <input id="emailSearch" type="text" placeholder="Filter by email or name..." oninput="renderUsers()" style="max-width:260px; margin:0;" />
        </div>
        <div style="overflow-x:auto;">
          <table>
            <thead>
              <tr>
                <th>Email ID</th>
                <th>Name</th>
                <th>Visit Count</th>
                <th>First Visit</th>
                <th>Latest Visit</th>
                <th>Last IP</th>
              </tr>
            </thead>
            <tbody id="usersTbody"></tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <h2 style="margin:0 0 12px; font-size:1.05rem;">Recent Audit Events (Last 50)</h2>
        <div style="overflow-x:auto;">
          <table>
            <thead>
              <tr>
                <th>Timestamp</th>
                <th>Event</th>
                <th>Email</th>
                <th>IP</th>
              </tr>
            </thead>
            <tbody id="eventsTbody"></tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
  <script>
    const PASS_KEY = 'ai_news_admin_pass_session';
    let auditData = null;

    function fmtTime(iso) {
      if (!iso) return '—';
      try { return new Date(iso).toLocaleString(); } catch { return iso; }
    }

    async function unlockAdmin(e) {
      e.preventDefault();
      const code = document.getElementById('passcodeInput').value;
      document.getElementById('lockErr').textContent = '';
      const ok = await fetchAudit(code);
      if (ok) {
        sessionStorage.setItem(PASS_KEY, code);
        document.getElementById('passcodeInput').value = '';
        document.getElementById('lockView').style.display = 'none';
        document.getElementById('dashView').style.display = 'block';
      }
    }

    function lockAdmin() {
      sessionStorage.removeItem(PASS_KEY);
      auditData = null;
      document.getElementById('dashView').style.display = 'none';
      document.getElementById('lockView').style.display = 'block';
    }

    async function fetchAudit(passcode) {
      try {
        const res = await fetch('/api/admin/audit', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ passcode }),
        });
        if (!res.ok) {
          document.getElementById('lockErr').textContent = 'Invalid passcode or admin passcode not configured.';
          return false;
        }
        auditData = await res.json();
        renderDashboard();
        return true;
      } catch (err) {
        document.getElementById('lockErr').textContent = 'Failed to connect to audit API.';
        return false;
      }
    }

    async function loadAudit() {
      const code = sessionStorage.getItem(PASS_KEY);
      if (!code) return lockAdmin();
      await fetchAudit(code);
    }

    function renderDashboard() {
      if (!auditData) return;
      const m = auditData.metrics || {};
      document.getElementById('dashMeta').textContent = `Updated: ${fmtTime(auditData.generated_at)} • Instance started: ${fmtTime(m.server_started_at)}`;
      const kpis = [
        ['Unique Emails', m.unique_email_count || 0],
        ['Signed-In Visits', m.total_signed_in_visits || 0],
        ['Total Page Views', m.total_page_views || 0],
        ['Intel API Calls', m.total_api_intel_calls || 0],
        ['Manual Refreshes', m.total_refresh_calls || 0],
        ['Sources Scanned', m.cached_unique_sources || 0],
      ];
      document.getElementById('kpiGrid').innerHTML = kpis.map(([label, val]) => `
        <div class="kpi"><div class="kpi-label">${label}</div><div class="kpi-val">${val}</div></div>
      `).join('');
      renderUsers();
      const events = auditData.recent_events || [];
      document.getElementById('eventsTbody').innerHTML = events.length
        ? events.map(ev => `<tr><td>${fmtTime(ev.timestamp)}</td><td><span class="pill">${ev.event}</span></td><td>${ev.email}</td><td>${ev.ip}</td></tr>`).join('')
        : '<tr><td colspan="4" style="color:var(--muted);">No events recorded yet.</td></tr>';
    }

    function renderUsers() {
      const q = (document.getElementById('emailSearch').value || '').toLowerCase();
      const users = (auditData?.users || []).filter(u =>
        !q || (u.email || '').toLowerCase().includes(q) || (u.name || '').toLowerCase().includes(q)
      );
      document.getElementById('usersTbody').innerHTML = users.length
        ? users.map(u => `
          <tr>
            <td><strong>${u.email}</strong></td>
            <td>${u.name || '—'}</td>
            <td><span class="pill">${u.visit_count}</span></td>
            <td>${fmtTime(u.first_visit)}</td>
            <td>${fmtTime(u.latest_visit)}</td>
            <td>${u.last_ip || '—'}</td>
          </tr>
        `).join('')
        : '<tr><td colspan="6" style="color:var(--muted);">No signed-in email visits recorded yet.</td></tr>';
    }

    function exportCsv() {
      if (!auditData || !auditData.users) return;
      const rows = [['email', 'name', 'visit_count', 'first_visit', 'latest_visit', 'last_ip']];
      for (const u of auditData.users) {
        rows.push([u.email, u.name || '', u.visit_count, u.first_visit, u.latest_visit, u.last_ip || '']);
      }
      const csv = rows.map(r => r.map(v => '"' + String(v).replace(/"/g, '""') + '"').join(',')).join('\\n');
      const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `ai-news-audit-${new Date().toISOString().slice(0,10)}.csv`;
      a.click();
    }

    const saved = sessionStorage.getItem(PASS_KEY);
    if (saved) {
      fetchAudit(saved).then(ok => {
        if (ok) {
          document.getElementById('lockView').style.display = 'none';
          document.getElementById('dashView').style.display = 'block';
        }
      });
    }
  </script>
</body>
</html>"""
    return HTMLResponse(content=html, headers={"Cache-Control": "no-store"})


async def _fetch_seed_url(
    client: httpx.AsyncClient, source_name: str, url: str
) -> list[dict[str, str]]:
    try:
        resp = await client.get(url)
        resp.raise_for_status()
        text = resp.text[:15000]
        title = ""
        t_start = text.lower().find("<title")
        if t_start != -1:
            t_gt = text.find(">", t_start)
            t_end = text.lower().find("</title>", t_gt)
            if t_gt != -1 and t_end != -1:
                title = " ".join(text[t_gt + 1 : t_end].split())
        if not title:
            title = urlparse(url).path.strip("/").split("/")[-1].replace("-", " ").title() or source_name
        img_match = re.search(
            r'<meta[^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\'][^>]+content=["\'](https?://[^"\']+)["\']',
            text,
            re.I,
        ) or re.search(
            r'<meta[^>]+content=["\'](https?://[^"\']+)["\'][^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\']',
            text,
            re.I,
        )
        image_url = img_match.group(1) if img_match else ""
        return [{"source": source_name, "title": title[:160], "summary": "", "url": url, "image_url": image_url}]
    except Exception:
        return []


async def fetch_knowledge_articles(limit_per_feed: int = 15) -> tuple[list[dict[str, str]], int]:
    async with httpx.AsyncClient(timeout=4.5, follow_redirects=True) as client:
        tasks = [
            *[_fetch_single_feed(client, name, url, limit_per_feed) for name, url in KNOWLEDGE_FEEDS],
            *[_fetch_seed_url(client, name, url) for name, url in KNOWLEDGE_SEED_URLS],
        ]
        results = await asyncio.gather(*tasks)

    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    sources: set[str] = set()
    articles: list[dict[str, str]] = []
    for sublist in results:
        for item in sublist:
            url = (item.get("url") or "").split("?")[0].rstrip("/")
            title_key = (item.get("title") or "").lower()[:80]
            if not title_key or title_key in seen_titles or (url and url in seen_urls):
                continue
            seen_titles.add(title_key)
            if url:
                seen_urls.add(url)
            sources.add(item.get("source", "Tech Blog"))
            articles.append(item)

    if len(articles) < 20:
        async with httpx.AsyncClient(timeout=4.0, follow_redirects=True) as client:
            extra_results = await asyncio.gather(
                *[_fetch_single_feed(client, name, url, 6) for name, url in RSS_FEEDS[:8]]
            )
        for sublist in extra_results:
            for item in sublist:
                url = (item.get("url") or "").split("?")[0].rstrip("/")
                title_key = (item.get("title") or "").lower()[:80]
                if not title_key or title_key in seen_titles or (url and url in seen_urls):
                    continue
                seen_titles.add(title_key)
                if url:
                    seen_urls.add(url)
                sources.add(item.get("source", "Tech Blog"))
                articles.append(item)
                if len(articles) >= 25:
                    break
            if len(articles) >= 25:
                break

    return articles, len(sources)


def _ensure_hashtags(tags: list[str], topic: str, source: str) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for t in tags or []:
        s = re.sub(r"[^A-Za-z0-9]", "", str(t))
        if s and s.lower() not in seen:
            seen.add(s.lower())
            cleaned.append(f"#{s}")
    defaults = [
        re.sub(r"[^A-Za-z0-9]", "", topic or "AITech"),
        re.sub(r"[^A-Za-z0-9]", "", source or "TechBlog"),
        "AI",
        "TechExplained",
        "Engineering",
        "Innovation",
        "FutureOfTech",
    ]
    for d in defaults:
        if len(cleaned) >= 5:
            break
        if d and d.lower() not in seen:
            seen.add(d.lower())
            cleaned.append(f"#{d}")
    return cleaned[:8]


def _build_fallback_knowledge(articles: list[dict[str, str]], sources_count: int) -> KnowledgeReport:
    items: list[KnowledgeArticle] = []
    for a in articles[:20]:
        title = a.get("title", "Tech Article")
        source = a.get("source", "Tech Blog")
        summary = (a.get("summary") or "").replace("<p>", "").replace("</p>", "")[:220].strip()
        items.append(
            KnowledgeArticle(
                title=title,
                source=source,
                url=a.get("url", ""),
                image_url=a.get("image_url", ""),
                topic=source,
                tldr=summary or f"An easy-to-follow breakdown from {source} about {title}.",
                why_needed=f"Teams and everyday users face growing complexity around {title}, creating a real need for clearer, more reliable solutions.",
                what_it_solves="Simplifies how modern AI, software, or delivery systems work so things run faster, smoother, and with fewer mistakes.",
                key_takeaways=[
                    f"Explained by {source} using real-world examples.",
                    "Open the full post for step-by-step details and visuals.",
                ],
                why_it_matters="Helps anyone understand how modern tech changes everyday products and work.",
                hashtags=_ensure_hashtags([], source, source),
            )
        )
    return KnowledgeReport(
        generated_at=datetime.now(timezone.utc).isoformat(),
        articles_scanned=len(articles),
        sources_scanned=sources_count,
        items=items,
    )


async def generate_knowledge_report() -> KnowledgeReport:
    project_id = os.environ.get("GOOGLE_CLOUD_PROJECT", "antigravity-build-agent-2026")
    location = os.environ.get("VERTEX_AI_LOCATION", "global")
    articles, sources_count = await fetch_knowledge_articles()
    if not articles:
        return _build_fallback_knowledge([], 0)

    articles_text = "\n".join(
        f"- [{a['source']}] {a['title']} | {a['url']} | {a.get('summary', '')[:160]}"
        for a in articles[:45]
    )
    prompt = f"""You are an AI & Tech Knowledge Curator who explains complex tech, AI, engineering, product, and delivery topics in super simple everyday English so a common person (non-technical reader) can immediately understand them.
From the articles below (fetched from ByteByteGo, Aakash Gupta Product Growth, The AI Edge, Engineering Leadership, Substack, PRSIndia, Adloggs, and top AI feeds), select EXACTLY 20 diverse, high-value articles and summarize each for a common person.

Articles:
{articles_text}

For each of the 20 articles, return:
- title: crisp, clear article title
- source: publication name
- url: exact article URL from the list above
- topic: short category tag (e.g. "AI Agents", "System Design", "Product & Growth", "Eng Leadership", "Delivery & Commerce")
- tldr: 2 simple everyday-English sentences explaining what this article is about (avoid jargon; if a tech word is used, explain it simply)
- why_needed: 1-2 simple sentences explaining WHY this is needed and where this need comes from in the real world
- what_it_solves: 1-2 simple sentences explaining WHAT problem or change it solves (what becomes faster, easier, safer, or better for people/businesses)
- key_takeaways: 2-3 short, memorable bullet points in plain English
- why_it_matters: 1 short sentence on how this affects everyday people, teams, or the future
- hashtags: list of AT LEAST 5 relevant hashtags starting with # (e.g. ["#AI", "#SystemDesign", "#TechExplained", "#Engineering", "#Innovation"])

Return ONLY valid JSON:
{{
  "items": [
    {{
      "title": "...",
      "source": "...",
      "url": "...",
      "topic": "...",
      "tldr": "...",
      "why_needed": "...",
      "what_it_solves": "...",
      "key_takeaways": ["...", "..."],
      "why_it_matters": "...",
      "hashtags": ["#AI", "#TechExplained", "#SystemDesign", "#Innovation", "#FutureOfTech"]
    }}
  ]
}}"""

    api_key = os.environ.get("GEMINI_API_KEY")
    client = genai.Client(api_key=api_key) if api_key else genai.Client(vertexai=True, project=project_id, location=location)
    try:
        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt,
            config=types.GenerateContentConfig(temperature=0.2),
        )
        raw_text = (response.text or "").strip()
        start = raw_text.find("{")
        end = raw_text.rfind("}")
        if start != -1 and end != -1:
            raw_text = raw_text[start : end + 1]
        data = json.loads(raw_text)
        img_by_url = {
            (a.get("url") or "").split("?")[0].rstrip("/"): a.get("image_url", "")
            for a in articles
            if a.get("image_url")
        }
        items = []
        used_urls: set[str] = set()
        for x in data.get("items", [])[:25]:
            if not isinstance(x, dict):
                continue
            clean_u = (x.get("url") or "").split("?")[0].rstrip("/")
            if not x.get("image_url") and clean_u in img_by_url:
                x["image_url"] = img_by_url[clean_u]
            x["hashtags"] = _ensure_hashtags(x.get("hashtags") or [], x.get("topic", ""), x.get("source", ""))
            items.append(KnowledgeArticle(**x))
            if clean_u:
                used_urls.add(clean_u)
        if len(items) < 20:
            fallback = _build_fallback_knowledge(articles, sources_count).items
            for fb in fallback:
                clean_u = (fb.url or "").split("?")[0].rstrip("/")
                if clean_u and clean_u in used_urls:
                    continue
                items.append(fb)
                if clean_u:
                    used_urls.add(clean_u)
                if len(items) >= 20:
                    break
        if not items:
            return _build_fallback_knowledge(articles, sources_count)
        return KnowledgeReport(
            generated_at=datetime.now(timezone.utc).isoformat(),
            articles_scanned=len(articles),
            sources_scanned=sources_count,
            items=items,
        )
    except Exception:
        return _build_fallback_knowledge(articles, sources_count)


@app.get("/api/knowledge")
async def get_knowledge() -> JSONResponse:
    global _cached_knowledge
    if _cached_knowledge is None:
        _cached_knowledge = await generate_knowledge_report()
    return JSONResponse(
        content=_cached_knowledge.model_dump(),
        headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=900"},
    )


@app.post("/api/knowledge/refresh")
async def refresh_knowledge() -> JSONResponse:
    global _cached_knowledge
    _cached_knowledge = await generate_knowledge_report()
    return JSONResponse(
        content=_cached_knowledge.model_dump(),
        headers={"Cache-Control": "no-store"},
    )


@app.get("/knowledge")
def knowledge_page() -> HTMLResponse:
    html = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>AI Tech Knowledge Bar • Namma AI News</title>
  <style>
    :root { --bg: #f8f9fa; --card: #ffffff; --border: #dadce0; --text: #202124; --muted: #5f6368; --accent: #1a73e8; }
    * { box-sizing: border-box; }
    body { margin: 0; overflow-x: hidden; font-family: "Google Sans", Roboto, -apple-system, BlinkMacSystemFont, "Segoe UI", Arial, sans-serif; background: var(--bg); color: var(--text); line-height: 1.5; border-top: 4px solid; border-image: linear-gradient(90deg, #4285f4 25%, #ea4335 25% 50%, #fbbc05 50% 75%, #34a853 75%) 1; }
    .container { max-width: 960px; margin: 0 auto; padding: 24px 16px; }
    header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 18px; border-bottom: 1px solid var(--border); padding-bottom: 14px; }
    h1 { margin: 0; font-size: 1.45rem; }
    .controls { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
    button { background: var(--card); color: var(--muted); border: 1px solid var(--border); padding: 8px 14px; border-radius: 20px; cursor: pointer; font-size: 0.85rem; font-weight: 500; }
    button.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
    button.active { background: #e8f0fe; border-color: #d2e3fc; color: var(--accent); }
    button:disabled { opacity: 0.5; cursor: not-allowed; }
    .search-row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 14px; }
    input { flex: 1; min-width: 220px; padding: 9px 14px; border: 1px solid var(--border); border-radius: 20px; font-size: 0.9rem; }
    .meta { color: var(--muted); font-size: 0.85rem; margin-bottom: 14px; }
    .card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 18px; margin-bottom: 14px; box-shadow: 0 1px 2px rgba(60,64,67,0.08); overflow: hidden; overflow-wrap: anywhere; }
    .card-top { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 6px; }
    .pill { display: inline-block; padding: 3px 10px; border-radius: 999px; font-size: 0.74rem; font-weight: 600; background: #e8f0fe; color: var(--accent); }
    .hashtags { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 12px; padding-top: 10px; border-top: 1px dashed var(--border); }
    .hashtag { display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: 0.76rem; font-weight: 600; background: #f1f3f4; color: #3c4043; }
    .source-tag { font-size: 0.78rem; color: var(--muted); font-weight: 600; }
    .label { font-size: 0.75rem; text-transform: uppercase; letter-spacing: 0.04em; color: var(--muted); font-weight: 700; margin-top: 10px; margin-bottom: 4px; }
    a { color: var(--accent); text-decoration: none; }
    a:hover { text-decoration: underline; }
    .skeleton { background: linear-gradient(90deg, #eceff1 25%, #f5f7f8 50%, #eceff1 75%); background-size: 200% 100%; animation: shimmer 1.2s infinite; border-radius: 12px; height: 130px; margin-bottom: 14px; }
    @keyframes shimmer { 0% { background-position: 200% 0; } 100% { background-position: -200% 0; } }
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div>
        <h1>📚 AI Tech Knowledge Bar</h1>
        <div style="font-size:0.85rem; color:var(--muted);">20 dynamic deep-dive summaries from ByteByteGo, Aakash Gupta, AI Edge, Eng Leadership, Substack, PRSIndia &amp; Adloggs</div>
      </div>
      <div class="controls">
        <a href="/"><button type="button">← Back to Namma AI News</button></a>
        <button id="refreshBtn" class="primary" onclick="loadKnowledge(true)">🔄 Refresh 20 Articles</button>
      </div>
    </header>
    <div id="signinGate" class="card" style="display:none; text-align:center; padding:38px 24px; max-width:500px; margin:36px auto;">
      <div style="font-size:2.2rem; margin-bottom:10px;">🔐</div>
      <h2 style="margin:0 0 8px; font-size:1.25rem;">Sign in required</h2>
      <p style="margin:0 0 18px; color:var(--muted); font-size:0.92rem;">Please sign in with your Google account on the main page to access the AI Tech Knowledge Bar.</p>
      <a href="/"><button type="button" class="primary">Sign in on Namma AI News →</button></a>
    </div>
    <div id="protectedKnowledge" style="display:none;">
    <div class="search-row">
      <input id="searchInput" type="text" placeholder="Search articles, topics, or sources..." oninput="render()" />
      <div id="topicChips" class="controls"></div>
    </div>
    <div id="meta" class="meta">Loading AI Tech Knowledge Bar...</div>
    <div id="list"></div>
    </div>
  </div>
  <script>
    const AUTH_USER_KEY = 'ai_news_google_user_v1';
    const AUTH_COOKIE_NAME = 'ai_news_google_user_v1';
    let allArticles = [];
    let selectedTopic = 'All';

    function isSignedIn() {
      try {
        const raw = localStorage.getItem(AUTH_USER_KEY);
        if (raw && JSON.parse(raw)?.email) return true;
      } catch {}
      try {
        const match = document.cookie.split('; ').find(r => r.startsWith(AUTH_COOKIE_NAME + '='));
        if (match && JSON.parse(decodeURIComponent(match.split('=').slice(1).join('=')))?.email) return true;
      } catch {}
      return false;
    }

    function setTopic(t) {
      selectedTopic = t;
      renderTopics();
      render();
    }

    function renderTopics() {
      const topics = ['All', ...Array.from(new Set(allArticles.map(a => a.topic).filter(Boolean)))];
      document.getElementById('topicChips').innerHTML = topics.map(t =>
        `<button class="${t === selectedTopic ? 'active' : ''}" onclick="setTopic('${t.replace(/'/g, "\\'")}')">${t}</button>`
      ).join('');
    }

    function render() {
      const q = (document.getElementById('searchInput').value || '').toLowerCase();
      const filtered = allArticles.filter(a => {
        const matchTopic = selectedTopic === 'All' || a.topic === selectedTopic;
        const matchQ = !q || (a.title + ' ' + a.source + ' ' + a.tldr + ' ' + a.topic).toLowerCase().includes(q);
        return matchTopic && matchQ;
      });
      const list = document.getElementById('list');
      if (!filtered.length) {
        list.innerHTML = '<p class="meta">No articles match your filter.</p>';
        return;
      }
      list.innerHTML = filtered.map((a, i) => `
        <div class="card">
          <div class="card-top">
            <span class="pill">${a.topic || 'AI & Tech'}</span>
            <span class="source-tag">#${i + 1} · ${a.source}</span>
          </div>
          <h2 style="margin:4px 0 6px; font-size:1.08rem;">${a.url ? `<a href="${a.url}" target="_blank" rel="noopener">${a.title} ↗</a>` : a.title}</h2>
          <div class="label">💡 Simple Summary (In Plain English)</div>
          <div>${a.tldr}</div>
          ${a.why_needed ? `
          <div class="label">❓ Why It's Needed (Where the Need Comes From)</div>
          <div>${a.why_needed}</div>` : ''}
          ${a.what_it_solves ? `
          <div class="label">🛠️ What Problem / Change It Solves</div>
          <div>${a.what_it_solves}</div>` : ''}
          ${a.key_takeaways && a.key_takeaways.length ? `
          <div class="label">✅ Key Takeaways</div>
          <ul style="margin:4px 0 0; padding-left:18px; font-size:0.92rem;">
            ${a.key_takeaways.map(k => `<li style="margin-bottom:3px;">${k}</li>`).join('')}
          </ul>` : ''}
          <div class="label">🎯 Why It Matters to Everyday People</div>
          <div style="color:var(--muted); font-size:0.9rem;">${a.why_it_matters}</div>
          ${a.hashtags && a.hashtags.length ? `
          <div class="hashtags">
            ${a.hashtags.map(tag => `<span class="hashtag">${tag}</span>`).join('')}
          </div>` : ''}
        </div>
      `).join('');
    }

    async function loadKnowledge(refresh = false) {
      if (!isSignedIn()) return;
      const btn = document.getElementById('refreshBtn');
      const meta = document.getElementById('meta');
      const list = document.getElementById('list');
      btn.disabled = true;
      meta.textContent = refresh ? 'Fetching & summarizing a fresh batch of 20 articles live...' : 'Loading AI Tech Knowledge Bar...';
      list.innerHTML = '<div class="skeleton"></div><div class="skeleton"></div><div class="skeleton"></div>';
      try {
        const url = refresh ? `/api/knowledge/refresh?t=${Date.now()}` : '/api/knowledge';
        const res = await fetch(url, {
          method: refresh ? 'POST' : 'GET',
          cache: 'no-store',
        });
        const data = await res.json();
        allArticles = data.items || [];
        meta.textContent = `Updated: ${new Date(data.generated_at).toLocaleString()} • Showing ${allArticles.length} summaries • Scanned ${data.articles_scanned || 0} live articles across ${data.sources_scanned || 0} sources`;
        renderTopics();
        render();
      } catch (e) {
        list.innerHTML = `<div class="card" style="color:#d93025;">Failed to load Knowledge Bar: ${e.message}</div>`;
      } finally {
        btn.disabled = false;
      }
    }

    if (isSignedIn()) {
      document.getElementById('protectedKnowledge').style.display = 'block';
      loadKnowledge(false);
    } else {
      document.getElementById('signinGate').style.display = 'block';
      document.getElementById('refreshBtn').disabled = true;
    }
  </script>
</body>
</html>"""
    return HTMLResponse(content=html, headers={"Cache-Control": "public, s-maxage=60, stale-while-revalidate=300"})


LOCAL_PILLOWFORT_GAMES = [
    {
        "name": "Prompt Decay",
        "url": "/games/Prompt-Decay/html_folder/Prompt%20Decay.html",
    },
    {
        "name": "Tech Pulse Grid",
        "url": "/games/Tech-Pulse-Grid/html_folder/Tech%20Pulse%20Grid.html",
    },
]


@app.get("/games/{file_path:path}")
def serve_game_file(file_path: str) -> FileResponse:
    base = Path(__file__).resolve().parent / "games"
    target = (base / file_path).resolve()
    if not str(target).startswith(str(base)) or not target.is_file():
        raise HTTPException(status_code=404, detail="Game asset not found")
    return FileResponse(
        target,
        headers={
            "Cross-Origin-Opener-Policy": "same-origin",
            "Cross-Origin-Embedder-Policy": "require-corp",
            "Cross-Origin-Resource-Policy": "same-origin",
        },
    )


@app.get("/pillowfort")
def pillowfort_page() -> HTMLResponse:
    html = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Pillowfort Arcade • Namma AI News</title>
  <style>
    :root { --bg: #f8f9fa; --card: #ffffff; --border: #dadce0; --text: #202124; --muted: #5f6368; --accent: #1a73e8; }
    * { box-sizing: border-box; }
    body { margin: 0; overflow-x: hidden; font-family: "Google Sans", Roboto, -apple-system, BlinkMacSystemFont, "Segoe UI", Arial, sans-serif; background: var(--bg); color: var(--text); line-height: 1.5; border-top: 4px solid; border-image: linear-gradient(90deg, #4285f4 25%, #ea4335 25% 50%, #fbbc05 50% 75%, #34a853 75%) 1; }
    .container { max-width: 1100px; margin: 0 auto; padding: 20px 16px; }
    header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 16px; border-bottom: 1px solid var(--border); padding-bottom: 14px; }
    h1 { margin: 0; font-size: 1.4rem; }
    .controls { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
    button { background: var(--card); color: var(--muted); border: 1px solid var(--border); padding: 8px 14px; border-radius: 20px; cursor: pointer; font-size: 0.85rem; font-weight: 500; }
    button.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
    .card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 18px; margin-bottom: 14px; box-shadow: 0 1px 2px rgba(60,64,67,0.08); }
    .url-bar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 14px; }
    .game-tabs { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 12px; margin-bottom: 16px; }
    .game-card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px; display: flex; flex-direction: column; justify-content: space-between; gap: 10px; box-shadow: 0 1px 2px rgba(60,64,67,0.08); }
    .game-card.active { border-color: var(--accent); background: #f8fbff; }
    .game-actions { display: flex; flex-wrap: wrap; gap: 8px; }
    input { flex: 1; min-width: 240px; padding: 9px 14px; border: 1px solid var(--border); border-radius: 20px; font-size: 0.9rem; }
    .frame-wrap { background: #fff; border: 1px solid var(--border); border-radius: 12px; overflow: hidden; height: 74vh; min-height: 460px; }
    iframe { width: 100%; height: 100%; border: 0; display: block; }
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div>
        <h1>🎮 Pillowfort Arcade</h1>
        <div style="font-size:0.85rem; color:var(--muted);">Play &amp; embed Google Labs Pillowfort AI games directly inside Namma AI News</div>
      </div>
      <div class="controls">
        <a href="/"><button type="button">← Back to Namma AI News</button></a>
        <a id="openExternalLink" href="#" target="_blank" rel="noopener" style="display:none; text-decoration:none;"><button type="button">Open in New Tab ↗</button></a>
      </div>
    </header>

    <div id="signinGate" class="card" style="display:none; text-align:center; padding:38px 24px; max-width:500px; margin:36px auto;">
      <div style="font-size:2.2rem; margin-bottom:10px;">🔐</div>
      <h2 style="margin:0 0 8px; font-size:1.25rem;">Sign in required</h2>
      <p style="margin:0 0 18px; color:var(--muted); font-size:0.92rem;">Please sign in with your Google account on the main page to access Pillowfort Arcade.</p>
      <a href="/"><button type="button" class="primary">Sign in on Namma AI News →</button></a>
    </div>

    <div id="protectedPillowfort" style="display:none;">
      <div id="gameTabs" class="game-tabs"></div>
      <div class="url-bar">
        <input id="pfUrlInput" type="url" placeholder="Or paste any game URL (https://...)" />
        <button class="primary" onclick="loadCustomPillowfortUrl()">Load in Frame</button>
      </div>
      <div id="pfFrameWrap" class="frame-wrap">
        <iframe id="pfFrame" src="about:blank" allow="cross-origin-isolated; fullscreen; gamepad; autoplay"></iframe>
      </div>
    </div>
  </div>
  <script>
    const SERVER_GAMES = __PILLOWFORT_GAMES__;
    const AUTH_USER_KEY = 'ai_news_google_user_v1';
    const AUTH_COOKIE_NAME = 'ai_news_google_user_v1';
    let activeUrl = '';

    function isSignedIn() {
      try {
        const raw = localStorage.getItem(AUTH_USER_KEY);
        if (raw && JSON.parse(raw)?.email) return true;
      } catch {}
      try {
        const match = document.cookie.split('; ').find(r => r.startsWith(AUTH_COOKIE_NAME + '='));
        if (match && JSON.parse(decodeURIComponent(match.split('=').slice(1).join('=')))?.email) return true;
      } catch {}
      return false;
    }

    function renderGameTabs() {
      const tabs = document.getElementById('gameTabs');
      tabs.innerHTML = SERVER_GAMES.map((g, idx) => `
        <div class="game-card ${activeUrl === g.url ? 'active' : ''}">
          <div>
            <div style="font-size:1.05rem; font-weight:700;">🎮 ${g.name}</div>
            <div style="font-size:0.8rem; color:var(--muted); margin-top:4px;">Play embedded directly inside Namma AI News</div>
          </div>
          <div class="game-actions">
            <button type="button" class="primary" onclick="selectGame(${idx})">Play in Frame</button>
            <a href="${g.url}" target="_blank" rel="noopener" style="text-decoration:none;"><button type="button">Full Tab ↗</button></a>
          </div>
        </div>
      `).join('');
    }

    function selectGame(idx) {
      const g = SERVER_GAMES[idx];
      if (!g) return;
      loadUrl(g.url);
    }

    function loadUrl(url) {
      const clean = (url || '').trim();
      if (!clean) return;
      activeUrl = clean;
      document.getElementById('pfFrame').src = clean;
      document.getElementById('pfUrlInput').value = clean;
      const ext = document.getElementById('openExternalLink');
      if (ext) {
        ext.href = clean;
        ext.style.display = 'inline-block';
      }
      renderGameTabs();
    }

    function loadCustomPillowfortUrl() {
      const val = (document.getElementById('pfUrlInput').value || '').trim();
      if (!val) return;
      loadUrl(val);
    }

    if (isSignedIn()) {
      document.getElementById('protectedPillowfort').style.display = 'block';
      if (SERVER_GAMES.length) loadUrl(SERVER_GAMES[0].url);
    } else {
      document.getElementById('signinGate').style.display = 'block';
    }
  </script>
</body>
</html>"""
    html = html.replace("__PILLOWFORT_GAMES__", json.dumps(LOCAL_PILLOWFORT_GAMES))
    return HTMLResponse(
        content=html,
        headers={
            "Cache-Control": "no-cache",
            "Cross-Origin-Opener-Policy": "same-origin",
            "Cross-Origin-Embedder-Policy": "require-corp",
        },
    )


@app.get("/sw.js")
def service_worker() -> Response:
    js = """const CACHE = 'ai-news-v2';
self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(['/manifest.json', '/icon.svg'])));
  self.skipWaiting();
});
self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});
self.addEventListener('fetch', (e) => {
  if (e.request.method !== 'GET') return;
  if (e.request.url.includes('/games/')) return;
  e.respondWith(
    fetch(e.request)
      .then((res) => {
        if (res.ok && e.request.url.includes('/api/intel')) {
          const copy = res.clone();
          caches.open(CACHE).then((c) => c.put(e.request, copy));
        }
        return res;
      })
      .catch(() => caches.match(e.request))
  );
});"""
    return Response(
        content=js,
        media_type="application/javascript",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@app.get("/manifest.json")
def manifest() -> JSONResponse:
    return JSONResponse(
        {
            "name": "Namma AI News",
            "short_name": "Namma AI News",
            "description": "Namma AI News by APNA ENTERPRISES — Latest global AI news explained simply, with root cause analysis, priority scores, and action playbooks.",
            "start_url": "/",
            "display": "standalone",
            "background_color": "#f8f9fa",
            "theme_color": "#1a73e8",
            "icons": [
                {
                    "src": "/icon.svg",
                    "sizes": "any",
                    "type": "image/svg+xml",
                    "purpose": "any maskable",
                }
            ],
        }
    )


@app.get("/icon.svg")
def icon_svg() -> Response:
    svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">
  <rect width="512" height="512" rx="112" fill="#1a73e8"/>
  <text x="50%" y="54%" dominant-baseline="middle" text-anchor="middle" font-family="Arial, sans-serif" font-size="220" font-weight="bold" fill="#ffffff">AI</text>
</svg>"""
    return Response(content=svg, media_type="image/svg+xml")


@app.get("/")
def index() -> HTMLResponse:
    html = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta name="theme-color" content="#1a73e8" />
  <meta name="apple-mobile-web-app-capable" content="yes" />
  <meta name="apple-mobile-web-app-title" content="Namma AI News" />
  <link rel="manifest" href="/manifest.json" />
  <link rel="icon" href="/icon.svg" type="image/svg+xml" />
  <link rel="apple-touch-icon" href="/icon.svg" />
  <title>Namma AI News</title>
  <script src="https://accounts.google.com/gsi/client" async defer></script>
  <style>
    :root { --bg: #f8f9fa; --card: #ffffff; --border: #dadce0; --text: #202124; --muted: #5f6368; --bad: #d93025; --good: #188038; --accent: #1a73e8; }
    * { box-sizing: border-box; }
    body { margin: 0; overflow-x: hidden; font-family: "Google Sans", Roboto, -apple-system, BlinkMacSystemFont, "Segoe UI", Arial, sans-serif; background: var(--bg); color: var(--text); line-height: 1.5; border-top: 4px solid; border-image: linear-gradient(90deg, #4285f4 25%, #ea4335 25% 50%, #fbbc05 50% 75%, #34a853 75%) 1; }
    .container { max-width: 960px; margin: 0 auto; padding: 24px 16px; width: 100%; }
    header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 24px; border-bottom: 1px solid var(--border); padding-bottom: 16px; }
    h1 { margin: 0; font-size: 1.5rem; font-weight: 500; color: var(--text); }
    .controls { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
    button { background: var(--card); color: var(--muted); border: 1px solid var(--border); padding: 8px 16px; border-radius: 20px; cursor: pointer; font-size: 0.875rem; font-weight: 500; transition: background 0.15s, border-color 0.15s; }
    button:hover { background: #f1f3f4; }
    button.active { background: #e8f0fe; border-color: #d2e3fc; color: var(--accent); }
    button.primary { background: var(--accent); border-color: var(--accent); color: #ffffff; font-weight: 500; }
    button.primary:hover { background: #1557b0; }
    button:disabled { opacity: 0.5; cursor: not-allowed; }
    .meta { color: var(--muted); font-size: 0.85rem; margin-bottom: 16px; }
    .card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 20px; margin-bottom: 16px; box-shadow: 0 1px 2px rgba(60,64,67,0.1); overflow: hidden; overflow-wrap: anywhere; word-break: break-word; }
    .card-header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-start; gap: 12px; margin-bottom: 10px; }
    .card-title-wrap { display: flex; gap: 12px; align-items: flex-start; flex: 1 1 260px; min-width: 0; }
    .card-title-text { min-width: 0; flex: 1; }
    .badge { display: inline-block; padding: 3px 10px; border-radius: 999px; font-size: 0.75rem; font-weight: 600; text-transform: uppercase; max-width: 100%; }
    .badge.bad { background: #fce8e6; color: var(--bad); border: 1px solid #fad2cf; }
    .badge.good { background: #e6f4ea; color: var(--good); border: 1px solid #ceead6; }
    .score { display: inline-block; font-weight: 600; font-size: 0.88rem; color: var(--accent); background: #e8f0fe; padding: 4px 10px; border-radius: 8px; max-width: 100%; white-space: normal; word-break: break-word; }
    .section-label { font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.04em; color: var(--muted); margin-top: 14px; margin-bottom: 4px; font-weight: 600; display: flex; align-items: center; gap: 6px; }
    .brand { display: flex; align-items: center; gap: 12px; }
    .avatar { width: 44px; height: 44px; border-radius: 50%; display: flex; align-items: center; justify-content: center; font-size: 1.4rem; flex-shrink: 0; }
    .avatar.agent { background: #e8f0fe; border: 2px solid #4285f4; }
    .avatar.bad { background: #fce8e6; border: 2px solid #ea4335; }
    .avatar.good { background: #e6f4ea; border: 2px solid #34a853; }
    .flow { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 10px; margin-bottom: 20px; }
    .flow-step { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 12px 14px; display: flex; align-items: center; gap: 10px; font-size: 0.85rem; }
    .flow-icon { font-size: 1.4rem; }
    .meter-wrap { flex: 0 0 auto; max-width: 100%; min-width: 140px; text-align: right; }
    .meter-bar { height: 8px; background: #e8eaed; border-radius: 999px; overflow: hidden; margin-top: 6px; width: 100%; }
    .meter-fill { height: 100%; border-radius: 999px; max-width: 100%; }
    .buzz-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 10px; margin-bottom: 20px; }
    .buzz-card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 12px 14px; box-shadow: 0 1px 2px rgba(60,64,67,0.08); overflow: hidden; overflow-wrap: anywhere; }
    .buzz-top { display: flex; justify-content: space-between; align-items: center; gap: 6px; margin-bottom: 4px; }
    .buzz-tag { font-size: 0.7rem; padding: 2px 8px; border-radius: 999px; background: #e8f0fe; color: var(--accent); font-weight: 600; text-transform: uppercase; }
    .comic-wrap { background: #fff9db; border: 3px solid #202124; border-radius: 14px; padding: 16px; margin-bottom: 22px; box-shadow: 6px 6px 0 #202124; }
    .comic-header { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }
    .comic-badge { background: #ea4335; color: #fff; font-weight: 900; font-size: 0.75rem; padding: 4px 10px; border: 2px solid #202124; transform: rotate(-2deg); letter-spacing: 0.06em; }
    .comic-title { font-family: "Comic Sans MS", "Chalkboard SE", "Arial Rounded MT Bold", sans-serif; font-size: 1.2rem; font-weight: 900; color: #202124; margin: 0; text-transform: uppercase; }
    .comic-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 14px; }
    .comic-panel { position: relative; border: 3px solid #202124; border-radius: 10px; padding: 14px; display: flex; flex-direction: column; justify-content: space-between; gap: 10px; box-shadow: 4px 4px 0 #202124; }
    .comic-panel:nth-child(1) { background: #e8f0fe; }
    .comic-panel:nth-child(2) { background: #fce8e6; }
    .comic-panel:nth-child(3) { background: #e6f4ea; }
    .comic-caption { background: #fbbc05; color: #202124; border: 2px solid #202124; padding: 5px 8px; font-size: 0.78rem; font-weight: 800; text-transform: uppercase; }
    .comic-bubble { position: relative; background: #ffffff; border: 2px solid #202124; border-radius: 14px; padding: 10px 12px; font-family: "Comic Sans MS", "Chalkboard SE", sans-serif; font-size: 0.9rem; color: #202124; }
    .comic-char { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
    .comic-char-left { display: flex; align-items: center; gap: 8px; font-weight: 800; font-size: 0.85rem; }
    .comic-avatar { width: 42px; height: 42px; border-radius: 50%; background: #fff; border: 2px solid #202124; display: flex; align-items: center; justify-content: center; font-size: 1.5rem; }
    .comic-sfx { background: #ea4335; color: #ffeb3b; border: 2px solid #202124; padding: 2px 8px; font-weight: 900; font-size: 0.75rem; transform: rotate(5deg); box-shadow: 2px 2px 0 #202124; }
    a { color: var(--accent); text-decoration: none; }
    a:hover { text-decoration: underline; }
    .error { background: #fce8e6; border: 1px solid var(--bad); color: #a50e0e; padding: 14px; border-radius: 8px; }
    .skeleton { background: linear-gradient(90deg, #eceff1 25%, #f5f7f8 50%, #eceff1 75%); background-size: 200% 100%; animation: shimmer 1.2s infinite; border-radius: 12px; height: 140px; margin-bottom: 16px; }
    @keyframes shimmer { 0% { background-position: 200% 0; } 100% { background-position: -200% 0; } }
    body.embed .flow { display: none; }
    body.embed .container { padding: 12px; max-width: 100%; }
    body.fx-on .card, body.fx-on .buzz-card, body.fx-on .comic-panel { transition: transform 0.18s ease, box-shadow 0.18s ease; }
    body.fx-on .card:hover { transform: translateY(-2px); box-shadow: 0 6px 16px rgba(60,64,67,0.14); }
    body.fx-on .buzz-card:hover { transform: translateY(-2px); box-shadow: 0 4px 12px rgba(60,64,67,0.12); }
    body.fx-on .comic-panel { cursor: pointer; }
    body.fx-on .comic-panel:hover { transform: translate(-2px, -2px) rotate(-0.5deg); box-shadow: 6px 6px 0 #202124; }
    body.fx-on .comic-sfx { transition: transform 0.15s ease; }
    body.fx-on .comic-panel:hover .comic-sfx { transform: rotate(8deg) scale(1.12); }
    @keyframes fxPop { 0% { opacity: 0; transform: translateY(8px) scale(0.99); } 100% { opacity: 1; transform: translateY(0) scale(1); } }
    body.fx-on .card { animation: fxPop 0.25s ease both; }
    .install-panel { background: #e8f0fe; border: 1px solid #d2e3fc; }
    .install-steps { margin: 8px 0 0; padding-left: 20px; font-size: 0.9rem; color: var(--text); }
    .install-steps li { margin-bottom: 4px; }
    .auth-backdrop { position: fixed; inset: 0; background: rgba(32,33,36,0.4); opacity: 0; pointer-events: none; transition: opacity 0.2s ease; z-index: 999; }
    .auth-backdrop.open { opacity: 1; pointer-events: auto; }
    .auth-drawer { position: fixed; top: 0; right: 0; height: 100vh; width: min(360px, 92vw); background: var(--card); border-left: 1px solid var(--border); box-shadow: -8px 0 28px rgba(60,64,67,0.18); transform: translateX(100%); transition: transform 0.24s cubic-bezier(0.22, 1, 0.36, 1); z-index: 1000; display: flex; flex-direction: column; }
    .auth-drawer.open { transform: translateX(0); }
    .auth-drawer-header { display: flex; justify-content: space-between; align-items: center; padding: 18px 20px; border-bottom: 1px solid var(--border); }
    .auth-drawer-body { padding: 20px; overflow-y: auto; flex: 1; display: flex; flex-direction: column; gap: 16px; }
    .google-logo-row { display: flex; align-items: center; gap: 10px; font-weight: 600; font-size: 1rem; }
    .auth-profile { display: flex; align-items: center; gap: 12px; padding: 14px; background: #f8f9fa; border: 1px solid var(--border); border-radius: 12px; }
    .auth-avatar { width: 46px; height: 46px; border-radius: 50%; object-fit: cover; border: 2px solid #4285f4; flex-shrink: 0; display: flex; align-items: center; justify-content: center; background: #e8f0fe; color: var(--accent); font-weight: 700; font-size: 1.1rem; }
    .auth-input { width: 100%; padding: 9px 12px; border: 1px solid var(--border); border-radius: 8px; font-size: 0.85rem; font-family: inherit; }
    .auth-note { font-size: 0.8rem; color: var(--muted); background: #f8f9fa; border: 1px solid var(--border); border-radius: 10px; padding: 10px 12px; }
    .auth-btn-pill { display: inline-flex; align-items: center; gap: 6px; }
    .auth-btn-avatar { width: 18px; height: 18px; border-radius: 50%; object-fit: cover; }
    .drawer-section { border-top: 1px solid var(--border); padding-top: 14px; display: flex; flex-direction: column; gap: 8px; }
    .drawer-section-title { font-size: 0.74rem; text-transform: uppercase; letter-spacing: 0.05em; color: var(--muted); font-weight: 700; margin-bottom: 2px; }
    .drawer-action-btn { width: 100%; text-align: left; display: flex; align-items: center; justify-content: space-between; border-radius: 10px; padding: 10px 12px; }
    .google-redirect-btn { display: flex; align-items: center; justify-content: center; gap: 10px; width: 100%; padding: 11px 16px; border-radius: 24px; border: 1px solid var(--border); background: #ffffff; color: #3c4043; font-size: 0.92rem; font-weight: 500; cursor: pointer; box-shadow: 0 1px 2px rgba(60,64,67,0.12); transition: background 0.15s, box-shadow 0.15s; }
    .google-redirect-btn:hover { background: #f8f9fa; box-shadow: 0 2px 6px rgba(60,64,67,0.16); }
    @media (max-width: 640px) {
      .container { padding: 14px 12px; }
      .card { padding: 14px; }
      .meter-wrap { width: 100%; text-align: left; }
      .comic-grid, .buzz-grid { grid-template-columns: 1fr; }
      .comic-wrap { padding: 12px; box-shadow: 3px 3px 0 #202124; }
    }
    @media (display-mode: standalone) {
      .container { padding: 16px 14px; }
      .card { padding: 16px; }
      .meter-wrap { max-width: 100%; }
      body.arcade-open #gameModal { inset: 0 !important; border-radius: 0 !important; border: 0 !important; }
    }
    body.arcade-open { overflow: hidden; }
    .game-modal-bar { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 6px; padding: 10px 14px; border-bottom: 1px solid var(--border); background: #f8f9fa; }
    .rotate-hint { display: none; align-items: center; justify-content: space-between; gap: 8px; padding: 8px 12px; background: #fff8e1; border-bottom: 1px solid #ffe082; font-size: 0.82rem; color: #5f4300; }
    @media (max-width: 768px) {
      body.arcade-open #gameModal { inset: 0 !important; border-radius: 0 !important; border: 0 !important; }
      body.arcade-open .game-modal-bar { padding: 6px 10px; }
      body.arcade-open .game-modal-bar button { padding: 5px 10px; font-size: 0.78rem; }
    }
    @media (max-width: 768px) and (orientation: portrait) {
      body.arcade-open .rotate-hint { display: flex; }
    }
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div class="brand">
        <div class="avatar agent" title="AI Guide Avatar">🤖</div>
        <div>
          <h1>Namma AI News</h1>
          <div style="font-size:0.85rem; color:var(--muted);">by APNA ENTERPRISES · Latest AI news explained simply, with why it happened &amp; what to do next</div>
        </div>
      </div>
      <div class="controls">
        <button class="active" onclick="setFilter('all', this)">📋 All</button>
        <button onclick="setFilter('bad', this)">🚨 Risks &amp; Issues</button>
        <button onclick="setFilter('good', this)">🚀 Wins &amp; Updates</button>
        <button id="refreshBtn" class="primary" onclick="loadIntel(true)">🔄 Refresh</button>
        <button id="authBtn" class="auth-btn-pill" onclick="toggleAuthDrawer()">☰ Menu</button>
      </div>
    </header>
    <div id="signinGate" class="card" style="text-align:center; padding:42px 24px; max-width:520px; margin:36px auto;">
      <div style="font-size:2.4rem; margin-bottom:10px;">🔐</div>
      <h2 style="margin:0 0 8px; font-size:1.3rem;">Sign in required</h2>
      <p style="margin:0 0 20px; color:var(--muted); font-size:0.94rem;">Please sign in with your Google account to view today's AI News, root cause analysis, breaking comic, and action playbooks.</p>
      <button class="google-redirect-btn" style="max-width:280px; margin:0 auto;" onclick="toggleAuthDrawer(true)">
        <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden="true">
          <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"/>
          <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"/>
          <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"/>
          <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"/>
        </svg>
        <span>Sign in with Google</span>
      </button>
    </div>
    <div id="protectedContent" style="display:none;">
    <div id="meta" class="meta">Loading latest AI intelligence...</div>
    <div id="comicSection" style="display:none;"></div>
    <div id="buzzSection" style="display:none; margin-bottom: 20px;">
      <div class="section-label" style="margin-top:0; margin-bottom:10px; font-size:0.85rem;">🌍 Trending Words, Tech Names &amp; Jargon (What the World Is Saying)</div>
      <div id="buzzGrid" class="buzz-grid"></div>
    </div>
    <div id="feed"></div>
    </div>
    <div id="gameModalBackdrop" class="auth-backdrop" onclick="closeGameModal()"></div>
    <div id="gameModal" style="display:none; position:fixed; inset:16px; z-index:1100; background:var(--card); border:1px solid var(--border); border-radius:14px; box-shadow:0 12px 40px rgba(0,0,0,0.28); flex-direction:column; overflow:hidden;">
      <div class="game-modal-bar">
        <div style="display:flex; flex-wrap:wrap; align-items:center; gap:6px;">
          <strong style="font-size:0.95rem;">🎮 Arcade</strong>
          <button id="gameTab0" type="button" onclick="selectModalGame(0)">Prompt Decay</button>
          <button id="gameTab1" type="button" onclick="selectModalGame(1)">Tech Pulse Grid</button>
        </div>
        <div style="display:flex; gap:6px; align-items:center;">
          <a id="gameOpenDirect" href="#" target="_blank" rel="noopener" style="text-decoration:none;"><button type="button">↗ Tab</button></a>
          <button type="button" class="primary" onclick="fullscreenGameFrame()">⛶ Fullscreen</button>
          <button type="button" onclick="closeGameModal()">✕</button>
        </div>
      </div>
      <div id="rotateHint" class="rotate-hint">
        <span>📱 Rotate phone sideways or tap Fullscreen for larger game text</span>
        <button type="button" onclick="fullscreenGameFrame()" style="padding:4px 10px; font-size:0.76rem; white-space:nowrap;">Rotate / Fullscreen</button>
      </div>
      <div style="flex:1; background:#000; position:relative; min-height:0;">
        <iframe id="gameModalFrame" src="about:blank" style="width:100%; height:100%; border:0; display:block;" allow="cross-origin-isolated; fullscreen; gamepad; autoplay"></iframe>
      </div>
    </div>
    <footer style="margin-top:32px; padding:18px 0 8px; border-top:1px solid var(--border); font-size:0.82rem; color:var(--muted); line-height:1.6;">
      <strong style="color:var(--text);">Namma AI News</strong> — Operated by <strong style="color:var(--text);">APNA ENTERPRISES</strong> (APNA ENTERPRISES holds the Namma AI News company)<br/>
      📍 Hno: 50, 11th Main, 15th Cross, Shantinagar, Bengaluru Urban, 560030<br/>
      📞 <a href="tel:+917905168944">+917905168944</a> &nbsp;|&nbsp; ✉️ <a href="mailto:saurabhsingh4589@gmail.com">saurabhsingh4589@gmail.com</a>
    </footer>
  </div>
  <div id="authBackdrop" class="auth-backdrop" onclick="toggleAuthDrawer(false)"></div>
  <aside id="authDrawer" class="auth-drawer" aria-label="Account &amp; Settings Panel">
    <div class="auth-drawer-header">
      <div class="google-logo-row">
        <span>⚙️ Account &amp; Options</span>
      </div>
      <button onclick="toggleAuthDrawer(false)" style="padding:4px 10px; font-size:0.8rem;">✕</button>
    </div>
    <div class="auth-drawer-body">
      <div id="authSignedOutView">
        <p style="margin:0 0 12px; font-size:0.9rem; color:var(--muted);">Sign in with your Google account to personalize your AI News session.</p>
        <button id="googleRedirectBtn" class="google-redirect-btn" onclick="redirectToGoogleAuth()">
          <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden="true">
            <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"/>
            <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"/>
            <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"/>
            <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"/>
          </svg>
          <span>Continue with Google</span>
        </button>
        <div id="googleClientConfig" style="display:none; margin-top:12px;">
          <div class="auth-note" style="margin-bottom:10px;">
            <strong>Google OAuth Client ID needed</strong><br/>
            Set <code>GOOGLE_CLIENT_ID</code> in Vercel Environment Variables, or paste your Web Client ID below. Add <code id="googleRedirectUriHint"></code> as an Authorized Redirect URI in Google Cloud Console.
          </div>
          <input id="googleClientIdInput" class="auth-input" type="text" placeholder="1234567890-abc.apps.googleusercontent.com" />
          <div style="display:flex; gap:8px; margin-top:8px;">
            <button class="primary" style="flex:1;" onclick="saveGoogleClientId()">Save &amp; Continue</button>
          </div>
        </div>
      </div>
      <div id="authSignedInView" style="display:none;">
        <div class="auth-profile">
          <img id="authUserAvatar" class="auth-avatar" src="" alt="Profile" style="display:none;" />
          <div id="authUserInitial" class="auth-avatar">G</div>
          <div style="min-width:0;">
            <div id="authUserName" style="font-weight:600; font-size:0.95rem; overflow:hidden; text-overflow:ellipsis;"></div>
            <div id="authUserEmail" style="font-size:0.82rem; color:var(--muted); overflow:hidden; text-overflow:ellipsis;"></div>
          </div>
        </div>
        <button onclick="signOutGoogle()" style="margin-top:12px; width:100%;">🚪 Sign out</button>
      </div>
      <div class="drawer-section">
        <div class="drawer-section-title">Preferences &amp; Tools</div>
        <button id="fxBtn" class="drawer-action-btn active" onclick="toggleFx()" title="Toggle sound &amp; visual effects">✨ FX: On</button>
        <button id="installBtn" class="drawer-action-btn" onclick="installApp()">📲 Install App</button>
        <div id="installPanel" class="auth-note" style="display:none;">
          <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:4px;">
            <strong>📲 Install AI News</strong>
            <button onclick="document.getElementById('installPanel').style.display='none'" style="padding:2px 8px; font-size:0.75rem;">✕</button>
          </div>
          <div id="installGuideBody"></div>
        </div>
        <a href="/knowledge" style="text-decoration:none;"><button type="button" class="drawer-action-btn">📚 AI Tech Knowledge Bar</button></a>
        <button type="button" class="drawer-action-btn" onclick="openGameModal(0)">🎮 Pillowfort Arcade</button>
        <button class="drawer-action-btn" onclick="togglePlaybook()">📖 Operational Triage Guide</button>
        <div id="playbookPanel" class="auth-note" style="display:none;">
          <strong>P0 (90–100)</strong>: Immediate (&lt;1 hr) — Trigger incident bridge or executive brief.<br/>
          <strong>P1 (70–89)</strong>: Same day (&lt;24 hrs) — Review RCA with eng/security lead.<br/>
          <strong>P2 (40–69)</strong>: This week — Add to sprint/roadmap review.<br/>
          <strong>P3 (1–39)</strong>: Monitor — Informational trend tracking.
        </div>
        <button id="embedBtn" class="drawer-action-btn" onclick="copyEmbed(this)">🔗 Copy Embed Code</button>
        <a href="/admin" style="text-decoration:none;"><button type="button" class="drawer-action-btn">🛡️ Admin Audit</button></a>
      </div>
      <div class="drawer-section">
        <div class="drawer-section-title">How It Works</div>
        <div class="flow-step"><span class="flow-icon">🌐</span><div><strong>1. Scan World</strong><br/><span style="color:var(--muted);">Global AI news &amp; feeds</span></div></div>
        <div class="flow-step"><span class="flow-icon">🔍</span><div><strong>2. Explain Why</strong><br/><span style="color:var(--muted);">Simple root cause</span></div></div>
        <div class="flow-step"><span class="flow-icon">⚖️</span><div><strong>3. Rank Priority</strong><br/><span style="color:var(--muted);">1–100 impact score</span></div></div>
        <div class="flow-step"><span class="flow-icon">🎯</span><div><strong>4. Take Action</strong><br/><span style="color:var(--muted);">Step-by-step playbook</span></div></div>
      </div>
      <div class="drawer-section">
        <div class="drawer-section-title">About &amp; Business Info</div>
        <div class="auth-note" style="line-height:1.55;">
          <strong>Namma AI News</strong><br/>
          Held by <strong>APNA ENTERPRISES</strong><br/>
          Hno: 50, 11th Main, 15th Cross, Shantinagar, Bengaluru Urban, 560030<br/>
          📞 <a href="tel:+917905168944">+917905168944</a><br/>
          ✉️ <a href="mailto:saurabhsingh4589@gmail.com">saurabhsingh4589@gmail.com</a>
        </div>
      </div>
    </div>
  </aside>
  <script>
    let allItems = [];
    let currentFilter = 'all';
    const FX_KEY = 'ai_news_fx_enabled_v1';
    let fxEnabled = localStorage.getItem(FX_KEY) !== '0';
    let audioCtx = null;

    function playFx(type = 'click') {
      if (!fxEnabled) return;
      try {
        const Ctx = window.AudioContext || window.webkitAudioContext;
        if (!Ctx) return;
        if (!audioCtx) audioCtx = new Ctx();
        if (audioCtx.state === 'suspended') audioCtx.resume();
        const now = audioCtx.currentTime;
        const osc = audioCtx.createOscillator();
        const gain = audioCtx.createGain();
        osc.connect(gain);
        gain.connect(audioCtx.destination);

        if (type === 'comic') {
          osc.type = 'triangle';
          osc.frequency.setValueAtTime(320, now);
          osc.frequency.exponentialRampToValueAtTime(780, now + 0.12);
          gain.gain.setValueAtTime(0.08, now);
          gain.gain.exponentialRampToValueAtTime(0.001, now + 0.14);
          osc.start(now);
          osc.stop(now + 0.14);
        } else if (type === 'refresh') {
          osc.type = 'sine';
          osc.frequency.setValueAtTime(523.25, now);
          osc.frequency.setValueAtTime(659.25, now + 0.08);
          gain.gain.setValueAtTime(0.06, now);
          gain.gain.exponentialRampToValueAtTime(0.001, now + 0.2);
          osc.start(now);
          osc.stop(now + 0.2);
        } else {
          osc.type = 'sine';
          osc.frequency.setValueAtTime(type === 'bad' ? 360 : 540, now);
          osc.frequency.exponentialRampToValueAtTime(type === 'bad' ? 240 : 680, now + 0.06);
          gain.gain.setValueAtTime(0.05, now);
          gain.gain.exponentialRampToValueAtTime(0.001, now + 0.07);
          osc.start(now);
          osc.stop(now + 0.07);
        }
      } catch {}
    }

    function applyFxState() {
      document.body.classList.toggle('fx-on', fxEnabled);
      const btn = document.getElementById('fxBtn');
      if (btn) {
        btn.textContent = fxEnabled ? '✨ FX: On' : '🔇 FX: Off';
        btn.classList.toggle('active', fxEnabled);
      }
    }

    function toggleFx() {
      fxEnabled = !fxEnabled;
      try { localStorage.setItem(FX_KEY, fxEnabled ? '1' : '0'); } catch {}
      applyFxState();
      if (fxEnabled) playFx('refresh');
    }

    applyFxState();

    function togglePlaybook() {
      playFx('click');
      const p = document.getElementById('playbookPanel');
      p.style.display = p.style.display === 'none' ? 'block' : 'none';
    }

    function setFilter(filter, btn) {
      playFx(filter === 'bad' ? 'bad' : 'click');
      currentFilter = filter;
      document.querySelectorAll('.controls button:not(.primary):not(#fxBtn):not(#authBtn)').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      render();
    }

    function render() {
      const feed = document.getElementById('feed');
      const filtered = currentFilter === 'all' ? allItems : allItems.filter(i => i.category === currentFilter);
      if (!filtered.length) {
        feed.innerHTML = '<p class="meta">No items match this filter.</p>';
        return;
      }
      feed.innerHTML = filtered.map(item => {
        const tier = item.weightage >= 90 ? { label: '🔥 Urgent', color: '#d93025' }
          : item.weightage >= 70 ? { label: '⚡ High Priority', color: '#f9ab00' }
          : item.weightage >= 40 ? { label: '👀 Good to Know', color: '#1a73e8' }
          : { label: '💤 Low', color: '#5f6368' };
        return `
        <div class="card">
          <div class="card-header">
            <div class="card-title-wrap">
              <div class="avatar ${item.category}">${item.category === 'bad' ? '🚨' : '🚀'}</div>
              <div class="card-title-text">
                <span class="badge ${item.category}">${item.category === 'bad' ? 'Risk / Bad News' : 'Win / Good News'}</span>
                <h2 style="margin: 6px 0 0; font-size: 1.08rem; line-height: 1.35;">${item.url ? `<a href="${item.url}" target="_blank" rel="noopener">${item.title}</a>` : item.title}</h2>
              </div>
            </div>
            <div class="meter-wrap">
              <div class="score" style="color:${tier.color};">${tier.label} · ${item.weightage}/100</div>
              <div class="meter-bar"><div class="meter-fill" style="width:${item.weightage}%; background:${tier.color};"></div></div>
            </div>
          </div>
          <div class="section-label">📝 What Happened (Simple Summary)</div>
          <div>${item.short_summary}</div>
          <div class="section-label">🔍 Why It Happened (Root Cause)</div>
          <div>${item.root_cause_analysis}</div>
          ${item.playbook_steps && item.playbook_steps.length ? `
          <div class="section-label">🎯 What To Do Next (Action Playbook)</div>
          <ol style="margin: 4px 0 0; padding-left: 20px; font-size: 0.93rem;">
            ${item.playbook_steps.map(s => `<li style="margin-bottom: 4px;">${s}</li>`).join('')}
          </ol>` : ''}
          <div class="section-label">⚖️ Why This Score (${item.source})</div>
          <div style="color: var(--muted); font-size: 0.88rem;">${item.weightage_reason}</div>
        </div>
      `;
      }).join('');
    }

    function renderComic(comic) {
      const section = document.getElementById('comicSection');
      if (!comic || !comic.panels || !comic.panels.length) {
        section.style.display = 'none';
        return;
      }
      section.style.display = 'block';
      section.innerHTML = `
        <div class="comic-wrap">
          <div class="comic-header">
            <h2 class="comic-title">💥 ${comic.issue_title}</h2>
            <span class="comic-badge">BREAKING TECH COMIC</span>
          </div>
          <div class="comic-grid">
            ${comic.panels.map((p, idx) => {
              const cleanCaption = (p.caption || '').replace(/^panel\s*\d+\s*[:\-–]\s*/i, '');
              return `
              <div class="comic-panel" onclick="playFx('comic')">
                <div class="comic-caption">PANEL ${idx + 1}: ${cleanCaption}</div>
                <div class="comic-bubble">"${p.dialogue}"</div>
                <div class="comic-char">
                  <div class="comic-char-left">
                    <div class="comic-avatar">${p.avatar || '🤖'}</div>
                    <span>${p.character}</span>
                  </div>
                  <span class="comic-sfx">${p.sound_effect || 'ZAP!'}</span>
                </div>
              </div>
            `;
            }).join('')}
          </div>
        </div>
      `;
    }

    function renderBuzz(terms) {
      const section = document.getElementById('buzzSection');
      const grid = document.getElementById('buzzGrid');
      if (!terms || !terms.length) {
        section.style.display = 'none';
        return;
      }
      section.style.display = 'block';
      grid.innerHTML = terms.map(t => {
        const mood = t.world_sentiment === 'hyped' ? '🔥 Hyped' : t.world_sentiment === 'worried' ? '😟 Worried' : '🤔 Mixed';
        return `
          <div class="buzz-card">
            <div class="buzz-top">
              <strong style="font-size:0.95rem;">${t.term}</strong>
              <span class="buzz-tag">${t.type}</span>
            </div>
            <div style="font-size:0.84rem; color:var(--text); margin-bottom:6px;">${t.plain_meaning}</div>
            <div style="font-size:0.78rem; color:var(--muted);"><strong>${mood}:</strong> ${t.public_commentary}</div>
          </div>
        `;
      }).join('');
    }

    const CACHE_KEY = 'ai_news_cached_report_v1';
    let deferredInstallPrompt = null;

    if (new URLSearchParams(location.search).get('embed') === '1') {
      document.body.classList.add('embed');
    }

    if ('serviceWorker' in navigator) {
      navigator.serviceWorker.register('/sw.js').catch(() => {});
    }

    const isStandalone = window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone === true;
    if (isStandalone) {
      const btn = document.getElementById('installBtn');
      if (btn) {
        btn.textContent = '✅ Installed';
        btn.disabled = true;
      }
    }

    window.addEventListener('beforeinstallprompt', (e) => {
      e.preventDefault();
      deferredInstallPrompt = e;
      const btn = document.getElementById('installBtn');
      if (btn) {
        btn.style.display = 'inline-block';
        btn.textContent = '📲 Install App';
        btn.disabled = false;
      }
    });

    window.addEventListener('appinstalled', () => {
      deferredInstallPrompt = null;
      const btn = document.getElementById('installBtn');
      if (btn) {
        btn.textContent = '✅ Installed';
        btn.disabled = true;
      }
      const panel = document.getElementById('installPanel');
      if (panel) panel.style.display = 'none';
    });

    async function installApp() {
      playFx('click');
      if (deferredInstallPrompt) {
        deferredInstallPrompt.prompt();
        const choice = await deferredInstallPrompt.userChoice;
        deferredInstallPrompt = null;
        if (choice && choice.outcome === 'accepted') {
          const btn = document.getElementById('installBtn');
          if (btn) {
            btn.textContent = '✅ Installed';
            btn.disabled = true;
          }
        }
        return;
      }
      const panel = document.getElementById('installPanel');
      const body = document.getElementById('installGuideBody');
      if (!panel || !body) return;
      if (panel.style.display === 'block') {
        panel.style.display = 'none';
        return;
      }
      const ua = navigator.userAgent || '';
      const isIOS = /iPad|iPhone|iPod/.test(ua);
      const isSafari = /Safari/.test(ua) && !/Chrome|Chromium|Edg/.test(ua);
      if (isIOS) {
        body.innerHTML = 'Install AI News on your iPhone or iPad:<ol class="install-steps"><li>Tap the <strong>Share</strong> icon in Safari.</li><li>Scroll down and tap <strong>Add to Home Screen</strong>.</li><li>Tap <strong>Add</strong> to launch it like a native app.</li></ol>';
      } else if (isSafari) {
        body.innerHTML = 'Install AI News on macOS Safari:<ol class="install-steps"><li>In the top menu bar, click <strong>File</strong> → <strong>Add to Dock...</strong></li><li>Click <strong>Add</strong> to keep AI News in your Dock.</li></ol>';
      } else {
        body.innerHTML = 'Install AI News as an app:<ol class="install-steps"><li>Look for the <strong>Install</strong> icon in your browser address bar, or open the browser menu (⋮).</li><li>Choose <strong>Install AI News</strong> or <strong>Add to Home Screen</strong>.</li></ol>';
      }
      panel.style.display = 'block';
    }

    async function copyEmbed(btn) {
      const embedUrl = `${location.origin}/?embed=1`;
      const snippet = `<iframe src="${embedUrl}" width="100%" height="720" style="border:1px solid #dadce0;border-radius:12px;" loading="lazy"></iframe>`;
      try {
        await navigator.clipboard.writeText(snippet);
        const orig = btn.textContent;
        btn.textContent = '✅ Copied Embed';
        setTimeout(() => { btn.textContent = orig; }, 2000);
      } catch {
        prompt('Copy embed code:', snippet);
      }
    }

    function applyReport(data, isCached = false) {
      allItems = data.items || [];
      renderComic(data.comic_strip);
      renderBuzz(data.trending_buzz || []);
      const meta = document.getElementById('meta');
      meta.textContent = `${isCached ? '⚡ Instant cache • Updating... • ' : ''}Last updated: ${new Date(data.generated_at).toLocaleString()} • ${allItems.length} prioritized items • Scanned ${data.articles_scanned || 0} articles across ${data.unique_sources_scanned || 0} unique sources + Google Search grounding`;
      render();
    }

    async function loadIntel(refresh = false) {
      if (!isSignedIn()) return;
      const btn = document.getElementById('refreshBtn');
      const meta = document.getElementById('meta');
      const feed = document.getElementById('feed');
      btn.disabled = true;

      let hadCache = false;
      if (!refresh) {
        try {
          const cached = JSON.parse(localStorage.getItem(CACHE_KEY) || 'null');
          if (cached && cached.items && cached.items.length) {
            applyReport(cached, true);
            hadCache = true;
          }
        } catch {}
      }

      if (!hadCache) {
        meta.textContent = refresh ? 'Fetching & analyzing latest AI events with Gemini...' : 'Loading latest AI intelligence...';
        feed.innerHTML = '<div class="skeleton"></div><div class="skeleton"></div><div class="skeleton"></div>';
      }

      try {
        const res = await fetch(refresh ? '/api/refresh' : '/api/intel', { method: refresh ? 'POST' : 'GET' });
        if (!res.ok) {
          const err = await res.json();
          throw new Error(err.detail || res.statusText);
        }
        const data = await res.json();
        try { localStorage.setItem(CACHE_KEY, JSON.stringify(data)); } catch {}
        applyReport(data, false);
        if (refresh) playFx('refresh');
      } catch (e) {
        if (!hadCache) {
          feed.innerHTML = `<div class="error">Error: ${e.message}</div>`;
          meta.textContent = 'Failed to load intelligence.';
        } else {
          meta.textContent += ' (Offline / showing cached edition)';
        }
      } finally {
        btn.disabled = false;
      }
    }

    const SERVER_GOOGLE_CLIENT_ID = __GOOGLE_CLIENT_ID__;
    const AUTH_USER_KEY = 'ai_news_google_user_v1';
    const AUTH_COOKIE_NAME = 'ai_news_google_user_v1';
    const AUTH_CLIENT_ID_KEY = 'ai_news_google_client_id_v1';

    function saveStoredUser(user) {
      const encoded = JSON.stringify(user);
      try { localStorage.setItem(AUTH_USER_KEY, encoded); } catch {}
      try {
        const secure = location.protocol === 'https:' ? '; Secure' : '';
        document.cookie = `${AUTH_COOKIE_NAME}=${encodeURIComponent(encoded)}; path=/; max-age=31536000; SameSite=Lax${secure}`;
      } catch {}
    }

    function clearStoredUser() {
      try { localStorage.removeItem(AUTH_USER_KEY); } catch {}
      try {
        document.cookie = `${AUTH_COOKIE_NAME}=; path=/; max-age=0; SameSite=Lax`;
      } catch {}
    }

    function getStoredUser() {
      try {
        const raw = localStorage.getItem(AUTH_USER_KEY);
        if (raw) {
          const parsed = JSON.parse(raw);
          if (parsed && parsed.email) return parsed;
        }
      } catch {}
      try {
        const match = document.cookie.split('; ').find(row => row.startsWith(AUTH_COOKIE_NAME + '='));
        if (match) {
          const parsed = JSON.parse(decodeURIComponent(match.split('=').slice(1).join('=')));
          if (parsed && parsed.email) {
            try { localStorage.setItem(AUTH_USER_KEY, JSON.stringify(parsed)); } catch {}
            return parsed;
          }
        }
      } catch {}
      return null;
    }

    function getGoogleClientId() {
      return SERVER_GOOGLE_CLIENT_ID || localStorage.getItem(AUTH_CLIENT_ID_KEY) || '';
    }

    function decodeJwtPayload(token) {
      const base64Url = token.split('.')[1];
      const base64 = base64Url.replace(/-/g, '+').replace(/_/g, '/');
      const jsonPayload = decodeURIComponent(atob(base64).split('').map(c => '%' + ('00' + c.charCodeAt(0).toString(16)).slice(-2)).join(''));
      return JSON.parse(jsonPayload);
    }

    function toggleAuthDrawer(force) {
      playFx('click');
      const drawer = document.getElementById('authDrawer');
      const backdrop = document.getElementById('authBackdrop');
      const shouldOpen = typeof force === 'boolean' ? force : !drawer.classList.contains('open');
      drawer.classList.toggle('open', shouldOpen);
      backdrop.classList.toggle('open', shouldOpen);
      if (shouldOpen) initGoogleSignIn();
    }

    function isSignedIn() {
      return Boolean(getStoredUser());
    }

    function renderAuthState() {
      const user = getStoredUser();
      const btn = document.getElementById('authBtn');
      const signedOut = document.getElementById('authSignedOutView');
      const signedIn = document.getElementById('authSignedInView');
      const gate = document.getElementById('signinGate');
      const content = document.getElementById('protectedContent');
      const refreshBtn = document.getElementById('refreshBtn');
      if (user && user.email) {
        const firstName = (user.name || user.email).split(' ')[0];
        btn.innerHTML = user.picture
          ? `<img class="auth-btn-avatar" src="${user.picture}" alt="" /> ${firstName}`
          : `👤 ${firstName}`;
        btn.classList.add('active');
        signedOut.style.display = 'none';
        signedIn.style.display = 'block';
        if (gate) gate.style.display = 'none';
        if (content) content.style.display = 'block';
        if (refreshBtn) refreshBtn.disabled = false;
        document.getElementById('authUserName').textContent = user.name || 'Google User';
        document.getElementById('authUserEmail').textContent = user.email;
        const avatarImg = document.getElementById('authUserAvatar');
        const avatarInit = document.getElementById('authUserInitial');
        if (user.picture) {
          avatarImg.src = user.picture;
          avatarImg.style.display = 'block';
          avatarInit.style.display = 'none';
        } else {
          avatarImg.style.display = 'none';
          avatarInit.textContent = (user.name || user.email || 'G')[0].toUpperCase();
          avatarInit.style.display = 'flex';
        }
      } else {
        btn.textContent = '☰ Menu';
        btn.classList.remove('active');
        signedOut.style.display = 'block';
        signedIn.style.display = 'none';
        if (gate) gate.style.display = 'block';
        if (content) content.style.display = 'none';
        if (refreshBtn) refreshBtn.disabled = true;
      }
    }

    function recordVisitAudit(eventName = 'visit') {
      const user = getStoredUser();
      fetch('/api/audit/visit', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          email: user?.email || '',
          name: user?.name || '',
          event: eventName,
        }),
      }).catch(() => {});
    }

    function handleGoogleRedirectCallback() {
      if (!location.hash || !location.hash.includes('id_token=')) return;
      try {
        const params = new URLSearchParams(location.hash.slice(1));
        const idToken = params.get('id_token');
        if (!idToken) return;
        const payload = decodeJwtPayload(idToken);
        const user = { name: payload.name || '', email: payload.email || '', picture: payload.picture || '' };
        saveStoredUser(user);
        history.replaceState(null, '', location.pathname + location.search);
        playFx('refresh');
        recordVisitAudit('google_signin');
      } catch {}
    }

    function redirectToGoogleAuth() {
      playFx('click');
      const clientId = getGoogleClientId();
      if (!clientId) {
        initGoogleSignIn();
        const input = document.getElementById('googleClientIdInput');
        if (input) input.focus();
        return;
      }
      const nonce = (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()));
      try { sessionStorage.setItem('ai_news_google_nonce', nonce); } catch {}
      const redirectUri = `${location.origin}/`;
      const params = new URLSearchParams({
        client_id: clientId,
        redirect_uri: redirectUri,
        response_type: 'id_token',
        scope: 'openid email profile',
        nonce,
        prompt: 'select_account',
      });
      window.location.href = `https://accounts.google.com/o/oauth2/v2/auth?${params.toString()}`;
    }

    function initGoogleSignIn() {
      const clientId = getGoogleClientId();
      const configBox = document.getElementById('googleClientConfig');
      const hint = document.getElementById('googleRedirectUriHint');
      if (hint) hint.textContent = `${location.origin}/`;
      if (configBox) configBox.style.display = clientId ? 'none' : 'block';
    }

    function saveGoogleClientId() {
      const input = document.getElementById('googleClientIdInput');
      const val = (input.value || '').trim();
      if (!val) return;
      try { localStorage.setItem(AUTH_CLIENT_ID_KEY, val); } catch {}
      initGoogleSignIn();
      redirectToGoogleAuth();
    }

    function signOutGoogle() {
      playFx('click');
      clearStoredUser();
      renderAuthState();
      initGoogleSignIn();
    }

    const EMBEDDED_GAMES = [
      { name: 'Prompt Decay', url: '/games/Prompt-Decay/html_folder/Prompt%20Decay.html' },
      { name: 'Tech Pulse Grid', url: '/games/Tech-Pulse-Grid/html_folder/Tech%20Pulse%20Grid.html' },
    ];

    function openGameModal(idx = 0) {
      playFx('click');
      toggleAuthDrawer(false);
      document.body.classList.add('arcade-open');
      document.getElementById('gameModalBackdrop').classList.add('open');
      const modal = document.getElementById('gameModal');
      modal.style.display = 'flex';
      selectModalGame(idx);
    }

    function selectModalGame(idx) {
      const game = EMBEDDED_GAMES[idx] || EMBEDDED_GAMES[0];
      const frame = document.getElementById('gameModalFrame');
      if (frame) frame.src = game.url;
      const direct = document.getElementById('gameOpenDirect');
      if (direct) direct.href = game.url;
      EMBEDDED_GAMES.forEach((_, i) => {
        const b = document.getElementById('gameTab' + i);
        if (b) b.classList.toggle('active', i === idx);
      });
    }

    function closeGameModal() {
      document.body.classList.remove('arcade-open');
      if (document.fullscreenElement && document.exitFullscreen) {
        document.exitFullscreen().catch(() => {});
      }
      if (screen.orientation && screen.orientation.unlock) {
        try { screen.orientation.unlock(); } catch {}
      }
      document.getElementById('gameModalBackdrop').classList.remove('open');
      const modal = document.getElementById('gameModal');
      modal.style.display = 'none';
      const frame = document.getElementById('gameModalFrame');
      if (frame) frame.src = 'about:blank';
    }

    async function fullscreenGameFrame() {
      const target = document.getElementById('gameModalFrame') || document.getElementById('gameModal');
      try {
        if (target && target.requestFullscreen) {
          await target.requestFullscreen();
        } else if (target && target.webkitRequestFullscreen) {
          target.webkitRequestFullscreen();
        }
        if (screen.orientation && screen.orientation.lock) {
          await screen.orientation.lock('landscape');
        }
      } catch {}
    }

    window.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        toggleAuthDrawer(false);
        closeGameModal();
      }
    });

    handleGoogleRedirectCallback();
    renderAuthState();
    recordVisitAudit('page_view');
    loadIntel(false);
  </script>
</body>
</html>"""
    html = html.replace("__GOOGLE_CLIENT_ID__", json.dumps(os.environ.get("GOOGLE_CLIENT_ID", "")))
    return HTMLResponse(
        content=html,
        headers={
            "Cache-Control": "no-cache",
            "Cross-Origin-Opener-Policy": "same-origin",
            "Cross-Origin-Embedder-Policy": "require-corp",
        },
    )
