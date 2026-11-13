"""News & updates for the RJ: real, recent music and celebrity news plus the weather, turned into a
short segment in the host's own voice. Nothing is made up: the RJ may only use facts from the items
fetched here.

Sources:
- RSS feeds from music outlets (free, no key), per station: rock news for Midnight Amp, pop and
  celebrity news for Neon.
- World news feeds (WORLD_FEEDS, every station): globally relevant headlines, so a bulletin isn't only
  about music (user, Nov 13). The writer picks at most a couple and keeps serious ones respectful.
- Claude's web search (server-side tool, $10 per 1,000 searches) for news about the next song's artist
  (at most one such story per bulletin; the rest is general news). Each story's date is checked in code against the search result's page age.
- Weather: Open-Meteo (free, no key) for a city set in .env (RJ_WEATHER_CITY, default Beverly Hills).
"""

import html
import json
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import requests

from rj import prompts
from rj.writer import RJWriter

FEEDS = {
    "rock": {
        "Ultimate Classic Rock": "https://ultimateclassicrock.com/feed/",
        "Loudwire": "https://loudwire.com/feed/",
        "Rolling Stone": "https://www.rollingstone.com/music/music-news/feed/",
        "Consequence": "https://consequence.net/feed/",
    },
    "pop": {
        "Billboard": "https://www.billboard.com/c/music/music-news/feed/",
        "E! News": "https://www.eonline.com/syndication/feeds/rssfeeds/topstories.xml",
        "Rolling Stone": "https://www.rollingstone.com/music/music-news/feed/",
        "NME": "https://www.nme.com/news/music/feed",
    },
}
# Globally relevant news for every station (NPR left out: mostly US politics; BBC Science: mostly UK-local).
WORLD_FEEDS = {
    "BBC News": "https://feeds.bbci.co.uk/news/world/rss.xml",
    "BBC News (technology)": "https://feeds.bbci.co.uk/news/technology/rss.xml",
    "The Guardian": "https://www.theguardian.com/world/rss",
}
WORLD_MAX_PER_FEED = 6
WORLD_MAX_AGE = timedelta(days=2)  # world news goes stale faster than music news
FEED_MAX_AGE = timedelta(days=7)
SEARCH_MAX_AGE = timedelta(days=14)
HEADERS = {"User-Agent": "Mozilla/5.0 (personal radio project)"}
DEFAULT_CITY = "Beverly Hills, California"


@dataclass
class NewsItem:
    id: str
    source: str
    headline: str
    facts: str
    date: datetime | None
    url: str
    artist: str | None = None  # set for artist-search results
    world: bool = False  # from a world news feed (not music)

    def for_prompt(self) -> str:
        when = self.date.strftime("%Y-%m-%d") if self.date else "date unknown"
        about = f" [about {self.artist}]" if self.artist else ""
        kind = " [world news]" if self.world else ""
        return f"[{self.id}] {self.source}, {when}{about}{kind}: {self.headline}. {self.facts}"


