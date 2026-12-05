#!/usr/bin/env python3
"""Rebuild index.html from YouTube channel feeds.

Reads the NBC Sports feed (Premier League) and the CBS Sports Golazo feed (Serie A, EFL
Championship, UEFA competitions and more). Keeps only full-match highlights whose titles
show no score, remembers everything it has seen in videos.json, and writes a page with
one tab per competition.

Usage:
  python3 update.py                                       fetch the live feeds
  python3 update.py --from-file F.txt --channel "NBC Sports"   read a saved copy of one feed
"""
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "videos.json"
OUT = ROOT / "index.html"

NS = {
    "a": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
    "m": "http://search.yahoo.com/mrss/",
}
SCORE = re.compile(r"\d+\s*[-–]\s*\d+")
MATCHWEEK = re.compile(r"Matchweek\s+(\d+)", re.I)
GOLAZO = re.compile(
    r"^(?P<a>.+?)\s+vs\.?\s+(?P<b>.+?):\s*(?:Extended\s+)?Highlights\s*\|\s*(?P<league>[^|]+?)\s*\|\s*CBS Sports Golazo\s*$",
    re.I)

# Competition names, with the short names YouTube titles tend to use.
ALIASES = {
    "laliga": "La Liga", "la liga": "La Liga",
    "ucl": "UEFA Champions League", "champions league": "UEFA Champions League",
    "uefa champions league": "UEFA Champions League",
    "uel": "UEFA Europa League", "europa league": "UEFA Europa League", "uefa europa league": "UEFA Europa League",
    "uecl": "UEFA Conference League", "conference league": "UEFA Conference League",
    "uefa conference league": "UEFA Conference League",
}


def canon(name):
    """Map a competition name from a title to its tab name, e.g. 'UCL League Phase MD 5' -> 'UEFA Champions League'."""
    name = name.strip()
    low = name.lower()
    if low in ALIASES:
        return ALIASES[low]
    for prefix, full in (("ucl", "UEFA Champions League"), ("champions league", "UEFA Champions League"),
                         ("uefa champions league", "UEFA Champions League"),
                         ("uecl", "UEFA Conference League"), ("conference league", "UEFA Conference League"),
                         ("uefa conference league", "UEFA Conference League"),
                         ("uel", "UEFA Europa League"), ("europa league", "UEFA Europa League"),
                         ("uefa europa league", "UEFA Europa League")):
        if low.startswith(prefix + " "):
            return full  # stage names such as 'League Phase MD 5' or 'Knockout Playoffs' are dropped
    return name


def nice_match(a, b):
    return "%s v %s" % (a.strip(), b.strip())


def parse_nbc(entry, title, desc):
    """NBC Sports titles look like 'Team v. Team | PREMIER LEAGUE HIGHLIGHTS | 12/5/2026'."""
    if "premier league highlights" not in title.lower() or "|" not in title:
        return None
    mw = MATCHWEEK.search(desc)
    return {
        "league": "Premier League",
        "match": title.split("|")[0].strip().replace(" v. ", " v ").replace(" vs. ", " v "),
        "mw": int(mw.group(1)) if mw else None,
    }


def parse_golazo(entry, title, desc):
    """Golazo titles look like 'Team vs. Team: Extended Highlights | Serie A | CBS Sports Golazo'."""
    m = GOLAZO.match(title)
    if not m:
        return None
    return {"league": canon(m.group("league")), "match": nice_match(m.group("a"), m.group("b")), "mw": None}


def parse_espn(entry, title, desc):
    """ESPN FC titles look like 'Team vs. Team | LALIGA Highlights | ESPN FC' (La Liga) or
    'FA Cup 2nd Round: Team vs. Team | Full Highlights | ESPN FC' (FA Cup).
    A short lead-in before an emoji ('LATE GAME DRAMA \U0001F440 Team vs. Team') is dropped."""
    parts = [p.strip() for p in title.split("|")]
    if len(parts) != 3 or not parts[2].lower().startswith("espn fc"):
        return None
    m = re.match(r"^(LALIGA|La Liga|FA Cup|Full)\s+Highlights$", parts[1], re.I)
    if not m:
        return None
    league = "FA Cup" if m.group(1).lower() in ("fa cup", "full") else "La Liga"
    if league == "FA Cup" and "fa cup" not in (parts[0] + " " + parts[1]).lower():
        return None
    head = re.split(r"[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F]+\s*", parts[0])[-1].strip()
    if league == "FA Cup" and ":" in head:
        head = head.split(":", 1)[1].strip()  # drop 'FA Cup 2nd Round:' style lead-ins
    t = re.match(r"^(.+?)\s+vs\.?\s+(.+)$", head)
    if not t or len(t.group(1).split()) > 4 or len(t.group(2).split()) > 4:
        return None
    return {"league": league, "match": nice_match(t.group(1), t.group(2)), "mw": None}


