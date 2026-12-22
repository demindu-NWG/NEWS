#!/usr/bin/env python3
"""Build a multilingual, category-based news digest for GitHub Pages.

Uses public RSS/Atom feeds and Google News RSS search feeds. No API key or
third-party Python package is required. Translation tries Google's public
endpoint and then MyMemory; original text is retained if both are unavailable.
"""
from __future__ import annotations

import concurrent.futures
import datetime as dt
import email.utils
import html
import hashlib
import json
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
SITE = ROOT / "site"
SITE.mkdir(parents=True, exist_ok=True)

MAX_PER_FEED = 18
MAX_PER_CATEGORY = 9
MAX_TOTAL = 48
REQUEST_TIMEOUT = 16
TRANSLATION_TIMEOUT = 8
TRANSLATION_CACHE_FILE = ROOT / "translation_cache.json"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; DailyNewsDigest/2.0; +https://github.com/demindu-NWG/NEWS)",
    "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*;q=0.8",
    "Accept-Language": "si-LK,si;q=0.9,en-US;q=0.8,en;q=0.7",
}

CATEGORY_ORDER = ["Sri Lanka", "World", "Sports", "Technology", "Business", "Science"]


@dataclass(frozen=True)
class Feed:
    name: str
    url: str
    category: str
    kind: str = "rss"  # "google" feeds expose the real publisher in <source>.


def google_news_url(query: str, language: str = "en", country: str = "US") -> str:
    hl = "si" if language == "si" else "en-US"
    ceid = f"{country}:{language}"
    params = urllib.parse.urlencode({"q": query, "hl": hl, "gl": country, "ceid": ceid})
    return f"https://news.google.com/rss/search?{params}"


FEEDS: list[Feed] = [
    # Sri Lanka: native Sinhala feeds plus wider publisher coverage.
    Feed("BBC සිංහල", "https://feeds.bbci.co.uk/sinhala/rss.xml", "Sri Lanka"),
    Feed("Newswire Sinhala", "https://sinhala.newswire.lk/feed/", "Sri Lanka"),
    Feed("Daily Mirror", "https://www.dailymirror.lk/rss/breaking_news/108", "Sri Lanka"),
    Feed("Google News · ශ්‍රී ලංකා", google_news_url("Sri Lanka when:2d", "si", "LK"), "Sri Lanka", "google"),
    Feed("Google News · Sri Lanka publishers", google_news_url(
        '(site:adaderana.lk OR site:hirunews.lk OR site:newsfirst.lk OR site:dinamina.lk OR site:lankadeepa.lk OR site:dailymirror.lk) when:2d',
        "en", "LK"), "Sri Lanka", "google"),
    Feed("Google News · Sri Lanka English", google_news_url("Sri Lanka news when:2d", "en", "LK"), "Sri Lanka", "google"),

    # International headlines.
    Feed("BBC World", "https://feeds.bbci.co.uk/news/world/rss.xml", "World"),
    Feed("Al Jazeera", "https://www.aljazeera.com/xml/rss/all.xml", "World"),
    Feed("The Guardian · World", "https://www.theguardian.com/world/rss", "World"),
    Feed("Sky News · World", "https://feeds.skynews.com/feeds/rss/world.xml", "World"),
    Feed("Google News · World", google_news_url("world news when:2d", "en", "US"), "World", "google"),

    # Sport, with dedicated cricket coverage.
    Feed("BBC Sport", "https://feeds.bbci.co.uk/sport/rss.xml", "Sports"),
    Feed("Daily Mirror · Sports", "https://www.dailymirror.lk/rss/sports_headline/419", "Sports"),
    Feed("ESPNcricinfo", "https://www.espncricinfo.com/rss/content/story/feeds/0.xml", "Sports"),
    Feed("The Guardian · Sport", "https://www.theguardian.com/sport/rss", "Sports"),
    Feed("Google News · Sports", google_news_url("sports OR cricket OR football when:2d", "en", "US"), "Sports", "google"),

    # Technology, business and science.
    Feed("TechCrunch", "https://techcrunch.com/feed/", "Technology"),
    Feed("BBC · Business", "https://feeds.bbci.co.uk/news/business/rss.xml", "Business"),
    Feed("Google News · Business", google_news_url("business OR economy OR markets when:2d", "en", "US"), "Business", "google"),
    Feed("Google News · Technology", google_news_url("technology OR artificial intelligence OR tech when:2d", "en", "US"), "Technology", "google"),
    Feed("Google News · Science", google_news_url("science OR space OR research when:2d", "en", "US"), "Science", "google"),
]

