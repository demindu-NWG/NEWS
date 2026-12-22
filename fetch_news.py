#!/usr/bin/env python3
"""Fetch Sinhala news RSS feeds, drop gossip/clickbait, rank by how many
outlets cover the same story, and write site/news.json. Standard library only."""
import json, re, sys, html, urllib.request, datetime as dt
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

FEEDS = [  # name, url   (a dead feed is skipped, the rest still work)
    ("අද දෙරණ",        "https://sinhala.adaderana.lk/rss.php"),
    ("BBC සිංහල",      "https://feeds.bbci.co.uk/sinhala/rss.xml"),
    ("ලංකා පුවත්",      "https://sinhala.lankapuvath.lk/feed/"),
    ("දිනමිණ",         "https://www.dinamina.lk/feed/"),
    ("Newswire",       "https://sinhala.newswire.lk/feed/"),
    ("Lanka Truth",    "https://lankatruth.com/si/?feed=rss2"),
]
# Gossip / entertainment / clickbait words to drop
BLOCK = ["ගොසිප්", "නිළිය", "නළුවා", "නිළියක", "චිත්‍රපට", "ටෙලි", "සුරූපී", "විවාහ ජීවිත",
         "රූප", "වීඩියෝ බලන්න", "ඔබ විශ්වාස නොකරනු ඇත", "gossip", "actress", "actor", "celebrity"]
MAX_AGE_H, TOP_N = 30, 15
STOP = set("සහ ද වන ඇති බව යි එම මෙම ඒ සඳහා විසින් වෙත ලෙස අතර".split())

def tokens(t):
    return {w for w in re.findall(r"[඀-෿a-zA-Z0-9]+", t.lower()) if len(w) > 2 and w not in STOP}

def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 puwath-digest"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read()

def parse(xml_bytes, source):
    root, out = ET.fromstring(xml_bytes), []
    for it in root.iter("item"):
        g = lambda tag: (it.findtext(tag) or "").strip()
        title = html.unescape(g("title"))
        desc = re.sub(r"<[^>]+>", " ", html.unescape(g("description")))
        desc = re.sub(r"\s+", " ", desc).strip()
        try:
            when = parsedate_to_datetime(g("pubDate"))
            if when.tzinfo is None: when = when.replace(tzinfo=dt.timezone.utc)
        except Exception:
            when = dt.datetime.now(dt.timezone.utc)
        if title and g("link"):
            out.append(dict(title=title, summary=desc[:240], link=g("link"), source=source, when=when))
    return out

def main():
    now, items, status = dt.datetime.now(dt.timezone.utc), [], {}
    for name, url in FEEDS:
        try:
            got = parse(fetch(url), name); status[name] = len(got); items += got
        except Exception as e:
            status[name] = f"FAILED: {e}"
    print(status, file=sys.stderr)
    items = [i for i in items
             if (now - i["when"]).total_seconds() < MAX_AGE_H * 3600
             and not any(b in (i["title"] + i["summary"]).lower() for b in BLOCK)]
    # cluster: same story if title word overlap is high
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
        return len(srcs) * 10 - age_h * 0.3
    stories = []
    for c in sorted(clusters, key=score, reverse=True)[:TOP_N]:
        best = max(c["items"], key=lambda i: len(i["summary"]))
        stories.append(dict(title=c["items"][0]["title"], summary=best["summary"],
            sources=[dict(name=i["source"], link=i["link"]) for i in c["items"]],
            count=len({i["source"] for i in c["items"]}),
            when=max(i["when"] for i in c["items"]).isoformat()))
    json.dump(dict(generated=now.isoformat(), status=status, stories=stories),
              open("site/news.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"{len(stories)} stories written", file=sys.stderr)

if __name__ == "__main__":
    main()
