#!/usr/bin/env python3
"""Rebuild index.html from the NBC Sports YouTube feed.

Keeps only full-match Premier League highlights whose titles show no score,
remembers every video it has seen in videos.json, and groups the page by matchweek.

Usage:
  python3 update.py                    fetch the live feed
  python3 update.py --from-file F.txt  read a saved/pasted copy of the feed instead
"""
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "videos.json"
OUT = ROOT / "index.html"

# Add more channels here. The id is the channel ID that starts with UC.
CHANNELS = [{"name": "NBC Sports", "id": "UCqZQlzSHbVJrwrn5XvzrzcA"}]

NS = {
    "a": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
    "m": "http://search.yahoo.com/mrss/",
}
SCORE = re.compile(r"\d+\s*[-–]\s*\d+")
MATCHWEEK = re.compile(r"Matchweek\s+(\d+)", re.I)


def fetch(channel_id):
    url = "https://www.youtube.com/feeds/videos.xml?channel_id=" + channel_id
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (highlights-hub)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8")


def parse(text, channel_name):
    """Return spoiler-free full-match highlight videos found in feed text."""
    if "<feed" not in text:
        raise ValueError("no <feed> element found")
    root = ET.fromstring(text[text.index("<feed"):])
    found = []
    for e in root.findall("a:entry", NS):
        title = (e.findtext("a:title", "", NS) or "").strip()
        low = title.lower()
        if "premier league highlights" not in low or "|" not in title:
            continue  # not a full-match highlights video
        if SCORE.search(title):
            continue  # title shows a score
        desc = e.findtext("m:group/m:description", "", NS) or ""
        mw = MATCHWEEK.search(desc)
        found.append({
            "id": e.findtext("yt:videoId", "", NS),
            "title": title,
            "match": title.split("|")[0].strip().replace(" v. ", " v ").replace(" vs. ", " v "),
            "mw": int(mw.group(1)) if mw else None,
            "published": e.findtext("a:published", "", NS),
            "channel": channel_name,
        })
    return found


def load():
    if DATA.exists():
        return {v["id"]: v for v in json.loads(DATA.read_text(encoding="utf-8"))}
    return {}