BLOCK_TERMS = [
    "ගොසිප්", "නිළිය", "නළුවා", "නිළියක", "චිත්‍රපට", "ටෙලි", "සුරූපී",
    "විවාහ ජීවිත", "වීඩියෝ බලන්න", "ඔබ විශ්වාස නොකරනු ඇත",
    "gossip", "actress", "actor", "celebrity",
]
STOP_WORDS = set("සහ ද වන ඇති බව යි එම මෙම ඒ සඳහා විසින් වෙත ලෙස අතර the and for with from that this have has are was were into after about their its they you your our".split())


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def clean_text(value: str) -> str:
    value = html.unescape(value or "")
    parser = _TextExtractor()
    try:
        parser.feed(value)
        value = " ".join(parser.parts)
    except Exception:
        value = re.sub(r"<[^>]*>", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].split(":")[-1].lower()


def child_text(item: ET.Element, names: set[str]) -> str:
    for child in list(item):
        if local_name(child.tag) in names:
            text = "".join(child.itertext()).strip()
            if text:
                return text
    return ""


def parse_date(raw: str) -> dt.datetime:
    if raw:
        try:
            parsed = email.utils.parsedate_to_datetime(raw)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=dt.timezone.utc)
            return parsed.astimezone(dt.timezone.utc)
        except Exception:
            try:
                parsed = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=dt.timezone.utc)
                return parsed.astimezone(dt.timezone.utc)
            except Exception:
                pass
    return dt.datetime.now(dt.timezone.utc)


def valid_http_url(value: str) -> str:
    value = (value or "").strip()
    return value if value.startswith(("https://", "http://")) else ""


def image_from_item(item: ET.Element, summary_raw: str = "") -> str:
    """Find a publisher-provided thumbnail in common RSS media fields."""
    for node in item.iter():
        tag = local_name(node.tag)
        if tag == "img":
            candidate = valid_http_url(node.attrib.get("src", ""))
            if candidate:
                return candidate
        namespace = node.tag.lower()
        is_media_thumbnail = tag == "thumbnail" and "url" in node.attrib
        is_media_content = tag == "content" and any(marker in namespace for marker in ("mrss", "media"))
        if is_media_thumbnail or is_media_content:
            candidate = valid_http_url(node.attrib.get("url", ""))
            if candidate:
                return candidate
        if tag == "enclosure":
            mime = (node.attrib.get("type") or "").lower()
            candidate = valid_http_url(node.attrib.get("url", ""))
            if candidate and mime.startswith("image/"):
                return candidate
    # Some RSS publishers put a lead image directly inside description HTML.
    match = re.search(r"<img\b[^>]*?src=[\"']([^\"']+)[\"']", summary_raw or "", re.I)
    if match:
        return valid_http_url(html.unescape(match.group(1)))
    return ""


def parse_feed(xml_bytes: bytes, feed: Feed) -> list[dict[str, Any]]:
    root = ET.fromstring(xml_bytes)
    entries = [node for node in root.iter() if local_name(node.tag) in {"item", "entry"}]
    parsed: list[dict[str, Any]] = []
    for item in entries[:MAX_PER_FEED]:
        title = clean_text(child_text(item, {"title"}))
        link = ""
        for child in list(item):
            if local_name(child.tag) == "link":
                link = (child.attrib.get("href") or child.text or "").strip()
                if child.attrib.get("rel") == "alternate" or not child.attrib.get("rel"):
                    break
        # Prefer the richest feed-provided excerpt (some feeds include a short
        # description and a longer content:encoded field). The final preview is
        # still clipped to a short excerpt rather than copying a full article.
        summary_candidates = [
            "".join(child.itertext()).strip()
            for child in list(item)
            if local_name(child.tag) in {"description", "summary", "encoded", "content"}
        ]
        summary_raw = max(summary_candidates, key=len, default="")
        summary = clean_text(summary_raw)[:700]
        image_url = image_from_item(item, summary_raw)
        if not title or not link.startswith(("http://", "https://")):
            continue

        source_tag = child_text(item, {"source"})
        source = source_tag if feed.kind == "google" and source_tag else feed.name
        date_raw = child_text(item, {"pubdate", "published", "updated", "date", "issued"})
        parsed.append({
            "title": title,
            "summary": summary or title,
            "link": link,
            "source": source,
            "category": feed.category,
            "image_url": image_url,
            "when": parse_date(date_raw),
        })
    return parsed


