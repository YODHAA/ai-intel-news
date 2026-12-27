import asyncio
import json
import os
from datetime import datetime, timezone
from typing import Literal

from urllib.parse import quote_plus, urlparse

import feedparser
import httpx
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

app = FastAPI(title="AI News")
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
    if _cached_report is None:
        _cached_report = await generate_intel_report()
    return JSONResponse(
        content=_cached_report.model_dump(),
        headers={"Cache-Control": "public, s-maxage=300, stale-while-revalidate=900"},
    )


@app.post("/api/refresh")
async def refresh_intel() -> JSONResponse:
    global _cached_report
    _cached_report = await generate_intel_report()
    return JSONResponse(
        content=_cached_report.model_dump(),
        headers={"Cache-Control": "no-store"},
    )


@app.get("/sw.js")
def service_worker() -> Response:
    js = """const CACHE = 'ai-news-v1';
self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(['/', '/manifest.json', '/icon.svg'])));
  self.skipWaiting();
});
self.addEventListener('activate', (e) => {
  e.waitUntil(self.clients.claim());
});
self.addEventListener('fetch', (e) => {
  if (e.request.method !== 'GET') return;
  e.respondWith(
    fetch(e.request)
      .then((res) => {
        if (res.ok && (e.request.url.endsWith('/') || e.request.url.includes('/api/intel'))) {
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
            "name": "AI News",
            "short_name": "AI News",
            "description": "Latest global AI news explained simply, with root cause analysis, priority scores, and action playbooks.",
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
  <meta name="apple-mobile-web-app-title" content="AI News" />
  <link rel="manifest" href="/manifest.json" />
  <link rel="icon" href="/icon.svg" type="image/svg+xml" />
  <link rel="apple-touch-icon" href="/icon.svg" />
  <title>AI News</title>
  <style>
    :root { --bg: #f8f9fa; --card: #ffffff; --border: #dadce0; --text: #202124; --muted: #5f6368; --bad: #d93025; --good: #188038; --accent: #1a73e8; }
    * { box-sizing: border-box; }
    body { margin: 0; font-family: "Google Sans", Roboto, -apple-system, BlinkMacSystemFont, "Segoe UI", Arial, sans-serif; background: var(--bg); color: var(--text); line-height: 1.5; border-top: 4px solid; border-image: linear-gradient(90deg, #4285f4 25%, #ea4335 25% 50%, #fbbc05 50% 75%, #34a853 75%) 1; }
    .container { max-width: 960px; margin: 0 auto; padding: 24px 16px; }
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
    .card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 20px; margin-bottom: 16px; box-shadow: 0 1px 2px rgba(60,64,67,0.1); }
    .card-header { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; margin-bottom: 10px; }
    .badge { padding: 3px 10px; border-radius: 999px; font-size: 0.75rem; font-weight: 600; text-transform: uppercase; }
    .badge.bad { background: #fce8e6; color: var(--bad); border: 1px solid #fad2cf; }
    .badge.good { background: #e6f4ea; color: var(--good); border: 1px solid #ceead6; }
    .score { font-weight: 600; font-size: 1rem; color: var(--accent); background: #e8f0fe; padding: 4px 12px; border-radius: 8px; white-space: nowrap; }
    .section-label { font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.04em; color: var(--muted); margin-top: 14px; margin-bottom: 4px; font-weight: 600; display: flex; align-items: center; gap: 6px; }
    .brand { display: flex; align-items: center; gap: 12px; }
    .avatar { width: 44px; height: 44px; border-radius: 50%; display: flex; align-items: center; justify-content: center; font-size: 1.4rem; flex-shrink: 0; }
    .avatar.agent { background: #e8f0fe; border: 2px solid #4285f4; }
    .avatar.bad { background: #fce8e6; border: 2px solid #ea4335; }
    .avatar.good { background: #e6f4ea; border: 2px solid #34a853; }
    .flow { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 10px; margin-bottom: 20px; }
    .flow-step { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 12px 14px; display: flex; align-items: center; gap: 10px; font-size: 0.85rem; }
    .flow-icon { font-size: 1.4rem; }
    .meter-wrap { min-width: 130px; text-align: right; }
    .meter-bar { height: 8px; background: #e8eaed; border-radius: 999px; overflow: hidden; margin-top: 6px; }
    .meter-fill { height: 100%; border-radius: 999px; }
    .buzz-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 10px; margin-bottom: 20px; }
    .buzz-card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 12px 14px; box-shadow: 0 1px 2px rgba(60,64,67,0.08); }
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
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div class="brand">
        <div class="avatar agent" title="AI Guide Avatar">🤖</div>
        <div>
          <h1>AI News</h1>
          <div style="font-size:0.85rem; color:var(--muted);">Latest AI news explained simply, with why it happened &amp; what to do next</div>
        </div>
      </div>
      <div class="controls">
        <button class="active" onclick="setFilter('all', this)">📋 All</button>
        <button onclick="setFilter('bad', this)">🚨 Risks &amp; Issues</button>
        <button onclick="setFilter('good', this)">🚀 Wins &amp; Updates</button>
        <button onclick="togglePlaybook()">📖 Guide</button>
        <button id="installBtn" style="display:none;" onclick="installApp()">📲 Install App</button>
        <button id="embedBtn" onclick="copyEmbed(this)">🔗 Embed</button>
        <button id="refreshBtn" class="primary" onclick="loadIntel(true)">🔄 Refresh</button>
      </div>
    </header>
    <div class="flow">
      <div class="flow-step"><span class="flow-icon">🌐</span><div><strong>1. Scan World</strong><br/><span style="color:var(--muted);">Global AI news &amp; feeds</span></div></div>
      <div class="flow-step"><span class="flow-icon">🔍</span><div><strong>2. Explain Why</strong><br/><span style="color:var(--muted);">Simple root cause</span></div></div>
      <div class="flow-step"><span class="flow-icon">⚖️</span><div><strong>3. Rank Priority</strong><br/><span style="color:var(--muted);">1–100 impact score</span></div></div>
      <div class="flow-step"><span class="flow-icon">🎯</span><div><strong>4. Take Action</strong><br/><span style="color:var(--muted);">Step-by-step playbook</span></div></div>
    </div>
    <div id="playbookPanel" class="card" style="display:none; background:#f1f3f4;">
      <h2 style="margin:0 0 8px; font-size:1.1rem;">Operational Triage Playbook</h2>
      <div style="font-size:0.9rem; color:var(--text);">
        <strong>P0 (90–100)</strong>: Immediate (&lt;1 hr) — Trigger incident bridge or executive brief.<br/>
        <strong>P1 (70–89)</strong>: Same day (&lt;24 hrs) — Review RCA with eng/security lead; schedule patch or evaluation.<br/>
        <strong>P2 (40–69)</strong>: This week — Add to sprint/roadmap review.<br/>
        <strong>P3 (1–39)</strong>: Monitor — Informational trend tracking.
      </div>
    </div>
    <div id="meta" class="meta">Loading latest AI intelligence...</div>
    <div id="comicSection" style="display:none;"></div>
    <div id="buzzSection" style="display:none; margin-bottom: 20px;">
      <div class="section-label" style="margin-top:0; margin-bottom:10px; font-size:0.85rem;">🌍 Trending Words, Tech Names &amp; Jargon (What the World Is Saying)</div>
      <div id="buzzGrid" class="buzz-grid"></div>
    </div>
    <div id="feed"></div>
  </div>
  <script>
    let allItems = [];
    let currentFilter = 'all';

    function togglePlaybook() {
      const p = document.getElementById('playbookPanel');
      p.style.display = p.style.display === 'none' ? 'block' : 'none';
    }

    function setFilter(filter, btn) {
      currentFilter = filter;
      document.querySelectorAll('.controls button:not(.primary)').forEach(b => b.classList.remove('active'));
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
            <div style="display:flex; gap:12px; align-items:flex-start;">
              <div class="avatar ${item.category}">${item.category === 'bad' ? '🚨' : '🚀'}</div>
              <div>
                <span class="badge ${item.category}">${item.category === 'bad' ? 'Risk / Bad News' : 'Win / Good News'}</span>
                <h2 style="margin: 6px 0 0; font-size: 1.12rem;">${item.url ? `<a href="${item.url}" target="_blank" rel="noopener">${item.title}</a>` : item.title}</h2>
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
              <div class="comic-panel">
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

    window.addEventListener('beforeinstallprompt', (e) => {
      e.preventDefault();
      deferredInstallPrompt = e;
      const btn = document.getElementById('installBtn');
      if (btn) btn.style.display = 'inline-block';
    });

    async function installApp() {
      if (!deferredInstallPrompt) return;
      deferredInstallPrompt.prompt();
      await deferredInstallPrompt.userChoice;
      deferredInstallPrompt = null;
      document.getElementById('installBtn').style.display = 'none';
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

    loadIntel(false);
  </script>
</body>
</html>"""
    return HTMLResponse(
        content=html,
        headers={"Cache-Control": "public, s-maxage=60, stale-while-revalidate=300"},
    )