def iso(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def utc_text(s, fmt):
    return iso(s).astimezone(timezone.utc).strftime(fmt)


def render(videos):
    weeks = {}
    for v in videos:
        weeks.setdefault(v["mw"], []).append(v)
    order = sorted((w for w in weeks if w is not None), reverse=True)
    if None in weeks:
        order.append(None)
    parts = []
    for w in order:
        vids = sorted(weeks[w], key=lambda v: v["published"], reverse=True)
        earliest = vids[-1]["published"]
        label = "Matchweek %d" % w if w is not None else "Other highlights"
        sub = ""
        if w is not None:
            sub = ('Starts <time data-fmt="day" datetime="%s">%s</time> &middot; %d %s'
                   % (earliest, utc_text(earliest, "%a, %b %d"), len(vids),
                      "match" if len(vids) == 1 else "matches"))
        cards = []
        for v in vids:
            cards.append(
                '<article class="match"><div class="match-head"><h3>%s</h3></div>'
                '<div class="row"><div class="t"><div class="title">%s</div>'
                '<div class="meta">%s &middot; <time data-fmt="full" datetime="%s">%s UTC</time></div></div>'
                '<a class="watch" href="https://www.youtube.com/watch?v=%s" target="_blank" rel="noopener" '
                'aria-label="Watch on YouTube: %s">Watch</a></div></article>'
                % (escape(v["match"]), escape(v["title"]), escape(v["channel"]), v["published"],
                   utc_text(v["published"], "%a, %b %d, %H:%M"), escape(v["id"]), escape(v["match"])))
        parts.append('<section class="week"><div class="week-head"><h2>%s</h2><span>%s</span></div>%s</section>'
                     % (label, sub, "".join(cards)))
    newest = max((v["published"] for v in videos), default=None)
    latest = ('Latest video posted <time data-fmt="full" datetime="%s">%s UTC</time>.'
              % (newest, utc_text(newest, "%a, %b %d, %H:%M"))) if newest else "No videos yet."
    body = "".join(parts) or '<p class="later">No highlights found yet.</p>'
    return TEMPLATE.replace("{{BODY}}", body).replace("{{LATEST}}", latest)


def main():
    args = sys.argv[1:]
    videos = load()
    new = 0
    sources = []
    if "--from-file" in args:
        path = Path(args[args.index("--from-file") + 1])
        sources.append((CHANNELS[0]["name"], lambda: path.read_text(encoding="utf-8")))
    else:
        for c in CHANNELS:
            sources.append((c["name"], lambda cid=c["id"]: fetch(cid)))
    for name, getter in sources:
        try:
            for v in parse(getter(), name):
                if v["id"] and v["id"] not in videos:
                    videos[v["id"]] = v
                    new += 1
        except Exception as ex:  # keep the page as it was if a fetch fails
            print("Could not read %s: %s" % (name, ex), file=sys.stderr)
    ordered = sorted(videos.values(), key=lambda v: v["published"], reverse=True)
    DATA.write_text(json.dumps(ordered, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    OUT.write_text(render(ordered), encoding="utf-8")
    print("%d new video(s), %d total." % (new, len(ordered)))


TEMPLATE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Highlights Hub</title>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@600;700&family=Barlow:wght@400;500;600&display=swap">
<style>
:root{--bg:#f3f5ee;--surface:#fff;--surface-2:#e6ebdd;--fg:#15251a;--muted:#55665a;--line:#c9d2bf;--turf:#1f5c37;--turf-ink:#fff;--flag:#e0a800;
--font-display:"Barlow Condensed","Arial Narrow",sans-serif;--font-body:"Barlow",system-ui,sans-serif;color-scheme:light}
@media (prefers-color-scheme:dark){:root{--bg:#0f1a13;--surface:#16251b;--surface-2:#1d3024;--fg:#eef3e8;--muted:#9fb2a3;--line:#2d4535;--turf:#3f9a63;--turf-ink:#07140b;--flag:#f0bd2b;color-scheme:dark}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font-family:var(--font-body);font-size:16px;line-height:1.5;
padding:24px max(16px,env(safe-area-inset-right,0px)) 56px max(16px,env(safe-area-inset-left,0px))}
.wrap{max-width:860px;margin:0 auto;display:flex;flex-direction:column;gap:24px}
h1,h2,h3{font-family:var(--font-display);font-weight:700;text-transform:uppercase;letter-spacing:.02em;margin:0}
h1{font-size:clamp(2.4rem,8vw,3.8rem);line-height:.95}
.lede{color:var(--muted);max-width:60ch;margin:12px 0 0}
.kicker{font-family:var(--font-display);font-weight:600;letter-spacing:.12em;text-transform:uppercase;font-size:.85rem;color:var(--turf);margin-bottom:6px}
.list{display:flex;flex-direction:column;gap:32px}
.week{display:flex;flex-direction:column;gap:12px}
.week-head{display:flex;align-items:baseline;justify-content:space-between;gap:4px 16px;flex-wrap:wrap;border-bottom:2px solid var(--fg);padding-bottom:6px}
.week-head h2{font-size:clamp(1.7rem,6vw,2.3rem);line-height:1}
.week-head span{color:var(--muted);font-size:.9rem}
.match{background:var(--surface);border:1px solid var(--line);border-radius:10px;overflow:hidden}
.match-head{background:var(--turf);color:var(--turf-ink);padding:12px 16px}
.match-head h3{font-size:clamp(1.4rem,5vw,1.9rem);line-height:1.05;overflow-wrap:anywhere}
.row{display:grid;grid-template-columns:1fr auto;gap:8px 16px;align-items:center;padding:14px 16px}
.t{min-width:0}.title{font-weight:600;overflow-wrap:anywhere}
.meta{color:var(--muted);font-size:.86rem}
.watch{font:inherit;font-weight:600;text-decoration:none;background:var(--fg);color:var(--bg);padding:9px 16px;border-radius:6px;white-space:nowrap}
.watch:hover{background:var(--turf);color:var(--turf-ink)}
.watch:focus-visible,.chan:focus-visible{outline:3px solid var(--flag);outline-offset:2px}
.chans{display:flex;gap:8px;flex-wrap:wrap}
.chan{color:var(--fg);text-decoration:none;border:1px solid var(--line);background:var(--surface);padding:8px 14px;border-radius:6px;font-weight:500}
.chan:hover{border-color:var(--turf)}
.later,.foot{color:var(--muted);font-size:.85rem}
.foot{border-top:1px solid var(--line);padding-top:16px;max-width:70ch}.foot p{margin:0 0 8px}
@media (max-width:520px){.row{grid-template-columns:1fr}.watch{text-align:center}}
</style></head><body><div class="wrap">
<header><div class="kicker">Premier League 2026-27</div><h1>Highlights Hub</h1>
<p class="lede">Full-match highlights from NBC Sports, grouped by matchweek with the newest week first. No scores shown anywhere. Tap Watch to open a match on YouTube.</p></header>
<main class="list">{{BODY}}</main>
<section><div class="chans">
<a class="chan" href="https://www.youtube.com/@premierleague/videos" target="_blank" rel="noopener">Premier League</a>
<a class="chan" href="https://www.youtube.com/@SkySportsPremierLeague/videos" target="_blank" rel="noopener">Sky Sports Premier League</a>
<a class="chan" href="https://www.youtube.com/@NBCSports/videos" target="_blank" rel="noopener">NBC Sports (all videos)</a>
</div></section>
<div class="foot"><p>Only full-match highlights whose titles show no score are listed. YouTube's own video page may still show scores in related videos or comments.</p>
<p>{{LATEST}} The page checks for new videos every couple of hours. Times are shown in your local time zone.</p></div>
</div>
<script>
(function(){
  var f={full:{weekday:"short",month:"short",day:"numeric",hour:"numeric",minute:"2-digit",timeZoneName:"short"},day:{weekday:"short",month:"short",day:"numeric"}};
  document.querySelectorAll("time[data-fmt]").forEach(function(t){
    try{t.textContent=new Date(t.getAttribute("datetime")).toLocaleString(undefined,f[t.dataset.fmt]);}catch(e){}
  });
})();
</script></body></html>
"""

if __name__ == "__main__":
    main()
