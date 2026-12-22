#!/usr/bin/env python3
"""Fetch Sinhala news RSS feeds, drop gossip/clickbait, rank by how many
outlets cover the same story, and write site/news.json. Standard library only."""
import json, re, sys, html, urllib.request, urllib.parse, datetime as dt
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

# Direct RSS + Google News RSS fallback for sites that block cloud IPs (403)
FEEDS = [
    ("අද දෙරණ",     "https://sinhala.adaderana.lk/rss.php",        "site:sinhala.adaderana.lk"),
    ("BBC සිංහල",   "https://feeds.bbci.co.uk/sinhala/rss.xml",    None),
    ("දිනමිණ",      "https://www.dinamina.lk/feed/",               "site:dinamina.lk"),
    ("හිරු නිව්ස්",   "https://hirunews.lk",     "site:hirunews.lk"),
    ("ලංකා පුවත්",   "https://sinhala.lankapuvath.lk/feed/",        "site:sinhala.lankapuvath.lk"),
    ("Newswire",    "https://sinhala.newswire.lk/feed/",           None),
    ("Lanka Truth", "https://lankatruth.com/si/?feed=rss2",        None),
]

BLOCK = ["ගොසිප්", "නිළිය", "නළුවා", "නිළියක", "චිත්‍රපට", "ටෙලි", "සුරූපී", "විවාහ ජීවිත",
         "වීඩියෝ බලන්න", "ඔබ විශ්වාස නොකරනු ඇත", "gossip", "actress", "actor", "celebrity"]
MAX_AGE_H, TOP_N = 72, 25
STOP = set("සහ ද වන ඇති බව යි එම මෙම ඒ සඳහා විසින් වෙත ලෙස අතර".split())

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
    "Accept-Language": "si,en-US;q=0.9,en;q=0.8"
}

def tokens(t):
    return {w for w in re.findall(r"[඀-෿a-zA-Z0-9]+", t.lower()) if len(w) > 2 and w not in STOP}

def fetch(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read()

def gnews_url(query):
    q = urllib.parse.quote(query)
    return f"https://google.com{q}&hl=si&gl=LK&ceid=LK:si"

def parse(xml_bytes, source, is_gnews=False):
    root, out = ET.fromstring(xml_bytes), []
    for it in root.iter("item"):
        g = lambda tag: (it.findtext(tag) or "").strip()
        title = html.unescape(g("title"))
        if is_gnews and " - " in title:
            title = title.rsplit(" - ", 1)[0].strip()
        desc = re.sub(r"<[^>]+>", " ", html.unescape(g("description")))
        desc = re.sub(r"\s+", " ", desc).strip()
        if is_gnews or not desc:
            desc = title
        try:
            when = parsedate_to_datetime(g("pubDate"))
            if when.tzinfo is None:
                when = when.replace(tzinfo=dt.timezone.utc)
        except Exception:
            when = dt.datetime.now(dt.timezone.utc)
        if title and g("link"):
            out.append(dict(title=title, summary=desc[:240], link=g("link"), source=source, when=when))
    return out

def main():
    now, items, status = dt.datetime.now(dt.timezone.utc), [], {}
    for name, url, fallback_query in FEEDS:
        try:
            got = parse(fetch(url), name)
            status[name] = f"Direct: {len(got)}"
            items += got
        except Exception as e:
            if fallback_query:
                try:
                    got = parse(fetch(gnews_url(fallback_query)), name, is_gnews=True)
                    status[name] = f"GNews: {len(got)}"
                    items += got
                except Exception as e2:
                    status[name] = f"FAILED: {e2}"
            else:
                status[name] = f"FAILED: {e}"
    print(status, file=sys.stderr)

    items = [i for i in items
             if (now - i["when"]).total_seconds() < MAX_AGE_H * 3600
             and not any(b in (i["title"] + i["summary"]).lower() for b in BLOCK)]

    clusters = []
    for i in sorted(items, key=lambda x: x["when"], reverse=True):
        ti = tokens(i["title"])
        for c in clusters:
            u = ti | c["tok"]
            if u and len(ti & c["tok"]) / len(u) >= 0.35:
                c["items"].append(i); c["tok"] |= ti; break
        else:
            clusters.append(dict(tok=ti, items=[i]))

    def score(c):
        srcs = {i["source"] for i in c["items"]}
        age_h = (now - max(i["when"] for i in c["items"])).total_seconds() / 3600
        return len(srcs) * 10 - age_h * 0.2

    stories = []
    for c in sorted(clusters, key=score, reverse=True)[:TOP_N]:
        best = max(c["items"], key=lambda i: len(i["summary"]))
        stories.append(dict(
            title=c["items"][0]["title"],
            summary=best["summary"],
            sources=[dict(name=i["source"], link=i["link"]) for i in c["items"]],
            count=len({i["source"] for i in c["items"]}),
            when=max(i["when"] for i in c["items"]).isoformat()
        ))

    json.dump(dict(generated=now.isoformat(), status=status, stories=stories),
              open("site/news.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"{len(stories)} stories written", file=sys.stderr)

if __name__ == "__main__":
    main()