def _clean(text: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    return re.sub(r"\s+", " ", text).strip()


# ── RSS ───────────────────────────────────────────────────────────────────────

def feed_items(host_key: str, max_per_feed: int = 8) -> list[NewsItem]:
    """Recent headlines from this station's feeds (last FEED_MAX_AGE) and the world news feeds (last
    WORLD_MAX_AGE, fewer per feed). Feeds that fail are skipped."""
    now = datetime.now(timezone.utc)
    items: list[NewsItem] = []
    feeds = [(s, u, False) for s, u in FEEDS.get(host_key, {}).items()] + [(s, u, True) for s, u in WORLD_FEEDS.items()]
    for source, url, world in feeds:
        limit, max_age = (WORLD_MAX_PER_FEED, WORLD_MAX_AGE) if world else (max_per_feed, FEED_MAX_AGE)
        try:
            root = ET.fromstring(requests.get(url, headers=HEADERS, timeout=15).content)
        except Exception:
            continue
        for it in root.iter("item"):
            if len([i for i in items if i.source == source]) >= limit:
                break
            title = _clean(it.findtext("title"))
            if not title:
                continue
            try:
                date = parsedate_to_datetime(it.findtext("pubDate") or "")
            except (TypeError, ValueError):
                date = None
            if date and now - date > max_age:
                continue
            facts = _clean(it.findtext("description"))[:400]
            items.append(NewsItem(f"r{len(items) + 1}", source, title, facts, date, it.findtext("link") or "",
                                  world=world))
    return items


# ── Web search: news about specific artists ──────────────────────────────────

def artist_items(writer: RJWriter, artists: list[str], max_searches: int = 4) -> list[NewsItem]:
    """Genuinely recent news about these artists, found with Claude's web search. [] if nothing new."""
    if not artists:
        return []
    today = datetime.now().strftime("%Y-%m-%d")
    messages = [{"role": "user", "content": prompts.NEWS_SEARCH.format(artists=", ".join(artists), today=today,
                                                                        days=SEARCH_MAX_AGE.days)}]
    response = None
    for _ in range(4):  # a long server-tool turn can pause; resume it
        response = writer.client.beta.messages.create(
            model=writer.model,
            max_tokens=8000,
            # The basic search tool: Claude sees each result directly. (The newer dynamic-filtering variant
            # was slower, used more tokens, and at low effort returned tag pages instead of the real stories.)
            tools=[{"type": "web_search_20250305", "name": "web_search", "max_uses": max_searches}],
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=messages,
        )
        if response.stop_reason != "pause_turn":
            break
        messages = messages[:1] + [{"role": "assistant", "content": response.content}]
    # The search results say how old each page is ("9 days ago"); dates come from that, in code, not
    # from Claude (it left them out and then dropped every story as undated).
    ages: dict[str, datetime] = {}
    for block in [b for m in messages[1:] for b in m["content"]] + list(response.content):
        if getattr(block, "type", None) == "web_search_tool_result" and isinstance(block.content, list):
            for res in block.content:
                when = _age_to_date(getattr(res, "page_age", None))
                if when:
                    ages[res.url] = when
    text = "".join(b.text for b in response.content if b.type == "text")
    match = re.search(r"\[[\s\S]*\]", text)
    try:
        found = json.loads(match.group(0)) if match else []
    except json.JSONDecodeError:
        found = []
    now = datetime.now()
    items = []
    for f in found:
        date = ages.get(f.get("url", ""))
        if date is None:
            try:
                date = datetime.strptime(str(f.get("date", ""))[:10], "%Y-%m-%d")
            except ValueError:
                continue  # undated: can't tell if it's news
        if now - date > SEARCH_MAX_AGE or not f.get("headline"):
            continue
        items.append(NewsItem(f"s{len(items) + 1}", f.get("source") or "the web", _clean(f["headline"]),
                              _clean(f.get("facts", ""))[:500], date, f.get("url", ""), f.get("artist")))
    return items


def _age_to_date(age: str | None) -> datetime | None:
    """A search result's page age ("9 days ago", "3 hours ago", "October 15, 2026") as a date."""
    if not age:
        return None
    m = re.match(r"(\d+)\s+(minute|hour|day|week|month|year)s?\s+ago", age.strip().lower())
    if m:
        n, unit = int(m.group(1)), m.group(2)
        days = {"minute": 0, "hour": 0, "day": n, "week": 7 * n, "month": 30 * n, "year": 365 * n}[unit]
        return datetime.now() - timedelta(days=days)
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%Y-%m-%d", "%d %B %Y"):
        try:
            return datetime.strptime(age.strip(), fmt)
        except ValueError:
            pass
    return None


# ── Weather ───────────────────────────────────────────────────────────────────

WEATHER_CODES = {
    0: "clear sky", 1: "mainly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "freezing fog",
    51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
    71: "light snow", 73: "snow", 75: "heavy snow", 80: "rain showers", 81: "rain showers",
    82: "violent rain showers", 95: "thunderstorm", 96: "thunderstorm with hail", 99: "thunderstorm with hail",
}


def weather(city: str | None = None) -> str | None:
    """Current weather and today's range for the city, as one line of facts; None if unavailable."""
    city = city or os.environ.get("RJ_WEATHER_CITY", DEFAULT_CITY)
    name, _, region = city.partition(",")
    try:
        results = requests.get("https://geocoding-api.open-meteo.com/v1/search",
                               params={"name": name.strip(), "count": 10}, timeout=10).json().get("results", [])
        if region.strip():
            results = [r for r in results if region.strip().lower() in
                       (r.get("admin1", "") + " " + r.get("country", "")).lower()] or results
        if not results:
            return None
        place = results[0]
        data = requests.get("https://api.open-meteo.com/v1/forecast", timeout=10, params={
            "latitude": place["latitude"], "longitude": place["longitude"], "timezone": "auto",
            "current": "temperature_2m,weather_code,wind_speed_10m,is_day",
            "daily": "temperature_2m_max,temperature_2m_min", "forecast_days": 1,
        }).json()
    except Exception:
        return None
    cur, day = data["current"], data["daily"]

    def both(c: float) -> str:
        return f"{c:.0f}°C ({c * 9 / 5 + 32:.0f}°F)"
    sky = WEATHER_CODES.get(cur["weather_code"], "mixed weather")
    return (f"{place['name']}, {place.get('admin1', place.get('country', ''))}: {sky}, {both(cur['temperature_2m'])} "
            f"right now ({'day' if cur['is_day'] else 'night'}), wind {cur['wind_speed_10m']:.0f} km/h; today "
            f"{both(day['temperature_2m_min'][0])} to {both(day['temperature_2m_max'][0])}.")


# ── The segment ───────────────────────────────────────────────────────────────

def write_segment(writer: RJWriter, items: list[NewsItem], weather_line: str | None,
                  queue_artists: list[str], upcoming: str | None) -> dict:
    """The RJ's news & updates segment: {"items": [ids], "opening", "stories": [...], "closing", "script"}
    ("script" is all the parts joined, for logs)."""
    parts = [prompts.NEWS_GUIDE, *writer._shared()]
    if weather_line:
        parts.append(prompts.NEWS_WEATHER.format(weather=weather_line))
    parts.append(prompts.NEWS_ITEMS.format(items="\n".join(i.for_prompt() for i in items) or "(none)"))
    if queue_artists:
        parts.append(prompts.NEWS_PLAYLIST.format(artists=", ".join(queue_artists)))
    if upcoming:
        parts.append(prompts.NEWS_UPCOMING.format(upcoming=upcoming))
    parts += writer._recent_lines()
    response = writer._ask(parts, output_config={"effort": "medium", "format": {
        "type": "json_schema", "schema": prompts.NEWS_SCHEMA}}, max_tokens=4000)
    seg = json.loads("".join(b.text for b in response.content if b.type == "text"))
    from rj.writer import _clean as clean_line
    seg["opening"] = clean_line(seg["opening"])
    seg["closing"] = clean_line(seg["closing"])
    seg["stories"] = [clean_line(x) for x in seg["stories"] if x.strip()]
    seg["script"] = " / ".join([seg["opening"], *seg["stories"], seg["closing"]])
    writer.history.append(seg["script"])
    return seg


# ── On air: the bulletin's jingles around the voiced parts ───────────────────

NEWS_DIR = "audio/news"
JINGLE_GAIN = 0.65  # like the station jingles: mastered loud, brought into line with the voice
GAP_S = 0.25  # breath between a jingle and the voice


def pieces(host) -> dict | None:
    """The station's bulletin jingles {"intro", "separator", "outro": (stereo audio, sample rate)}, made by
    `jingle.py --news --use`; None if any is missing (then there's no news on this station)."""
    import soundfile as sf
    slug = host.station.name.lower().replace(" ", "_")
    out = {}
    for name in ("intro", "separator", "outro"):
        path = f"{NEWS_DIR}/{slug}_{name}.wav"
        if not os.path.exists(path):
            return None
        audio, sr = sf.read(path, dtype="float32")
        out[name] = (audio * JINGLE_GAIN, sr)
    return out


def assemble(voiced: list, jingles: dict):
    """intro, opening, story 1, chime, story 2, ..., closing, outro: one stereo clip at the jingles' rate.
    [voiced] = [(audio, sr) for opening, *stories, closing]."""
    import numpy as np
    sr = jingles["intro"][1]

    def stereo(audio, rate):
        if rate != sr:
            n = int(len(audio) * sr / rate)
            audio = np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio)
        audio = np.asarray(audio, dtype=np.float32)
        return audio if audio.ndim == 2 else np.stack([audio, audio], axis=1)

    gap = np.zeros((int(GAP_S * sr), 2), dtype=np.float32)
    opening, *stories, closing = [stereo(a, r) for a, r in voiced]
    clip = [stereo(*jingles["intro"]), gap, opening, gap]
    for i, story in enumerate(stories):
        if i:
            clip += [gap, stereo(*jingles["separator"]), gap]
        clip.append(story)
    clip += [gap, closing, gap, stereo(*jingles["outro"])]
    return np.concatenate(clip), sr