# Add more channels here. The id is the channel ID that starts with UC.
CHANNELS = [
    {"name": "NBC Sports", "id": "UCqZQlzSHbVJrwrn5XvzrzcA", "parser": parse_nbc},
    {"name": "CBS Sports Golazo", "id": "UCET00YnetHT7tOpu12v8jxg", "parser": parse_golazo},
    {"name": "ESPN FC", "id": "UC6c1z7bA__85CIWZ_jpCK-Q", "parser": parse_espn},
]

LEAGUE_ORDER = ["Premier League", "FA Cup", "UEFA Champions League", "UEFA Europa League",
                "UEFA Conference League", "La Liga", "Serie A", "EFL Championship"]


def fetch(channel_id):
    url = "https://www.youtube.com/feeds/videos.xml?channel_id=" + channel_id
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (highlights-hub)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8")


def parse(text, channel):
    """Return (kept videos, skipped titles) for one channel's feed text."""
    if "<feed" not in text:
        raise ValueError("no <feed> element found")
    root = ET.fromstring(text[text.index("<feed"):])
    kept, skipped = [], []
    for e in root.findall("a:entry", NS):
        title = (e.findtext("a:title", "", NS) or "").strip()
        desc = e.findtext("m:group/m:description", "", NS) or ""
        info = channel["parser"](e, title, desc)
        if info is None or SCORE.search(title):
            skipped.append(title)  # not a full-match highlight, or the title shows a score
            continue
        info.update({
            "id": e.findtext("yt:videoId", "", NS),
            "title": title,
            "published": e.findtext("a:published", "", NS),
            "channel": channel["name"],
        })
        kept.append(info)
    return kept, skipped


def load():
    if DATA.exists():
        videos = {}
        for v in json.loads(DATA.read_text(encoding="utf-8")):
            v.setdefault("league", "Premier League")  # older entries were all Premier League
            videos[v["id"]] = v
        return videos
    return {}


def render(videos):
    data = json.dumps(videos, ensure_ascii=True, separators=(",", ":")).replace("</", "<\\/")
    return TEMPLATE.replace("{{DATA}}", data).replace("{{ORDER}}", json.dumps(LEAGUE_ORDER))