def fetch_bytes(url: str) -> bytes:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as response:
        content_type = (response.headers.get("Content-Type") or "").lower()
        data = response.read()
        if "html" in content_type and not data.lstrip().startswith(b"<?xml"):
            # Some feeds are served as text/html despite containing valid XML;
            # parsing below is the final test, so do not reject on MIME alone.
            pass
        return data


def fetch_feed(feed: Feed) -> tuple[Feed, list[dict[str, Any]], str]:
    try:
        items = parse_feed(fetch_bytes(feed.url), feed)
        if not items:
            return feed, [], "EMPTY"
        return feed, items, f"OK · {len(items)}"
    except Exception as exc:
        return feed, [], f"FAILED · {type(exc).__name__}: {str(exc)[:100]}"


def has_sinhala(text: str) -> bool:
    return bool(re.search(r"[\u0D80-\u0DFF]", text or ""))


def tokens(text: str) -> set[str]:
    return {
        word for word in re.findall(r"[\u0D80-\u0DFFa-zA-Z0-9]+", (text or "").lower())
        if len(word) > 2 and word not in STOP_WORDS
    }


def jaccard(a: set[str], b: set[str]) -> float:
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def cluster_stories(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    clusters: list[dict[str, Any]] = []
    for item in sorted(items, key=lambda row: row["when"], reverse=True):
        item_tokens = tokens(item["title"])
        best_cluster = None
        best_similarity = 0.0
        for cluster in clusters:
            if cluster["category"] != item["category"]:
                continue
            similarity = jaccard(item_tokens, cluster["tokens"])
            if similarity >= 0.42 and similarity > best_similarity:
                best_cluster = cluster
                best_similarity = similarity
        if best_cluster is not None:
            # Avoid repeated copies of the same publisher's same link.
            key = (item["source"].casefold(), item["link"])
            existing = {(entry["source"].casefold(), entry["link"]) for entry in best_cluster["items"]}
            if key not in existing:
                best_cluster["items"].append(item)
                best_cluster["tokens"] |= item_tokens
        else:
            clusters.append({"category": item["category"], "tokens": item_tokens, "items": [item]})
    return clusters


_TRANSLATION_CACHE: dict[str, str] = {}
_PROVIDER_FAILURES = {"google": 0, "mymemory": 0}
_DISABLED_PROVIDERS: set[str] = set()


def load_translation_cache() -> None:
    try:
        raw = json.loads(TRANSLATION_CACHE_FILE.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            _TRANSLATION_CACHE.update({str(k): str(v) for k, v in raw.items() if isinstance(v, str)})
    except (OSError, json.JSONDecodeError):
        pass


def save_translation_cache() -> None:
    try:
        # Keep the cache bounded; newest insertions are retained.
        if len(_TRANSLATION_CACHE) > 5000:
            recent = list(_TRANSLATION_CACHE.items())[-5000:]
            _TRANSLATION_CACHE.clear()
            _TRANSLATION_CACHE.update(recent)
        TRANSLATION_CACHE_FILE.write_text(
            json.dumps(_TRANSLATION_CACHE, ensure_ascii=False), encoding="utf-8"
        )
    except OSError as exc:
        print(f"Could not save translation cache: {exc}", file=sys.stderr)


def _google_translate(text: str, target_language: str) -> str:
    params = urllib.parse.urlencode({
        "client": "gtx", "sl": "auto", "tl": target_language,
        "dt": "t", "ie": "UTF-8", "oe": "UTF-8", "q": text[:900],
    })
    url = f"https://translate.googleapis.com/translate_a/single?{params}"
    request = urllib.request.Request(url, headers={
        **HEADERS, "Accept": "application/json,text/plain,*/*",
        "Referer": "https://translate.google.com/",
    })
    with urllib.request.urlopen(request, timeout=TRANSLATION_TIMEOUT) as response:
        data = json.loads(response.read().decode("utf-8"))
    translated = "".join(
        part[0] for part in (data[0] or [])
        if isinstance(part, list) and part and isinstance(part[0], str)
    ).strip()
    return translated


def _mymemory_translate(text: str, target_language: str) -> str:
    source_language = "si" if has_sinhala(text) else "en"
    pair = f"{source_language}|{target_language}"
    # MyMemory accepts shorter query strings reliably; split longer RSS excerpts.
    chunks: list[str] = []
    remaining = text.strip()
    while remaining:
        if len(remaining) <= 420:
            chunks.append(remaining)
            break
        cut = remaining.rfind(" ", 0, 420)
        if cut < 220:
            cut = 420
        chunks.append(remaining[:cut].strip())
        remaining = remaining[cut:].strip()

    translated_chunks: list[str] = []
    for chunk in chunks:
        params = urllib.parse.urlencode({"q": chunk, "langpair": pair})
        request = urllib.request.Request(
            f"https://api.mymemory.translated.net/get?{params}", headers=HEADERS
        )
        with urllib.request.urlopen(request, timeout=TRANSLATION_TIMEOUT) as response:
            data = json.loads(response.read().decode("utf-8"))
        if int(data.get("responseStatus", 200)) != 200:
            raise ValueError(f"MyMemory status {data.get('responseStatus')}")
        translated = str((data.get("responseData") or {}).get("translatedText") or "").strip()
        if not translated or translated.casefold() == chunk.casefold():
            raise ValueError("No translated text returned")
        translated_chunks.append(html.unescape(translated))
        if len(chunks) > 1:
            time.sleep(0.25)
    return " ".join(translated_chunks)


def translate_text(text: str, target_language: str) -> str | None:
    text = (text or "").strip()
    if not text:
        return ""
    if (target_language == "si" and has_sinhala(text)) or (target_language == "en" and not has_sinhala(text)):
        return text
    cache_key = hashlib.sha256((target_language + "\0" + text).encode("utf-8")).hexdigest()
    cached = _TRANSLATION_CACHE.get(cache_key)
    if cached:
        return cached

    # Use Google Translate first, then MyMemory. A small circuit breaker avoids
    # spending minutes retrying a provider that is currently unavailable.
    providers = (("google", _google_translate, 2), ("mymemory", _mymemory_translate, 1))
    for provider_name, provider, attempts in providers:
        if provider_name in _DISABLED_PROVIDERS:
            continue
        for attempt in range(attempts):
            try:
                translated = provider(text, target_language)
                if translated:
                    _TRANSLATION_CACHE[cache_key] = translated
                    _PROVIDER_FAILURES[provider_name] = 0
                    time.sleep(0.16)
                    return translated
                raise ValueError("Empty translation")
            except Exception as exc:
                _PROVIDER_FAILURES[provider_name] += 1
                print(
                    f"Translation provider {provider_name} failed ({target_language}): "
                    f"{type(exc).__name__}: {str(exc)[:90]}",
                    file=sys.stderr,
                )
                if _PROVIDER_FAILURES[provider_name] >= 2:
                    _DISABLED_PROVIDERS.add(provider_name)
                    print(f"Translation provider {provider_name} temporarily disabled for this run", file=sys.stderr)
                    break
                time.sleep(0.35 * (attempt + 1))
    return None


def score_cluster(cluster: dict[str, Any], now: dt.datetime) -> float:
    newest = max(item["when"] for item in cluster["items"])
    hours_old = max(0.0, (now - newest).total_seconds() / 3600)
    source_count = len({item["source"].casefold() for item in cluster["items"]})
    recency_score = max(0.0, 24.0 - hours_old) / 24.0 * 8.0
    return source_count * 12.0 + recency_score


def make_story(cluster: dict[str, Any], now: dt.datetime) -> dict[str, Any]:
    entries = sorted(cluster["items"], key=lambda row: row["when"], reverse=True)
    title_entry = entries[0]
    summary_entry = max(entries, key=lambda row: len(row["summary"] or ""))
    raw_title = (title_entry["title"] or "")[:260]
    raw_summary = (summary_entry["summary"] or raw_title)[:650]

    # Avoid translating the same text twice when the RSS description repeats the headline.
    def translated_pair(raw: str) -> tuple[str | None, str | None]:
        if has_sinhala(raw):
            return raw, translate_text(raw, "en")
        return translate_text(raw, "si"), raw

    title_si, title_en = translated_pair(raw_title)
    if raw_summary.strip() == raw_title.strip():
        summary_si, summary_en = title_si, title_en
    else:
        summary_si, summary_en = translated_pair(raw_summary)

    translation_detail = {
        "si": {"title": bool(title_si), "summary": bool(summary_si)},
        "en": {"title": bool(title_en), "summary": bool(summary_en)},
    }
    title_si = title_si or raw_title
    title_en = title_en or raw_title
    summary_si = summary_si or raw_summary
    summary_en = summary_en or raw_summary

    unique_sources: dict[str, dict[str, str]] = {}
    for entry in entries:
        key = entry["source"].casefold()
        unique_sources.setdefault(key, {"name": entry["source"], "link": entry["link"]})

    newest = max(entry["when"] for entry in entries)
    source_count = len(unique_sources)
    image_url = next((entry.get("image_url") for entry in entries if entry.get("image_url")), "")
    return {
        "id": hashlib.sha1((cluster["category"] + "\0" + raw_title.casefold()).encode("utf-8")).hexdigest()[:12],
        "category": cluster["category"],
        "title": title_si,
        "title_en": title_en,
        "summary": summary_si,
        "summary_en": summary_en,
        "original_title": raw_title,
        "original_summary": raw_summary,
        "image_url": image_url,
        "translation": {
            "si": bool(translation_detail["si"]["title"] and translation_detail["si"]["summary"]),
            "en": bool(translation_detail["en"]["title"] and translation_detail["en"]["summary"]),
        },
        "translation_detail": translation_detail,
        "sources": list(unique_sources.values()),
        "count": source_count,
        "score": round(score_cluster(cluster, now), 2),
        "when": newest.isoformat(),
    }


def main() -> int:
    load_translation_cache()
    now = dt.datetime.now(dt.timezone.utc)
    all_items: list[dict[str, Any]] = []
    statuses: dict[str, str] = {}

    # Fetch feeds concurrently so one slow publisher cannot delay the whole run.
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        futures = [pool.submit(fetch_feed, feed) for feed in FEEDS]
        for future in concurrent.futures.as_completed(futures):
            feed, items, status = future.result()
            statuses[feed.name] = status
            all_items.extend(items)

    # Remove obvious low-value celebrity/gossip stories, but do not filter broad topics.
    all_items = [
        item for item in all_items
        if not any(term in (item["title"] + " " + item["summary"]).casefold() for term in BLOCK_TERMS)
    ]

    clusters = cluster_stories(all_items)
    ranked = sorted(clusters, key=lambda group: score_cluster(group, now), reverse=True)

    # Keep representation across categories instead of allowing one topic to fill the page.
    selected: list[dict[str, Any]] = []
    category_counts = {category: 0 for category in CATEGORY_ORDER}
    for cluster in ranked:
        category = cluster["category"]
        if category_counts.get(category, 0) >= MAX_PER_CATEGORY:
            continue
        selected.append(cluster)
        category_counts[category] = category_counts.get(category, 0) + 1
        if len(selected) >= MAX_TOTAL:
            break

    stories = [make_story(cluster, now) for cluster in selected]
    stories.sort(key=lambda story: (story["score"], story["when"]), reverse=True)
    save_translation_cache()

    successful_feeds = sum(1 for status in statuses.values() if status.startswith("OK"))
    for feed_name in sorted(statuses):
        print(f"[{feed_name}] {statuses[feed_name]}", file=sys.stderr)
    payload = {
        "generated": now.isoformat(),
        "timezone": "Asia/Colombo",
        "total_items_collected": len(all_items),
        "active_feeds": successful_feeds,
        "feed_count": len(FEEDS),
        "categories": CATEGORY_ORDER,
        "status": statuses,
        "stories": stories,
    }
    target = SITE / "news.json"
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Collected {len(all_items)} items from {successful_feeds}/{len(FEEDS)} feeds; wrote {len(stories)} stories to {target}")
    return 0 if stories else 1


if __name__ == "__main__":
    raise SystemExit(main())