def build_segment(writer: RJWriter, voice, host, tracks: list[dict], with_weather: bool) -> dict | None:
    """Everything for one bulletin: fetch news (feeds + web search about the queue's artists) and the
    weather, write it in parts, voice each part, and wrap it in the bulletin's jingles.
    Returns {"line", "audio", "sr", "items", "seconds"}, or None if there's no news or no jingles."""
    jingles = pieces(host)
    if not jingles:
        return None
    pool = feed_items(host.key)
    # Up to one story about the next song's artist (the writer is told so); the rest is general news.
    artists = [tracks[1]["artists"][0]["name"]] if len(tracks) > 1 else []
    try:
        pool = artist_items(writer, artists) + pool
    except Exception:
        pass  # the feeds are enough
    if not pool:
        return None
    upcoming = f'"{tracks[1]["name"]}" by {tracks[1]["artists"][0]["name"]}' if len(tracks) > 1 else None
    seg = write_segment(writer, pool, weather() if with_weather else None, artists, upcoming)
    voiced = [voice.synth(text) for text in [seg["opening"], *seg["stories"], seg["closing"]]]
    audio, sr = assemble(voiced, jingles)
    return {"line": seg["script"], "audio": audio, "sr": sr, "items": seg["items"], "seconds": len(audio) / sr}