def main():
    args = sys.argv[1:]
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    videos = load()
    new = 0
    sources = []
    if "--from-file" in args:
        path = Path(args[args.index("--from-file") + 1])
        name = args[args.index("--channel") + 1] if "--channel" in args else CHANNELS[0]["name"]
        ch = next(c for c in CHANNELS if c["name"] == name)
        sources.append((ch, lambda: path.read_text(encoding="utf-8")))
    else:
        for c in CHANNELS:
            sources.append((c, lambda cid=c["id"]: fetch(cid)))
    for ch, getter in sources:
        try:
            kept, skipped = parse(getter(), ch)
        except Exception as ex:  # keep the page as it was if a fetch fails
            print("Could not read %s: %s" % (ch["name"], ex), file=sys.stderr)
            continue
        added = 0
        for v in kept:
            if v["id"] and v["id"] not in videos:
                videos[v["id"]] = v
                added += 1
        new += added
        print("%s: %d kept (%d new), %d skipped" % (ch["name"], len(kept), added, len(skipped)))
        # Show skipped titles that mention highlights, with digits masked so no score reaches the log.
        for t in [t for t in skipped if "highlights" in t.lower()][:20]:
            print("  skipped: " + re.sub(r"\d", "#", t))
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
.tabs{display:flex;gap:6px;flex-wrap:wrap}
.tabs button{font:inherit;font-size:.92rem;font-weight:500;cursor:pointer;padding:7px 13px;border-radius:999px;border:1px solid var(--line);background:transparent;color:var(--fg)}
.tabs button[aria-selected="true"]{background:var(--fg);color:var(--bg);border-color:var(--fg)}
.tabs button span{opacity:.65;font-variant-numeric:tabular-nums;margin-left:4px}
.tabs button:focus-visible,.watch:focus-visible,.chan:focus-visible{outline:3px solid var(--flag);outline-offset:2px}
.list{display:flex;flex-direction:column;gap:32px}
.week{display:flex;flex-direction:column;gap:12px}
.week-head{display:flex;align-items:baseline;justify-content:space-between;gap:4px 16px;flex-wrap:wrap;border-bottom:2px solid var(--fg);padding-bottom:6px}
.week-head h2{font-size:clamp(1.7rem,6vw,2.3rem);line-height:1}
.week-head span{color:var(--muted);font-size:.9rem}
.match{background:var(--surface);border:1px solid var(--line);border-radius:10px;overflow:hidden}
.match-head{background:var(--turf);color:var(--turf-ink);padding:12px 16px}
.match-head h3{font-size:clamp(1.4rem,5vw,1.9rem);line-height:1.05;overflow-wrap:anywhere;display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px}
.team{display:inline-flex;align-items:center;gap:8px}
.vs{opacity:.7;font-weight:600}
.badge{width:26px;height:28px;flex:none}
.row{display:grid;grid-template-columns:1fr auto;gap:8px 16px;align-items:center;padding:14px 16px}
.t{min-width:0}.title{font-weight:600;overflow-wrap:anywhere}
.meta{color:var(--muted);font-size:.86rem}
.watch{font:inherit;font-weight:600;text-decoration:none;background:var(--fg);color:var(--bg);padding:9px 16px;border-radius:6px;white-space:nowrap}
.watch:hover{background:var(--turf);color:var(--turf-ink)}
.chans{display:flex;gap:8px;flex-wrap:wrap}
.chan{color:var(--fg);text-decoration:none;border:1px solid var(--line);background:var(--surface);padding:8px 14px;border-radius:6px;font-weight:500}
.chan:hover{border-color:var(--turf)}
.later,.foot{color:var(--muted);font-size:.85rem}
.foot{border-top:1px solid var(--line);padding-top:16px;max-width:70ch}.foot p{margin:0 0 8px}
@media (max-width:520px){.row{grid-template-columns:1fr}.watch{text-align:center}}
</style></head><body><div class="wrap">
<header><div class="kicker">Football highlights &middot; 2026-27</div><h1>Highlights Hub</h1>
<p class="lede">Full-match highlights from NBC Sports and CBS Sports Golazo, with one tab for each competition. No scores shown anywhere. Tap Watch to open a match on YouTube.</p></header>
<div class="tabs" id="tabs" role="tablist" aria-label="Competitions"></div>
<main class="list" id="list"><noscript><p class="later">This page needs JavaScript to show the video list.</p></noscript></main>
<section><div class="chans">
<a class="chan" href="https://www.youtube.com/@premierleague/videos" target="_blank" rel="noopener">Premier League</a>
<a class="chan" href="https://www.youtube.com/@SkySportsPremierLeague/videos" target="_blank" rel="noopener">Sky Sports Premier League</a>
<a class="chan" href="https://www.youtube.com/@NBCSports/videos" target="_blank" rel="noopener">NBC Sports</a>
<a class="chan" href="https://www.youtube.com/@cbssportsgolazo/videos" target="_blank" rel="noopener">CBS Sports Golazo</a>
</div></section>
<div class="foot"><p>Only full-match highlights whose titles show no score are listed. YouTube's own video page may still show scores in related videos or comments.</p>
<p id="latest"></p><p>The page checks for new videos every couple of hours. Times are shown in your local time zone.</p></div>
</div>
<script type="application/json" id="data">{{DATA}}</script>
<script>
(function(){
  var VIDEOS = JSON.parse(document.getElementById("data").textContent);
  var ORDER = {{ORDER}};
  var $ = function(id){ return document.getElementById(id); };
  function el(tag, cls, text){ var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function slug(s){ return s.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, ""); }
  function fmt(iso, o){ try { return new Date(iso).toLocaleString(undefined, o); } catch (e) { return iso; } }
  var FULL = {weekday:"short",month:"short",day:"numeric",hour:"numeric",minute:"2-digit",timeZoneName:"short"};
  var DAY = {weekday:"long",month:"short",day:"numeric"};
  function dayKey(iso){ var d = new Date(iso); return d.getFullYear() + "-" + (d.getMonth() + 1) + "-" + d.getDate(); }

  var byLeague = {};
  VIDEOS.forEach(function(v){ (byLeague[v.league] = byLeague[v.league] || []).push(v); });
  var leagues = Object.keys(byLeague).sort(function(a, b){
    var ia = ORDER.indexOf(a), ib = ORDER.indexOf(b);
    if (ia < 0) ia = 999; if (ib < 0) ib = 999;
    return ia - ib || a.localeCompare(b);
  });
  var active = leagues[0];

  function fromHash(){
    var h = location.hash.replace("#", "");
    var m = leagues.filter(function(l){ return slug(l) === h; })[0];
    if (m) active = m;
  }

  // Club badges: a plain shield in each club's colours. Unknown clubs get a colour from their name.
  var CLUBS = [
    ["ARS","#d3202a","#ffffff",["arsenal"]],
    ["AVL","#7a1f3d","#95bfe5",["aston villa"]],
    ["BOU","#c8102e","#111111",["bournemouth","afc bournemouth"]],
    ["BRE","#e03a3e","#ffffff",["brentford"]],
    ["BHA","#0057b8","#ffffff",["brighton","brighton & hove albion","brighton and hove albion"]],
    ["CHE","#034694","#ffffff",["chelsea"]],
    ["COV","#6cb4ee","#0b1f4b",["coventry","coventry city"]],
    ["CRY","#1b458f","#c4122e",["crystal palace"]],
    ["EVE","#003399","#ffffff",["everton"]],
    ["FUL","#ffffff","#111111",["fulham"]],
    ["HUL","#f5a12d","#111111",["hull","hull city"]],
    ["IPS","#3a64a3","#ffffff",["ipswich","ipswich town"]],
    ["LEE","#ffffff","#1d428a",["leeds","leeds united"]],
    ["LIV","#c8102e","#ffffff",["liverpool"]],
    ["MCI","#6cabdd","#1c2c5b",["manchester city","man city","man. city"]],
    ["MUN","#da291c","#fbe122",["manchester united","man united","man utd","man. united"]],
    ["NEW","#241f20","#ffffff",["newcastle","newcastle united"]],
    ["NFO","#dd0000","#ffffff",["nottingham forest","forest"]],
    ["SUN","#eb172b","#ffffff",["sunderland"]],
    ["TOT","#132257","#ffffff",["tottenham","tottenham hotspur","spurs"]],
    ["WOL","#fdb913","#111111",["wolves","wolverhampton","wolverhampton wanderers"]],
    ["SOU","#d71920","#ffffff",["southampton"]],
    ["NOR","#fff200","#00a650",["norwich","norwich city"]],
    ["WRE","#d71920","#ffffff",["wrexham"]],
    ["MID","#e21a22","#ffffff",["middlesbrough"]],
    ["DER","#ffffff","#111111",["derby","derby county"]],
    ["CHA","#d4021d","#ffffff",["charlton","charlton athletic"]],
    ["BIR","#1d4fa0","#ffffff",["birmingham","birmingham city"]],
    ["INT","#0068a8","#111111",["inter","internazionale","inter milan"]],
    ["FRO","#ffd400","#005ca9",["frosinone"]],
    ["MON","#d71920","#ffffff",["monza"]],
    ["COM","#00338d","#ffffff",["como"]],
    ["ROM","#8e1f2f","#f0bc42",["roma","as roma"]],
    ["JUV","#111111","#ffffff",["juventus"]],
    ["FIO","#5b2d8b","#ffffff",["fiorentina"]],
    ["MIL","#fb090b","#111111",["milan","ac milan"]],
    ["NAP","#12a0d7","#ffffff",["napoli"]],
    ["LAZ","#87d8f7","#ffffff",["lazio"]],
    ["ATA","#1e1e1e","#1c5cae",["atalanta"]],
    ["BOL","#a21c26","#1a2f5c",["bologna"]],
    ["TOR","#8a1538","#ffffff",["torino"]],
    ["FCB","#a50044","#004d98",["barcelona","fc barcelona","barca"]],
    ["RMA","#ffffff","#febe10",["real madrid"]],
    ["ATM","#cb3524","#272e61",["atletico madrid","atletico de madrid","atlético madrid","atlético de madrid"]],
    ["SEV","#ffffff","#d71920",["sevilla"]],
    ["VAL","#ffffff","#f18a00",["valencia"]],
    ["VIL","#fbe10f","#005187",["villarreal"]],
    ["RSO","#0067b1","#ffffff",["real sociedad"]],
    ["ATH","#d71920","#ffffff",["athletic club","athletic bilbao"]],
    ["BET","#0bb363","#ffffff",["real betis","betis"]],
    ["CEL","#8ac3ee","#ffffff",["celta vigo","celta"]],
    ["GET","#005999","#ffffff",["getafe"]],
    ["OSA","#d91a21","#0a346f",["osasuna"]],
    ["ALA","#005ba4","#ffffff",["alaves","alavés","deportivo alaves","deportivo alavés"]],
    ["ESP","#007fc8","#ffffff",["espanyol"]],
    ["GIR","#ef3340","#ffffff",["girona"]],
    ["MLL","#e20613","#111111",["mallorca"]],
    ["RAY","#ffffff","#e53027",["rayo vallecano","rayo"]],
    ["LPA","#ffdd00","#0b4ea2",["las palmas"]],
    ["LEV","#004a98","#b4053f",["levante"]],
    ["ELC","#ffffff","#00833e",["elche"]],
    ["OVI","#1c4da1","#ffffff",["real oviedo","oviedo"]],
    ["RAC","#00a651","#ffffff",["racing santander","racing"]],
    ["DEP","#1d5ba4","#ffffff",["deportivo","deportivo la coruna","deportivo la coruña"]],
    ["LEG","#1d56a5","#ffffff",["leganes","leganés"]],
    ["VLL","#ffffff","#5e2b83",["real valladolid","valladolid"]],
    ["LEI","#003090","#ffffff",["leicester","leicester city"]],
    ["BRA","#7b1e3b","#f5a800",["bradford","bradford city"]],
    ["SCP","#00803c","#ffffff",["sporting cp","sporting","sporting lisbon"]],
    ["BAY","#dc052d","#ffffff",["bayern munich","bayern","fc bayern"]],
    ["PSG","#004170","#da291c",["psg","paris saint-germain","paris saint germain","paris sg"]],
    ["BVB","#fde100","#111111",["borussia dortmund","dortmund"]],
    ["B04","#e32221","#111111",["bayer leverkusen","leverkusen"]],
    ["BEN","#e83030","#ffffff",["benfica"]],
    ["POR","#003e7e","#ffffff",["porto","fc porto"]],
    ["AJA","#d2122e","#ffffff",["ajax"]]
  ];
  var CLUB = {};
  CLUBS.forEach(function(c){ c[3].forEach(function(n){ CLUB[n] = c; }); });
  var SVGNS = "http://www.w3.org/2000/svg", badgeId = 0;
  function lum(hex){
    var n = parseInt(hex.slice(1), 16), r = (n >> 16) & 255, g = (n >> 8) & 255, b = n & 255;
    return (0.299 * r + 0.587 * g + 0.114 * b) / 255;
  }
  function clubInfo(name){
    var k = name.toLowerCase().trim();
    if (CLUB[k]) return { code: CLUB[k][0], a: CLUB[k][1], b: CLUB[k][2] };
    var h = 0; for (var i = 0; i < k.length; i++) h = (h * 31 + k.charCodeAt(i)) % 360;
    var word = k.replace(/^(afc|fc|as|ac|real|sc|cf) /, "").replace(/[^a-z]/g, " ").trim().split(" ")[0] || k;
    return { code: word.slice(0, 3).toUpperCase(), a: "hsl(" + h + ",50%,38%)", b: "#ffffff" };
  }
  function svg(tag, attrs){ var e = document.createElementNS(SVGNS, tag); for (var k in attrs) e.setAttribute(k, attrs[k]); return e; }
  function badge(name){
    var c = clubInfo(name), id = "sh" + (badgeId++);
    var shield = "M12 1 L22 4 V12 C22 18.5 17.5 22.5 12 25 C6.5 22.5 2 18.5 2 12 V4 Z";
    var s = svg("svg", { "class": "badge", viewBox: "0 0 24 26", "aria-hidden": "true", focusable: "false" });
    var clip = svg("clipPath", { id: id }); clip.appendChild(svg("path", { d: shield })); s.appendChild(clip);
    var g = svg("g", { "clip-path": "url(#" + id + ")" });
    g.appendChild(svg("rect", { x: 0, y: 0, width: 24, height: 26, fill: c.a }));
    g.appendChild(svg("rect", { x: 0, y: 0, width: 24, height: 8.5, fill: c.b }));
    s.appendChild(g);
    s.appendChild(svg("path", { d: shield, fill: "none", stroke: "rgba(255,255,255,.85)", "stroke-width": "1" }));
    return s;
  }
  function teamEl(name){ var s = el("span", "team"); s.appendChild(badge(name)); s.appendChild(el("span", "", name)); return s; }
  function matchTitle(m){
    var h = el("h3", ""), parts = m.split(" v ");
    if (parts.length !== 2) { h.textContent = m; return h; }
    h.appendChild(teamEl(parts[0])); h.appendChild(el("span", "vs", "v")); h.appendChild(teamEl(parts[1]));
    return h;
  }

  function card(v){
    var c = el("article", "match");
    var head = el("div", "match-head"); head.appendChild(matchTitle(v.match)); c.appendChild(head);
    var row = el("div", "row"); var t = el("div", "t");
    t.appendChild(el("div", "title", v.title));
    t.appendChild(el("div", "meta", v.channel + " \\u00b7 " + fmt(v.published, FULL)));
    row.appendChild(t);
    var a = el("a", "watch", "Watch");
    a.href = "https://www.youtube.com/watch?v=" + v.id; a.target = "_blank"; a.rel = "noopener";
    a.setAttribute("aria-label", "Watch on YouTube: " + v.match);
    row.appendChild(a); c.appendChild(row); return c;
  }

  function group(title, sub, vids){
    var sec = el("section", "week"); var h = el("div", "week-head");
    h.appendChild(el("h2", "", title)); h.appendChild(el("span", "", sub)); sec.appendChild(h);
    vids.forEach(function(v){ sec.appendChild(card(v)); });
    return sec;
  }
  function count(n){ return n + (n === 1 ? " match" : " matches"); }
  function newest(a){ return a.slice().sort(function(x, y){ return new Date(y.published) - new Date(x.published); }); }

  function render(){
    var tabs = $("tabs"); tabs.innerHTML = "";
    leagues.forEach(function(l){
      var b = el("button", "", l); b.type = "button"; b.setAttribute("role", "tab");
      b.setAttribute("aria-selected", l === active ? "true" : "false");
      b.appendChild(el("span", "", String(byLeague[l].length)));
      b.addEventListener("click", function(){ active = l; location.hash = slug(l); render(); });
      tabs.appendChild(b);
    });
    var list = $("list"); list.innerHTML = "";
    var vids = newest(byLeague[active] || []);
    if (!vids.length) { list.appendChild(el("p", "later", "No highlights yet.")); return; }
    if (active === "Premier League") {
      var weeks = {};
      vids.forEach(function(v){ var k = v.mw == null ? "x" : v.mw; (weeks[k] = weeks[k] || []).push(v); });
      Object.keys(weeks).sort(function(a, b){ return a === "x" ? 1 : b === "x" ? -1 : b - a; }).forEach(function(k){
        var g = weeks[k];
        if (k === "x") { list.appendChild(group("Other highlights", count(g.length), g)); return; }
        var first = g[g.length - 1].published;
        list.appendChild(group("Matchweek " + k, "Starts " + fmt(first, DAY) + " \\u00b7 " + count(g.length) + " so far", g));
      });
    } else {
      var days = {}, keys = [];
      vids.forEach(function(v){ var k = dayKey(v.published); if (!days[k]) { days[k] = []; keys.push(k); } days[k].push(v); });
      keys.forEach(function(k){ var g = days[k]; list.appendChild(group(fmt(g[0].published, DAY), count(g.length), g)); });
    }
    $("latest").textContent = "Latest " + active + " video posted " + fmt(vids[0].published, FULL) + ".";
  }

  if (!leagues.length) { $("list").appendChild(el("p", "later", "No highlights found yet.")); return; }
  fromHash(); window.addEventListener("hashchange", function(){ fromHash(); render(); });
  render();
})();
</script></body></html>
"""

if __name__ == "__main__":
    main()
