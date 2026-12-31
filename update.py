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
import difflib
import json
import os
import re
import sys
import time
import struct
import zlib
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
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

# Newer Golazo Champions League titles: 'Team vs. Team | <headline> | UCL League Phase'. The headline is
# ignored because it can give the result away, and the card shows a neutral title instead.
GOLAZO_HEADLINE = re.compile(
    r"^(?P<a>.+?)\s+vs\.?\s+(?P<b>[^|:]+?)\s*\|\s*(?P<headline>[^|]+?)\s*\|\s*(?P<league>(?:UCL|UEL|UECL)\b[^|]*?)\s*$",
    re.I)
NOT_A_MATCH = re.compile(r"preview|predict|press conference|reaction|react|tactical|breakdown|analysis|analy[sz]|podcast|show", re.I)

# Words in a video title that hint at how a match went. A title that has one is replaced by a plain one.
HINT_WORDS = re.compile(r"\b(hat-?trick|winner|winning|comeback|stunning|stunner|shock|shocks|thrash(?:es|ed)?|demolish\w*|"
                        r"hammer\w*|rout|late|last-?gasp|dramatic|drama|thriller|brace|nightmare|rescue\w*|clinch\w*|sinks?|"
                        r"stuns?|beats?|defeat\w*|edge[sd]?|cruise[sd]?|dominat\w*|draws?|held|upset|collapse\w*|crush\w*|"
                        r"rampant|howler|red card|sent off|penalty|own goal|goalfest|goal fest|goals galore|"
                        r"(?:four|five|six|seven)-goal)\b", re.I)


def plain_title(match, channel):
    return "%s: Highlights | %s" % (match.replace(" v ", " vs. "), channel)


def neutral_if_hinted(title, info, channel_name):
    if "neutral_title" not in info and HINT_WORDS.search(title):
        info["neutral_title"] = plain_title(info["match"], channel_name)


def clean_titles(videos):
    # Also covers videos saved before this check existed.
    n = 0
    for v in videos.values():
        if v.get("match") and HINT_WORDS.search(v.get("title", "")):
            v["title"] = plain_title(v["match"], v.get("channel", ""))
            n += 1
    print("Title check: %d title(s) replaced by a plain one" % n)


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
    if m:
        return {"league": canon(m.group("league")), "match": nice_match(m.group("a"), m.group("b")), "mw": None}
    m = GOLAZO_HEADLINE.match(title)
    if m and not NOT_A_MATCH.search(m.group("headline")):
        lg = m.group("league").strip()
        return {"league": canon(lg), "match": nice_match(m.group("a"), m.group("b")), "mw": None,
                "neutral_title": "%s vs. %s: Extended Highlights | %s | CBS Sports Golazo" % (m.group("a").strip(), m.group("b").strip(), lg)}
    return None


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
    rd = None
    if league == "FA Cup" and ":" in head:
        lead, head = (x.strip() for x in head.split(":", 1))  # 'FA Cup 2nd Round:' style lead-ins
        m_rd = ROUND_RE.search(lead)
        rd = nice_round(m_rd.group(0)) if m_rd else None
    t = re.match(r"^(.+?)\s+vs\.?\s+(.+)$", head)
    if not t or len(t.group(1).split()) > 4 or len(t.group(2).split()) > 4:
        return None
    out = {"league": league, "match": nice_match(t.group(1), t.group(2)), "mw": None}
    if rd:
        out["round"] = rd
    return out


# Knockout rounds. FA Cup titles carry the round ('2nd Round: ...'); Champions League titles may carry the
# stage ('UCL Round of 16'). Other cups get it from Wikipedia, see add_rounds().
ROUND_RE = re.compile(r"\b(?:(?:\d+(?:st|nd|rd|th)|first|second|third|fourth|fifth|sixth|preliminary|qualifying)\s+round"
                      r"|round of \d+|quarter-?finals?|semi-?finals?|final|play-?offs?)\b", re.I)
ORDINALS = {"1st": "first", "2nd": "second", "3rd": "third", "4th": "fourth", "5th": "fifth", "6th": "sixth"}


def nice_round(s):
    s = re.sub(r"\s+", " ", s.strip()).lower()
    for k, v in ORDINALS.items():
        s = s.replace(k, v)
    s = s.replace("quarterfinal", "quarter-final").replace("semifinal", "semi-final").replace("playoff", "play-off")
    return s[:1].upper() + s[1:]


def parse_golazo_r(entry, title, desc):
    """parse_golazo, plus the knockout stage when a European competition title names one."""
    info = parse_golazo(entry, title, desc)
    if info:
        for seg in title.split("|")[1:]:
            if re.match(r"\s*(UCL|UEL|UECL|UEFA|Champions League|Europa League|Conference League)\b", seg, re.I):
                m = ROUND_RE.search(seg)
                if m:
                    info["round"] = nice_round(m.group(0))
    return info


# Add more channels here. The id is the channel ID that starts with UC.
CHANNELS = [
    {"name": "NBC Sports", "id": "UCqZQlzSHbVJrwrn5XvzrzcA", "parser": parse_nbc},
    {"name": "CBS Sports Golazo", "id": "UCET00YnetHT7tOpu12v8jxg", "parser": parse_golazo_r},
    {"name": "ESPN FC", "id": "UC6c1z7bA__85CIWZ_jpCK-Q", "parser": parse_espn},
]

LEAGUE_ORDER = ["Premier League", "FA Cup", "UEFA Champions League", "UEFA Europa League",
                "UEFA Conference League", "La Liga", "Serie A", "EFL Championship"]


def fetch(channel_id):
    url = "https://www.youtube.com/feeds/videos.xml?channel_id=" + channel_id
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (highlights-hub)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8")


# YouTube feeds only list the latest 15 uploads, and GitHub can leave long gaps between scheduled runs.
# So each run also reads the channel's own search page, which reaches much further back.
SEARCHES = {"NBC Sports": ["PREMIER LEAGUE HIGHLIGHTS", "Premier League Highlights Matchweek"],
            "CBS Sports Golazo": ["Extended Highlights", "UCL League Phase", "UEL League Phase",
                                  "Serie A Extended Highlights", "Championship Extended Highlights",
                                  "Carabao Cup Extended Highlights", "Coppa Italia Extended Highlights"],
            "ESPN FC": ["LALIGA Highlights", "FA Cup Highlights", "Full Highlights"]}
BROWSER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
           "Accept-Language": "en-US,en;q=0.9", "Cookie": "CONSENT=YES+1; SOCS=CAI"}


def http_text(url):
    req = urllib.request.Request(url, headers=BROWSER)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def walk_videos(o):
    """Yield the video entries of a YouTube search page: id, title, description snippet, 'x ago' text."""
    if isinstance(o, dict):
        t = o.get("title")
        if "videoId" in o and isinstance(t, dict) and "runs" in t:
            snippet = o.get("descriptionSnippet") or {}
            yield {"id": o["videoId"], "title": "".join(r.get("text", "") for r in t["runs"]),
                   "desc": "".join(r.get("text", "") for r in snippet.get("runs", [])),
                   "ago": (o.get("publishedTimeText") or {}).get("simpleText", "")}
        for x in o.values():
            yield from walk_videos(x)
    elif isinstance(o, list):
        for x in o:
            yield from walk_videos(x)


def search_page(channel_id, query):
    url = "https://www.youtube.com/channel/%s/search?query=%s" % (channel_id, urllib.parse.quote_plus(query))
    for attempt in range(2):  # the page is sometimes served without its data, so try twice
        html = http_text(url)
        m = re.search(r'ytInitialData"?\]?\s*=\s*', html)
        if m:
            data, _ = json.JSONDecoder().raw_decode(html, m.end())
            return list(walk_videos(data))
    raise ValueError("no page data (blocked or changed layout)")


AGO = re.compile(r"(\d+)\s*(minute|min|month|mo|hour|hr|h|day|d|week|w|year|y|m)\w*\s+ago", re.I)


def approx_time(ago, now):
    """'17h ago' -> a time about 17 hours back. Returns None for anything older than about ten days."""
    m = AGO.search(ago or "")
    if not m:
        return None
    n, unit = int(m.group(1)), m.group(2).lower()
    if unit in ("minute", "min", "m"):
        d = timedelta(minutes=n)
    elif unit in ("hour", "hr", "h"):
        d = timedelta(hours=n)
    elif unit in ("day", "d") and n <= 10:
        d = timedelta(days=n)
    else:
        return None
    return (now - d).replace(microsecond=0).isoformat()


def search_extra(channel, known, queries=None):
    """Videos the feed no longer shows, found through the channel search page. Same title rules as the feed.
    The search page only says '17h ago', so these times are approximate until the feed shows the video."""
    found = {}
    for q in (queries if queries is not None else SEARCHES.get(channel["name"], [])):
        try:
            for item in search_page(channel["id"], q):
                if item["id"] not in known and item["id"] not in found:
                    found[item["id"]] = item
        except Exception as ex:  # the feed still works if the search page does not
            print("  search '%s' failed: %s" % (q, type(ex).__name__ + " " + str(ex)[:80]), file=sys.stderr)
    out, matched = [], 0
    now = datetime.now(timezone.utc)
    for vid, item in found.items():
        title = item["title"].strip()
        info = channel["parser"](None, title, item["desc"])
        if info is None or SCORE.search(title):
            continue
        matched += 1
        neutral_if_hinted(title, info, channel["name"])
        pub = approx_time(item["ago"], now)
        if not pub:
            continue
        info.update({"id": vid, "title": info.pop("neutral_title", title), "published": pub,
                     "channel": channel["name"], "approx": True})
        out.append(info)
    print("  search page: %d candidate(s), %d matched the title rules, %d recent full-match video(s) the feed did not have"
          % (len(found), matched, len(out)))
    return out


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
        neutral_if_hinted(title, info, channel["name"])
        info.update({
            "id": e.findtext("yt:videoId", "", NS),
            "title": info.pop("neutral_title", title),
            "published": e.findtext("a:published", "", NS),
            "channel": channel["name"],
        })
        kept.append(info)
    return kept, skipped


# League context: table position, points and form as they stood before kickoff.
# Scores are used only to build the table here. They are never written to the page.
FD_CODES = {"Premier League": "PL", "La Liga": "PD", "Serie A": "SA",
            "EFL Championship": "ELC", "UEFA Champions League": "CL"}
FILLER = {"fc", "afc", "cf", "ac", "as", "sc", "the", "club", "de", "calcio", "clube"}
NAME_FIX = {"wolves": "wolverhampton wanderers", "spurs": "tottenham hotspur", "inter": "internazionale milano"}


def when(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def norm(name):
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    s = s.replace("&", " and ")
    words = [w for w in re.sub(r"[^a-z0-9 ]", " ", s).split() if w not in FILLER]
    if words and words[0] == "man":
        words[0] = "manchester"
    out = " ".join(words)
    return NAME_FIX.get(out, out)


def team_keys(t):
    keys = {norm(t.get("name")), norm(t.get("shortName"))}
    if t.get("tla"):
        keys.add(t["tla"].lower())
    keys.discard("")
    return keys


def find_team(name, teams):
    """teams maps id -> set of name keys. Returns the id of the team that `name` refers to, or None."""
    n = norm(name)
    hit = [i for i, ks in teams.items() if n in ks]
    if len(hit) == 1:
        return hit[0]
    words = set(n.split())
    hit = [i for i, ks in teams.items() if any(words <= set(k.split()) for k in ks if " " in k or len(k) > 3)]
    if len(hit) == 1:
        return hit[0]
    best = None
    for i, ks in teams.items():
        for k in ks:
            r = difflib.SequenceMatcher(None, n, k).ratio()
            if r >= 0.85 and (best is None or r > best[0]):
                best = (r, i)
    return best[1] if best else None


def club_name(t):
    n = re.sub(r"\s+A?FC$", "", t.get("name") or t.get("shortName") or "")
    return re.sub(r"^FC\s+", "", n)


def standings(matches, before, league_stage_only):
    rows = {}
    for m in sorted(matches, key=lambda m: m["utcDate"]):
        if when(m["utcDate"]) >= before:
            continue
        if league_stage_only and m.get("stage") != "LEAGUE_STAGE":
            continue
        ft = (m.get("score") or {}).get("fullTime") or {}
        if ft.get("home") is None or ft.get("away") is None:
            continue
        for tid, gf, ga, opp, ha in ((m["homeTeam"]["id"], ft["home"], ft["away"], m["awayTeam"], "H"),
                                     (m["awayTeam"]["id"], ft["away"], ft["home"], m["homeTeam"], "A")):
            r = rows.setdefault(tid, {"p": 0, "pts": 0, "gf": 0, "ga": 0, "form": "", "prev": []})
            r["prev"] = (r["prev"] + [{"g": [gf, ga], "o": club_name(opp), "h": ha, "d": m["utcDate"][:10]}])[-5:]
            res = "W" if gf > ga else "D" if gf == ga else "L"
            r["p"] += 1
            r["gf"] += gf
            r["ga"] += ga
            r["pts"] += {"W": 3, "D": 1, "L": 0}[res]
            r["form"] = (r["form"] + res)[-5:]
    order = sorted(rows, key=lambda t: (-rows[t]["pts"], -(rows[t]["gf"] - rows[t]["ga"]), -rows[t]["gf"], t))
    for pos, tid in enumerate(order, 1):
        rows[tid]["pos"] = pos
    return rows


def zone(code, pos):
    if code in ("PL", "PD", "SA"):
        return ("Top 4", "cl") if pos <= 4 else ("Europe", "eu") if pos <= 6 else \
            ("Relegation zone", "rel") if pos >= 18 else None
    if code == "ELC":
        return ("Promotion", "cl") if pos <= 2 else ("Play-offs", "po") if pos <= 6 else \
            ("Relegation zone", "rel") if pos >= 22 else None
    if code == "CL":
        return ("Top 8", "cl") if pos <= 8 else ("Play-off places", "po") if pos <= 24 else ("Out of the places", "rel")
    return None


def add_context(videos, key):
    """Give each video the table position, points, zone and form of both clubs from before kickoff."""
    todo = {}
    for v in videos.values():
        code = FD_CODES.get(v.get("league"))
        if code and ("ctx" not in v or ("prev" not in v["ctx"].get("a", {}) and not v.get("prev_tried"))) \
                and v.get("match", "").count(" v ") == 1:
            todo.setdefault(code, []).append(v)
    for code, vids in todo.items():
        try:
            matches = fd_finished(code, key)
        except Exception as ex:  # no table line this run, try again next run
            print("Could not read table data for %s: %s" % (code, type(ex).__name__), file=sys.stderr)
            continue
        teams = {}
        for m in matches:
            for side in ("homeTeam", "awayTeam"):
                if m[side].get("id") is not None:
                    teams[m[side]["id"]] = team_keys(m[side])
        done = 0
        for v in vids:
            if "ctx" in v:
                v["prev_tried"] = True  # older cards get their previous matches once; the old table line stays if this fails
            a, b = v["match"].split(" v ")
            ia, ib = find_team(a, teams), find_team(b, teams)
            if ia is None or ib is None or ia == ib:
                continue
            pub = when(v["published"])
            found = [m for m in matches
                     if {m["homeTeam"]["id"], m["awayTeam"]["id"]} == {ia, ib}
                     and pub - timedelta(hours=(48 if code == "CL" else 6)) <= when(m["utcDate"]) <= pub]
            if found:
                if code == "CL" and found[0].get("stage") != "LEAGUE_STAGE":
                    continue  # knockout rounds have no table
                kickoff = when(found[0]["utcDate"])
            elif code == "CL":
                continue
            else:
                kickoff = pub - timedelta(hours=3)  # match not in the data yet, so assume about 3 hours before
            table = standings(matches, kickoff, code == "CL")
            ctx = {}
            for tag, tid in (("a", ia), ("b", ib)):
                r = table.get(tid)
                if not r:
                    break
                z = zone(code, r["pos"])
                ctx[tag] = {"pos": r["pos"], "pts": r["pts"], "p": r["p"], "form": r["form"],
                            "zone": z[0] if z else "", "zc": z[1] if z else "", "prev": r["prev"][::-1]}
            else:
                v["ctx"] = ctx
                done += 1
        print("%s: table context added to %d of %d video(s)" % (code, done, len(vids)))


# Flag high-scoring matches. Only a yes/no ('hs') is stored, never the score itself.
GOAL_LIMIT = 4
FD_MATCHES = {}  # finished matches per competition, shared with add_context so each is fetched once per run


def add_goals(videos, key):
    """Set v['hs'] to True when the match had GOAL_LIMIT or more goals (extra time counts, shootout kicks do not)."""
    now = datetime.now(timezone.utc)
    todo = {}
    for v in videos.values():
        code = FD_CODES.get(v.get("league"))
        if not code or "hs" in v or v.get("match", "").count(" v ") != 1:
            continue
        if now - when(v["published"]) > timedelta(days=30):
            continue
        if v.get("hs_at") and now - when(v["hs_at"]) < timedelta(hours=6):
            continue  # a match not found yet is retried every six hours, not every run
        todo.setdefault(code, []).append(v)
    for code, vids in todo.items():
        matches = FD_MATCHES.get(code)
        if matches is None:
            time.sleep(7)  # the free plan allows 10 requests a minute
            try:
                req = urllib.request.Request(
                    "https://api.football-data.org/v4/competitions/%s/matches?status=FINISHED" % code,
                    headers={"X-Auth-Token": key})
                with urllib.request.urlopen(req, timeout=30) as r:
                    matches = json.loads(r.read().decode("utf-8"))["matches"]
                FD_MATCHES[code] = matches
            except Exception as ex:
                print("Could not read results for %s: %s" % (code, type(ex).__name__), file=sys.stderr)
                continue
        teams = {}
        for m in matches:
            for side in ("homeTeam", "awayTeam"):
                if m[side].get("id") is not None:
                    teams[m[side]["id"]] = team_keys(m[side])
        flagged = checked = 0
        for v in vids:
            v["hs_at"] = now.replace(microsecond=0).isoformat()
            a, b = v["match"].split(" v ")
            ia, ib = find_team(a, teams), find_team(b, teams)
            if ia is None or ib is None or ia == ib:
                continue
            pub = when(v["published"])
            found = [m for m in matches
                     if {m["homeTeam"]["id"], m["awayTeam"]["id"]} == {ia, ib}
                     and pub - timedelta(hours=48) <= when(m["utcDate"]) <= pub]
            if not found:
                continue
            s = found[-1].get("score") or {}
            ft = s.get("fullTime") or {}
            if ft.get("home") is None or ft.get("away") is None:
                continue
            total = ft["home"] + ft["away"]
            if s.get("duration") == "PENALTY_SHOOTOUT":
                p = s.get("penalties") or {}
                total -= (p.get("home") or 0) + (p.get("away") or 0)
            v["hs"] = total >= GOAL_LIMIT
            checked += 1
            flagged += v["hs"]
        print("%s: goals checked for %d of %d video(s), %d flagged" % (code, checked, len(vids), flagged))


# Missing videos: football-data.org says which matches have finished. Any that has no video yet is searched
# for by name on the channel that normally covers it, because the feed and the general searches can miss one
# on a busy weekend.
# The Championship is left out: Golazo only posts some of its matches, so a missing one is normal there.
GAP_CHANNEL = {"Premier League": "NBC Sports", "La Liga": "ESPN FC", "Serie A": "CBS Sports Golazo",
               "UEFA Champions League": "CBS Sports Golazo"}


def fd_finished(code, key):
    """Finished matches of a competition, fetched once per run (the free plan allows 10 requests a minute)."""
    if code not in FD_MATCHES:
        if FD_MATCHES:
            time.sleep(7)
        req = urllib.request.Request(
            "https://api.football-data.org/v4/competitions/%s/matches?status=FINISHED" % code,
            headers={"X-Auth-Token": key})
        with urllib.request.urlopen(req, timeout=30) as r:
            FD_MATCHES[code] = json.loads(r.read().decode("utf-8"))["matches"]
    return FD_MATCHES[code]


def find_gaps(videos, key):
    now = datetime.now(timezone.utc)
    chans = {c["name"]: c for c in CHANNELS}
    known = set(videos)
    looked = added = 0
    slow_run = now.hour % 6 == 0 and now.minute < 30  # matches older than a day and a half are searched less often
    for lg, code in FD_CODES.items():
        if lg not in GAP_CHANNEL:
            continue
        try:
            matches = fd_finished(code, key)
        except Exception as ex:
            print("Could not check for missing %s videos: %s" % (lg, type(ex).__name__), file=sys.stderr)
            continue
        teams = {}
        for m in matches:
            for side in ("homeTeam", "awayTeam"):
                if m[side].get("id") is not None:
                    teams[m[side]["id"]] = team_keys(m[side])
        have = []
        for v in videos.values():
            if v.get("league") == lg and v.get("match", "").count(" v ") == 1:
                a, b = v["match"].split(" v ")
                ia, ib = find_team(a, teams), find_team(b, teams)
                if ia is not None and ib is not None:
                    have.append(({ia, ib}, when(v["published"])))
        for m in matches:
            ko = when(m["utcDate"])
            age = now - ko
            if age < timedelta(hours=4) or age > timedelta(days=5):
                continue
            if age > timedelta(hours=36) and not slow_run:
                continue
            pair = {m["homeTeam"].get("id"), m["awayTeam"].get("id")}
            if any(p == pair and ko - timedelta(hours=30) <= t <= ko + timedelta(days=6) for p, t in have):
                continue
            if looked >= 6:
                break
            looked += 1
            h, a = (club_name(m[s]) for s in ("homeTeam", "awayTeam"))
            print("  no video yet: %s v %s (%s), searching" % (h, a, lg))
            try:
                items = search_extra(chans[GAP_CHANNEL[lg]], known, ["%s vs %s" % (h, a)])
            except Exception as ex:
                print("  gap search failed: %s" % type(ex).__name__, file=sys.stderr)
                continue
            for item in items:
                if item.get("match", "").count(" v ") != 1:
                    continue
                x, y = item["match"].split(" v ")
                if {find_team(x, teams), find_team(y, teams)} != pair:
                    continue
                videos[item["id"]] = item
                known.add(item["id"])
                added += 1
                have.append((pair, when(item["published"])))
    print("Missing-video check: %d match(es) without a video searched for, %d video(s) found" % (looked, added))


# Cup cards: which league each club plays in, and where it stands in it.
# Top leagues come from football-data.org. Lower leagues are read from Wikipedia's season pages, because
# the free football-data.org plan does not cover them. Labels are in page order, and a page is skipped
# if it does not have as many league tables as labels.
CUP_COMPETITIONS = {"FA Cup", "Carabao Cup", "Coppa Italia", "Copa del Rey"}
WIKI_LEAGUES = [
    ("EFL League One", ["EFL League One"]),
    ("EFL League Two", ["EFL League Two"]),
    ("National League", ["National League", "National League North", "National League South"]),
    ("Southern Football League", ["Southern League Premier Central", "Southern League Premier South",
                                  "Southern League Division One Central", "Southern League Division One South"]),
    ("Isthmian League", ["Isthmian League Premier Division", "Isthmian League North Division",
                         "Isthmian League South Central Division", "Isthmian League South East Division"]),
    ("Northern Premier League", ["Northern Premier League Premier Division", "Northern Premier League Division One East",
                                 "Northern Premier League Division One Midlands", "Northern Premier League Division One West"]),
    ("Serie B", ["Serie B"]),
    ("Segunda Divisi\u00f3n", ["Segunda Divisi\u00f3n"]),
]


class TableParser(HTMLParser):
    """Collects every HTML table as a list of rows of cell text. Footnote markers and styles are ignored."""

    def __init__(self):
        super().__init__()
        self.tables, self.stack, self.row, self.cell, self.skip = [], [], None, None, 0

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script", "sup"):
            self.skip += 1
        elif tag == "table":
            self.stack.append([])
        elif tag == "tr" and self.stack:
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []

    def handle_endtag(self, tag):
        if tag in ("style", "script", "sup"):
            self.skip = max(0, self.skip - 1)
        elif tag in ("td", "th") and self.cell is not None and self.row is not None:
            self.row.append(" ".join("".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.row is not None and self.stack:
            self.stack[-1].append(self.row)
            self.row = None
        elif tag == "table" and self.stack:
            self.tables.append(self.stack.pop())

    def handle_data(self, data):
        if self.cell is not None and not self.skip:
            self.cell.append(data)


def wiki_tables(title):
    """The league tables (Pos ... Pts) on a Wikipedia page, each as a list of (position, club name)."""
    url = "https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "parse", "format": "json", "prop": "text", "redirects": 1, "page": title})
    req = urllib.request.Request(url, headers={"User-Agent": "highlights-hub/1.0 (https://github.com/chwats/highlights-hub)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.loads(r.read().decode("utf-8"))
    if "error" in data:
        return []
    parser = TableParser()
    parser.feed(data["parse"]["text"]["*"])
    out = []
    for t in parser.tables:
        if not t or not t[0] or not t[0][0].startswith("Pos") or not any(c.startswith("Pts") for c in t[0]):
            continue
        rows = []
        for r in t[1:]:
            if len(r) > 1 and r[0].isdigit():
                name = re.sub(r"\[[^\]]*\]", "", r[1])
                name = re.sub(r"\s*\([A-Z](?:,\s*[A-Z])*\)\s*$", "", name).strip()  # '(C)', '(P)', '(R)' markers
                rows.append((int(r[0]), name))
        out.append(rows)
    return out


# Extra national leagues on the free football-data.org plan, used only for the club labels on cards.
EXTRA_FD = {"Bundesliga": "BL1", "Ligue 1": "FL1", "Eredivisie": "DED", "Primeira Liga": "PPL"}
# European cards that have no competition table position fall back to the club's national league.
UEFA_FALLBACK = {"UEFA Champions League", "UEFA Europa League"}


def cup_pool(key):
    """Every club we can place in a league: id -> name keys, and id -> (league, position now)."""
    teams, info = {}, {}
    n = 0
    if key:
        for lg, code in list(FD_CODES.items()) + list(EXTRA_FD.items()):
            if code == "CL":
                continue
            if n:
                time.sleep(7)  # the free plan allows 10 requests a minute
            try:
                req = urllib.request.Request("https://api.football-data.org/v4/competitions/%s/standings" % code,
                                             headers={"X-Auth-Token": key})
                with urllib.request.urlopen(req, timeout=30) as r:
                    data = json.loads(r.read().decode("utf-8"))
                table = next((s["table"] for s in data["standings"] if s.get("type") == "TOTAL"), [])
            except Exception as ex:
                print("Could not read the %s table for cup labels: %s" % (lg, type(ex).__name__), file=sys.stderr)
                continue
            for row in table:
                n += 1
                teams[n] = team_keys(row["team"])
                info[n] = (lg, row["position"])
    now = datetime.now(timezone.utc)
    y = now.year if now.month >= 7 else now.year - 1
    season = "%d\u2013%02d" % (y, (y + 1) % 100)
    for page, labels in WIKI_LEAGUES:
        try:
            tables = wiki_tables("%s %s" % (season, page))
        except Exception as ex:
            print("Could not read %s %s: %s" % (season, page, type(ex).__name__), file=sys.stderr)
            continue
        if len(tables) != len(labels):
            if tables:
                print("Skipped %s: found %d table(s), expected %d" % (page, len(tables), len(labels)), file=sys.stderr)
            continue
        for label, rows in zip(labels, tables):
            for pos, name in rows:
                n += 1
                teams[n] = {norm(name)} - {""}
                info[n] = (label, pos)
    print("Cup labels: %d clubs known across the leagues" % len(teams))
    return teams, info


def add_cup_leagues(videos, key):
    """Give cup videos the league and current table position of each club (stored as 'tl')."""
    now = datetime.now(timezone.utc)
    todo = []
    for v in videos.values():
        if v.get("match", "").count(" v ") != 1:
            continue
        if v.get("league") not in CUP_COMPETITIONS and not (v.get("league") in UEFA_FALLBACK and "ctx" not in v):
            continue
        tl = v.get("tl") or {}
        if "a" in tl and "b" in tl:
            continue
        if now - when(v["published"]) > timedelta(days=60 if v.get("league") in UEFA_FALLBACK else 14):
            continue
        if v.get("tl_at") and now - when(v["tl_at"]) < timedelta(hours=6):
            continue  # an incomplete lookup is retried every six hours, not every run
        todo.append(v)
    if not todo:
        return
    teams, info = cup_pool(key)
    full = 0
    for v in todo:
        tl = v.get("tl") or {}
        for tag, name in zip(("a", "b"), v["match"].split(" v ")):
            if tag not in tl:
                i = find_team(name, teams)
                if i is not None:
                    tl[tag] = {"lg": info[i][0], "pos": info[i][1]}
        if tl:
            v["tl"] = tl
        v["tl_at"] = now.replace(microsecond=0).isoformat()
        full += "a" in tl and "b" in tl
    print("Cup labels: %d video(s) checked, %d now have both clubs" % (len(todo), full))


def season_label():
    now = datetime.now(timezone.utc)
    y = now.year if now.month >= 7 else now.year - 1
    return "%d\u2013%02d" % (y, (y + 1) % 100)


ROUND_PAGES = {"Carabao Cup": "EFL Cup", "Coppa Italia": "Coppa Italia", "Copa del Rey": "Copa del Rey"}
ROUND_HEADING = re.compile(r"^(?:(?:preliminary|first|second|third|fourth|fifth|sixth|qualifying)\s+round"
                           r"|round of \d+|quarter-?finals?|semi-?finals?|final|play-?offs?)$", re.I)


def wiki_rounds(title):
    """[(round name, normalised text of that section)] from a cup's Wikipedia page."""
    import html as htmllib
    url = "https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "parse", "format": "json", "prop": "text", "redirects": 1, "page": title})
    req = urllib.request.Request(url, headers={"User-Agent": "highlights-hub/1.0 (https://github.com/chwats/highlights-hub)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.loads(r.read().decode("utf-8"))
    if "error" in data:
        return []
    parts = re.split(r"<h[2-4][^>]*>(.*?)</h[2-4]>", data["parse"]["text"]["*"], flags=re.S)
    out = []
    for i in range(1, len(parts) - 1, 2):
        name = htmllib.unescape(re.sub(r"<[^>]+>", "", parts[i])).replace("[edit]", "").strip()
        if ROUND_HEADING.match(name):
            text = norm(htmllib.unescape(re.sub(r"<[^>]+>", " ", parts[i + 1])))
            out.append((name, " %s " % text))
    return out


def add_rounds(videos):
    """Give knockout-cup videos the round being played (stored as 'round')."""
    now = datetime.now(timezone.utc)
    todo = []
    for v in videos.values():
        if "round" in v or v.get("match", "").count(" v ") != 1:
            continue
        lg = v.get("league")
        if lg == "FA Cup":
            first = (v.get("title") or "").split("|")[0]
            if ":" in first:
                m = ROUND_RE.search(first.split(":", 1)[0])
                if m:
                    v["round"] = nice_round(m.group(0))
            continue
        if lg not in ROUND_PAGES or now - when(v["published"]) > timedelta(days=21):
            continue
        if v.get("rd_at") and now - when(v["rd_at"]) < timedelta(hours=6):
            continue  # a failed lookup is retried every six hours, not every run
        todo.append(v)
    if not todo:
        return
    cache, found = {}, 0
    for v in todo:
        page = ROUND_PAGES[v["league"]]
        if page not in cache:
            try:
                cache[page] = wiki_rounds("%s %s" % (season_label(), page))
            except Exception as ex:
                print("Could not read the %s page for rounds: %s" % (page, type(ex).__name__), file=sys.stderr)
                cache[page] = []
        a, b = v["match"].split(" v ")
        na, nb = " %s " % norm(a), " %s " % norm(b)
        hits = [name for name, text in cache[page] if na in text and nb in text]
        if hits:
            v["round"] = nice_round(hits[-1])
            found += 1
        v["rd_at"] = now.replace(microsecond=0).isoformat()
    print("Rounds: %d video(s) checked, %d found" % (len(todo), found))


def dedupe(videos):
    """One card per match: if a channel posts two videos of the same match within 48 hours, keep the latest."""
    kept, out = {}, {}
    newest_first = sorted(videos.values(), key=lambda v: v["published"], reverse=True)
    for v in sorted(newest_first, key=lambda v: bool(v.get("approx"))):  # exact times win over approximate ones
        k = (v.get("league"), v.get("match"))
        if any(abs(when(v["published"]) - when(o["published"])) < timedelta(hours=48) for o in kept.get(k, [])):
            continue
        kept.setdefault(k, []).append(v)
        out[v["id"]] = v
    return out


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
    return TEMPLATE.replace("{{DATA}}", data).replace("{{ORDER}}", json.dumps(LEAGUE_ORDER)).replace("{{TILE_L}}", tile("#1f5c37", ".08")).replace("{{TILE_D}}", tile("#ffffff", ".05"))


# Phone install: a web app manifest and icons, so the page can be added to a phone's home screen.
# The icons are drawn here (the same shield as the browser tab icon), so no image has to be uploaded by hand.
ICON_BG, ICON_FG = (0x1f, 0x5c, 0x37), (0xf3, 0xf5, 0xee)
APP_ICONS = {"icon-192.png": 192, "icon-512.png": 512, "apple-touch-icon.png": 180}
MANIFEST = {
    "name": "Football Highlights Hub",
    "short_name": "Highlights",
    "description": "Full-match football highlights, with no scores in the titles.",
    "start_url": "./",
    "scope": "./",
    "display": "standalone",
    "background_color": "#0f1a13",
    "theme_color": "#1f5c37",
    "icons": [
        {"src": "icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
        {"src": "icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
    ],
}


def bezier(p0, p1, p2, p3, n=24):
    pts = []
    for i in range(1, n + 1):
        t = i / n
        u = 1 - t
        pts.append((u ** 3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t ** 3 * p3[0],
                    u ** 3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t ** 3 * p3[1]))
    return pts


SHIELD = ([(16, 5), (25, 8), (25, 16)] + bezier((25, 16), (25, 21.5), (21, 25), (16, 27))
          + bezier((16, 27), (11, 25), (7, 21.5), (7, 16)) + [(7, 8)])
PLAY = [(13.5, 11.5), (21, 16), (13.5, 20.5)]


def coverage(poly, size, scale):
    """How much of each pixel a polygon covers (0 to 1). The polygon is in a 32 x 32 design space, centred on the square."""
    ss = 4
    off = size / 2 - 16 * scale
    pts = [(x * scale + off, y * scale + off) for x, y in poly]
    n = len(pts)
    cov = [[0.0] * size for _ in range(size)]
    ys = [p[1] for p in pts]
    for row in range(max(0, int(min(ys))), min(size, int(max(ys)) + 1)):
        line = cov[row]
        for sub in range(ss):
            y = row + (sub + 0.5) / ss
            xs = []
            for i in range(n):
                (x1, y1), (x2, y2) = pts[i], pts[(i + 1) % n]
                if (y1 <= y < y2) or (y2 <= y < y1):
                    xs.append(x1 + (y - y1) * (x2 - x1) / (y2 - y1))
            xs.sort()
            for a, b in zip(xs[0::2], xs[1::2]):
                a, b = max(a, 0.0), min(b, float(size))
                if b <= a:
                    continue
                for c in range(int(a), min(int(b), size - 1) + 1):
                    line[c] += (min(b, c + 1) - max(a, c)) / ss
    return cov


def png_bytes(size):
    scale = size * 0.62 / 22  # the shield fills about 60 percent of the icon, so a round or rounded mask never clips it
    shield, play = coverage(SHIELD, size, scale), coverage(PLAY, size, scale)
    raw = bytearray()
    for y in range(size):
        raw.append(0)
        for x in range(size):
            s, p = min(shield[y][x], 1.0), min(play[y][x], 1.0)
            px = [ICON_BG[k] * (1 - s) + ICON_FG[k] * s for k in range(3)]
            px = [px[k] * (1 - p) + ICON_BG[k] * p for k in range(3)]
            raw.extend(int(round(v)) for v in px)

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def write_app_files():
    for name, size in APP_ICONS.items():
        path = ROOT / name
        if not path.exists():
            path.write_bytes(png_bytes(size))
            print("Wrote %s" % name)
    (ROOT / "manifest.webmanifest").write_text(json.dumps(MANIFEST, indent=2) + "\n", encoding="utf-8")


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
        if "--from-file" not in args:
            kept = kept + search_extra(ch, set(videos) | {v["id"] for v in kept})
        added = 0
        for v in kept:
            if v["id"] and v["id"] not in videos:
                videos[v["id"]] = v
                added += 1
            elif v["id"] and videos[v["id"]].get("approx") and not v.get("approx"):
                videos[v["id"]] = v  # the feed now shows the exact time
        new += added
        print("%s: %d kept (%d new), %d skipped" % (ch["name"], len(kept), added, len(skipped)))
        # Show skipped titles that mention highlights, with digits masked so no score reaches the log.
        for t in [t for t in skipped if "highlights" in t.lower()][:20]:
            print("  skipped: " + re.sub(r"\d", "#", t))
    key = os.environ.get("FOOTBALL_DATA_KEY", "").strip()
    if key:
        try:
            find_gaps(videos, key)
        except Exception as ex:  # the gap check is optional, so never stop the update for it
            print("Missing-video check skipped: %s" % type(ex).__name__, file=sys.stderr)
        add_context(videos, key)
    else:
        print("FOOTBALL_DATA_KEY is not set, so table positions are skipped.")
    if key:
        try:
            add_goals(videos, key)
        except Exception as ex:  # the high-scoring flag is optional, so never stop the update for it
            print("Goal flags skipped: %s" % type(ex).__name__, file=sys.stderr)
    try:
        add_cup_leagues(videos, key)
    except Exception as ex:  # cup labels are optional, so never stop the update for them
        print("Cup labels skipped: %s" % type(ex).__name__, file=sys.stderr)
    try:
        add_rounds(videos)
    except Exception as ex:  # rounds are optional, so never stop the update for them
        print("Rounds skipped: %s" % type(ex).__name__, file=sys.stderr)
    clean_titles(videos)
    videos = dedupe(videos)
    ordered = sorted(videos.values(), key=lambda v: v["published"], reverse=True)
    DATA.write_text(json.dumps(ordered, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    OUT.write_text(render(ordered), encoding="utf-8")
    try:
        write_app_files()
    except Exception as ex:  # the phone install files are optional, so never stop the update for them
        print("Phone install files skipped: %s" % type(ex).__name__, file=sys.stderr)
    print("%d new video(s), %d total." % (new, len(ordered)))


# Football tile for the page background (colour and opacity filled in per theme)
TILE = """<svg xmlns='http://www.w3.org/2000/svg' width='150' height='150' viewBox='0 0 150 150'><defs><g id='k'><clipPath id='a'><circle r='22'/></clipPath><circle r='22' fill='none'/><g clip-path='url(#a)'><path d='M7.93 -10.92 L5.21 -19.31 L12.34 -24.49 L19.47 -19.31 L16.75 -10.92 Z' fill='currentColor' fill-opacity='.85'/><path d='M12.84 4.17 L19.97 -1.01 L27.10 4.17 L24.38 12.56 L15.56 12.56 Z' fill='currentColor' fill-opacity='.85'/><path d='M-0.00 13.50 L7.13 18.68 L4.41 27.07 L-4.41 27.07 L-7.13 18.68 Z' fill='currentColor' fill-opacity='.85'/><path d='M-12.84 4.17 L-15.56 12.56 L-24.38 12.56 L-27.10 4.17 L-19.97 -1.01 Z' fill='currentColor' fill-opacity='.85'/><path d='M-7.93 -10.92 L-16.75 -10.92 L-19.47 -19.31 L-12.34 -24.49 L-5.21 -19.31 Z' fill='currentColor' fill-opacity='.85'/></g><circle r='22' fill='none'/><path d='M0.00 -8.00 L7.61 -2.47 L4.70 6.47 L-4.70 6.47 L-7.61 -2.47 Z' fill='currentColor' fill-opacity='.85'/><path d='M0.00 -8.00 L0.00 -13.50 M0.00 -13.50 L-10.29 -14.16 M0.00 -13.50 L10.29 -14.16 M7.61 -2.47 L12.84 -4.17 M12.84 -4.17 L10.29 -14.16 M12.84 -4.17 L16.64 5.41 M4.70 6.47 L7.94 10.92 M7.94 10.92 L16.64 5.41 M7.94 10.92 L0.00 17.50 M-4.70 6.47 L-7.94 10.92 M-7.94 10.92 L0.00 17.50 M-7.94 10.92 L-16.64 5.41 M-7.61 -2.47 L-12.84 -4.17 M-12.84 -4.17 L-16.64 5.41 M-12.84 -4.17 L-10.29 -14.16 ' fill='none'/></g></defs><g color='COLOR' opacity='OP' fill='none' stroke='currentColor' stroke-width='1.8' stroke-linejoin='round' stroke-linecap='round'><use href='#k' transform='translate(38 38) rotate(-12)'/><use href='#k' transform='translate(113 113) rotate(24)'/></g></svg>"""


def tile(color, opacity):
    svg = TILE.replace("COLOR", color).replace("OP", opacity)
    return 'url("data:image/svg+xml,' + urllib.parse.quote(svg, safe="'/") + '")'


TEMPLATE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Football Highlights Hub</title>
<link rel="manifest" href="manifest.webmanifest">
<link rel="apple-touch-icon" href="apple-touch-icon.png">
<meta name="theme-color" content="#1f5c37">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="Highlights">
<link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='7' fill='%231f5c37'/%3E%3Cpath d='M16 5 L25 8 V16 C25 21.5 21 25 16 27 C11 25 7 21.5 7 16 V8 Z' fill='%23f3f5ee'/%3E%3Cpath d='M13.5 11.5 L21 16 L13.5 20.5 Z' fill='%231f5c37'/%3E%3C/svg%3E">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@600;700&family=Barlow:wght@400;500;600&display=swap">
<style>
:root{--bg:#f3f5ee;--surface:#fff;--surface-2:#e6ebdd;--fg:#15251a;--muted:#55665a;--line:#c9d2bf;--turf:#1f5c37;--turf-ink:#fff;--flag:#e0a800;--tile:{{TILE_L}};
--font-display:"Barlow Condensed","Arial Narrow",sans-serif;--font-body:"Barlow",system-ui,sans-serif;color-scheme:light}
@media (prefers-color-scheme:dark){:root{--bg:#0f1a13;--surface:#16251b;--surface-2:#1d3024;--fg:#eef3e8;--muted:#9fb2a3;--line:#2d4535;--turf:#3f9a63;--turf-ink:#07140b;--flag:#f0bd2b;--tile:{{TILE_D}};color-scheme:dark}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);background-image:var(--tile);color:var(--fg);font-family:var(--font-body);font-size:16px;line-height:1.5;
padding:24px max(16px,env(safe-area-inset-right,0px)) 56px max(16px,env(safe-area-inset-left,0px))}
.wrap{max-width:860px;margin:0 auto;display:flex;flex-direction:column;gap:24px}
h1,h2,h3{font-family:var(--font-display);font-weight:700;text-transform:uppercase;letter-spacing:.02em;margin:0}
h1{font-size:clamp(2.4rem,8vw,3.8rem);line-height:.95}
.lede{color:var(--muted);max-width:60ch;margin:12px 0 0}
.kicker{font-family:var(--font-display);font-weight:600;letter-spacing:.12em;text-transform:uppercase;font-size:.85rem;color:var(--turf);margin-bottom:6px}
.tabs{display:flex;gap:6px;flex-wrap:wrap}
.tabs button{font:inherit;font-size:.92rem;font-weight:500;cursor:pointer;padding:7px 13px;border-radius:999px;border:1px solid var(--line);background:var(--bg);color:var(--fg)}
.tabs button[aria-selected="true"]{background:var(--fg);color:var(--bg);border-color:var(--fg)}
.tabs button span{opacity:.65;font-variant-numeric:tabular-nums;margin-left:4px}
.tabs button:focus-visible,.watch:focus-visible{outline:3px solid var(--flag);outline-offset:2px}
.list{display:flex;flex-direction:column;gap:32px}
.week{display:flex;flex-direction:column;gap:12px}
.week-head{display:flex;align-items:baseline;justify-content:space-between;gap:4px 16px;flex-wrap:wrap;border-bottom:2px solid var(--fg);padding-bottom:6px}
.week-head h2{font-size:clamp(1.7rem,6vw,2.3rem);line-height:1}
.week-head span{color:var(--muted);font-size:.9rem}
.match{background:var(--surface);border:1px solid var(--line);border-radius:10px;overflow:hidden}
.match-head{background:var(--turf);color:var(--turf-ink);padding:12px 16px}
.match-head h3{font-size:clamp(1.4rem,5vw,1.9rem);line-height:1.05;overflow-wrap:anywhere;display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px}
.team{display:inline-flex;align-items:flex-start;gap:8px}
.vs{opacity:.7;font-weight:600;text-transform:lowercase}
.badge{width:.86em;height:.92em;margin-top:.04em;flex:none}
.tx{display:flex;flex-direction:column;gap:3px}
.ctx{font-family:var(--font-body);font-size:.74rem;font-weight:500;text-transform:none;letter-spacing:0;line-height:1.2;display:flex;flex-wrap:wrap;align-items:center;gap:2px 8px;opacity:.95}
.form{display:inline-flex;gap:3px}
.form i{width:8px;height:8px;border-radius:50%;background:#cfd8d0}
.form .fW{background:#7dd3a0}.form .fL{background:#ff7b72}
.zone{padding:0 7px;border-radius:999px;background:rgba(0,0,0,.28);font-size:.68rem;font-weight:600;display:inline-flex;align-items:center;gap:5px}
.zone::before{content:"";width:7px;height:7px;border-radius:50%;background:#cfd8d0}
.z-cl::before{background:#7dd3a0}.z-eu::before{background:#7fb2ff}.z-po::before{background:#ffd166}.z-rel::before{background:#ff7b72}
.row{display:grid;grid-template-columns:1fr auto;gap:8px 16px;align-items:center;padding:14px 16px}
.t{min-width:0}.title{font-weight:600;overflow-wrap:anywhere}
.meta{color:var(--muted);font-size:.86rem}
.watch{font:inherit;font-weight:600;text-decoration:none;background:var(--fg);color:var(--bg);padding:9px 16px;border-radius:6px;white-space:nowrap}
.watch:hover{background:var(--turf);color:var(--turf-ink)}
.act{display:flex;align-items:center;gap:14px}
.seen-box{display:inline-flex;align-items:center;gap:6px;font-size:.88rem;color:var(--muted);cursor:pointer;white-space:nowrap}
.seen-box input{width:20px;height:20px;margin:0;accent-color:var(--turf);cursor:pointer}
.seen-box input:focus-visible{outline:3px solid var(--flag);outline-offset:2px}
.match.seen>*{opacity:.55}
.match{transition:transform .6s cubic-bezier(.5,0,.75,0),opacity .6s ease,max-height .45s ease .4s,margin .45s ease .4s,border-width .45s ease .4s,box-shadow .3s ease}
.match.fading{box-shadow:0 0 0 3px #2e9e5b,0 6px 18px rgba(46,158,91,.35)}
.match.seen.fading>*{opacity:1}
.match.leaving{transform:perspective(800px) rotateX(-88deg) scale(.94);transform-origin:50% 0;opacity:0;margin-top:-12px;border-width:0;pointer-events:none}
@media (prefers-reduced-motion:reduce){.match{transition:none}}
.match.seen:hover>*,.match.seen:focus-within>*{opacity:1}
.sync{margin-top:12px;font-size:.88rem;color:var(--muted);display:flex;flex-wrap:wrap;align-items:center;gap:6px 12px}
.sync:empty{display:none}
.sync button{font:inherit;font-size:.88rem;cursor:pointer;padding:6px 14px;border-radius:999px;border:1px solid var(--line);background:var(--bg);color:var(--fg)}
.sync button:hover{border-color:var(--fg)}
.sync button:focus-visible{outline:3px solid var(--flag);outline-offset:2px}
.later,.foot{color:var(--muted);font-size:.85rem}
.foot{border-top:1px solid var(--line);padding-top:16px;max-width:70ch}.foot p{margin:0 0 8px}
@media (max-width:520px){.row{grid-template-columns:1fr}.act{justify-content:space-between}.watch{text-align:center}}
.prev{border-top:1px solid var(--line)}
.prev summary{cursor:pointer;padding:10px 16px;font-size:.88rem;color:var(--muted);list-style:none;display:flex;align-items:center;gap:8px}
.prev summary::-webkit-details-marker{display:none}
.prev summary::before{content:"";width:7px;height:7px;border-right:2px solid currentColor;border-bottom:2px solid currentColor;transform:rotate(45deg) translate(-2px,-2px);transition:transform .15s}
.prev[open] summary::before{transform:rotate(225deg) translate(-2px,-2px)}
.prev summary:hover{color:var(--fg)}
.prev summary:focus-visible{outline:3px solid var(--flag);outline-offset:-3px}
.prev-grid{display:grid;grid-template-columns:1fr 1fr;gap:10px 28px;padding:2px 16px 14px}
.pt h4{font-size:1.05rem;line-height:1.1;margin:0 0 6px}
.pm{display:flex;align-items:center;gap:9px;font-size:.88rem;padding:3px 0}
.res{flex:none;min-width:44px;height:22px;padding:0 8px;border-radius:6px;display:inline-flex;align-items:center;justify-content:center;font-size:.8rem;font-weight:700;color:#fff;background:#8a968c;font-variant-numeric:tabular-nums;letter-spacing:.02em}
.res.W{background:#2e8f5a}.res.L{background:#c9473f}
.pm .o{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pm .w{color:var(--muted);font-size:.78rem;white-space:nowrap}
@media (max-width:520px){.prev-grid{grid-template-columns:1fr}}
.rnd{font-size:.72rem;font-weight:600;letter-spacing:.1em;text-transform:uppercase;opacity:.8;margin-bottom:3px}
.filt{margin-top:-12px;display:flex;flex-wrap:wrap;gap:8px 24px}
h1 a{color:inherit;text-decoration:none}
h1 a:focus-visible{outline:3px solid var(--flag);outline-offset:4px}
.upd{margin:8px 0 0;font-size:.85rem;color:var(--muted)}
.find{margin:0 0 14px}
.find input{width:100%;max-width:360px;box-sizing:border-box;padding:9px 14px;font:inherit;font-size:.95rem;border-radius:999px;border:1px solid rgba(128,128,128,.55);background:var(--bg);color:inherit}
.find input:focus-visible{outline:3px solid var(--flag);outline-offset:2px}
.match-head{position:relative}
.hot{position:absolute;right:14px;top:50%;transform:translateY(-50%);font-size:.8rem;font-weight:600;padding:4px 12px;border-radius:999px;background:rgba(255,255,255,.65);color:#12301d;border:1px solid rgba(18,48,29,.3)}
@media (max-width:520px){.hot{position:static;transform:none;display:inline-block;margin-top:8px}}
.filt label{display:inline-flex;align-items:center;gap:8px;font-size:.92rem;color:var(--muted);cursor:pointer}
.filt input{width:18px;height:18px;margin:0;accent-color:var(--turf);cursor:pointer}
.filt input:focus-visible{outline:3px solid var(--flag);outline-offset:2px}
</style></head><body><div class="wrap">
<header><div class="kicker">Football highlights &middot; 2026-27</div><h1><a href="./">Football Highlights Hub</a></h1>
<p class="lede">Full-match highlights from NBC Sports, CBS Sports Golazo and ESPN FC.</p>
<p class="upd" id="upd"></p>
<div class="sync" id="sync"></div></header>
<div class="find"><input type="search" id="q" placeholder="Search clubs, for example Arsenal" aria-label="Search clubs" autocomplete="off"></div>
<div class="tabs" id="tabs" role="tablist" aria-label="Competitions"></div>
<div class="filt"><label><input type="checkbox" id="onlynew"> Hide watched matches</label><label><input type="checkbox" id="hotflag"> Flag high-scoring games</label></div>
<main class="list" id="list"><noscript><p class="later">This page needs JavaScript to show the video list.</p></noscript></main>
<div class="foot"><p>Only full-match highlights whose titles show no score are listed. YouTube's own video page may still show scores in related videos or comments. Table positions and form are as they were before kickoff, so they do not give away the result. On cup cards, the league and position are as of when the video was added. The Previous five matches boxes do show scores from each club's earlier games, which can give away the result of another match listed here.</p>
<p id="latest"></p><p>New videos are added about every quarter of an hour. A match that is finished but has no video yet is searched for by name, and this page picks new videos up on its own while it is open. Times are shown in your local time zone.</p></div>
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

  var byLeague = {}, leagues = [], active;
  function groupVideos(){
    byLeague = {};
    VIDEOS.forEach(function(v){ (byLeague[v.league] = byLeague[v.league] || []).push(v); });
    leagues = Object.keys(byLeague).sort(function(a, b){
      var ia = ORDER.indexOf(a), ib = ORDER.indexOf(b);
      if (ia < 0) ia = 999; if (ib < 0) ib = 999;
      return ia - ib || a.localeCompare(b);
    });
    if (!active || !byLeague[active]) active = leagues[0];
  }
  groupVideos();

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
  function ord(n){ var s = ["th", "st", "nd", "rd"], v = n % 100; return n + (s[(v - 20) % 10] || s[v] || s[0]); }
  function ctxEl(c){
    var d = el("div", "ctx");
    d.appendChild(el("span", "", ord(c.pos) + " · " + c.pts + " pts"));
    if (c.form) {
      var f = el("span", "form");
      f.setAttribute("aria-label", "Form before this match, oldest first: " + c.form.split("").join(" "));
      c.form.split("").forEach(function(r){ f.appendChild(el("i", "f" + r)); });
      d.appendChild(f);
    }
    if (c.zone) d.appendChild(el("span", "zone z-" + c.zc, c.zone));
    return d;
  }
  function tlEl(t){
    var d = el("div", "ctx");
    d.appendChild(el("span", "", t.lg + (t.pos ? " · " + ord(t.pos) : "")));
    return d;
  }
  function teamEl(name, c, t){
    var s = el("span", "team"); s.appendChild(badge(name));
    var tx = el("span", "tx"); tx.appendChild(el("span", "", name));
    if (c) tx.appendChild(ctxEl(c)); else if (t) tx.appendChild(tlEl(t));
    s.appendChild(tx); return s;
  }
  function matchTitle(m, ctx, tl){
    var h = el("h3", ""), parts = m.split(" v ");
    if (parts.length !== 2) { h.textContent = m; return h; }
    h.appendChild(teamEl(parts[0], ctx && ctx.a, tl && tl.a)); h.appendChild(el("span", "vs", "vs.")); h.appendChild(teamEl(parts[1], ctx && ctx.b, tl && tl.b));
    return h;
  }

  var seenMem = {}, seenGone = {};  // id -> time it was ticked / unticked, so devices can agree on the latest choice
  function lsGet(k){
    try { var o = JSON.parse(localStorage.getItem(k) || "{}"); if (o && typeof o === "object") return o; } catch (e) {}
    return {};
  }
  function seenLoad(){ seenMem = lsGet("hh-watched"); seenGone = lsGet("hh-unwatched"); }
  function seenSave(){
    try { localStorage.setItem("hh-watched", JSON.stringify(seenMem)); localStorage.setItem("hh-unwatched", JSON.stringify(seenGone)); } catch (e) {}
  }
  function seenPrune(){
    var live = {}; VIDEOS.forEach(function(v){ live[v.id] = 1; });
    var changed = false;
    [seenMem, seenGone].forEach(function(m){
      Object.keys(m).forEach(function(k){ if (!live[k]) { delete m[k]; changed = true; } });
    });
    if (changed) seenSave();
  }
  seenLoad(); seenPrune();
  var pushSeen = function(){};  // replaced by the sync code at the bottom once someone signs in
  function setSeen(id, on){
    var t = Date.now();
    if (on) { seenMem[id] = t; delete seenGone[id]; } else { delete seenMem[id]; seenGone[id] = t; }
    seenSave();
    pushSeen(id, on, t);
  }

  function prevEl(v){
    if (!v.ctx) return null;
    var names = v.match.split(" v "); if (names.length !== 2) return null;
    var cols = [];
    ["a", "b"].forEach(function(k, i){
      var c = v.ctx[k]; if (c && c.prev && c.prev.length) cols.push([names[i], c.prev]);
    });
    if (!cols.length) return null;
    var d = el("details", "prev"); d.appendChild(el("summary", "", "Previous five matches"));
    var g = el("div", "prev-grid");
    cols.forEach(function(col){
      var t = el("div", "pt"); t.appendChild(el("h4", "", col[0]));
      col[1].forEach(function(p){
        var r = p.g[0] > p.g[1] ? "W" : p.g[0] === p.g[1] ? "D" : "L";
        var m = el("div", "pm");
        var s = el("span", "res " + r, p.g[0] + "–" + p.g[1]);
        s.setAttribute("aria-label", ({W: "Won", D: "Drew", L: "Lost"})[r] + " " + p.g[0] + " to " + p.g[1]);
        m.appendChild(s);
        m.appendChild(el("span", "o", (p.h === "A" ? "at " : "v ") + p.o.replace(/ A?FC$/, "")));
        m.appendChild(el("span", "w", p.h + " · " + fmt(p.d + "T12:00:00Z", {month: "short", day: "numeric", timeZone: "UTC"})));
        t.appendChild(m);
      });
      g.appendChild(t);
    });
    d.appendChild(g); return d;
  }
  function card(v){
    var c = el("article", "match");
    var head = el("div", "match-head"); if (v.round) head.appendChild(el("div", "rnd", v.round)); head.appendChild(matchTitle(v.match, v.ctx, v.tl)); c.appendChild(head);
    var row = el("div", "row"); var t = el("div", "t");
    t.appendChild(el("div", "title", v.title));
    t.appendChild(el("div", "meta", v.channel + " \\u00b7 " + fmt(v.published, FULL)));
    if (hotOn && v.hs) head.appendChild(el("div", "hot", "🔥 High-scoring game"));
    row.appendChild(t);
    var a = el("a", "watch", "Watch");
    a.href = "https://www.youtube.com/watch?v=" + v.id; a.target = "_blank"; a.rel = "noopener";
    a.setAttribute("aria-label", "Watch on YouTube: " + v.match);
    var act = el("div", "act");
    var lab = el("label", "seen-box");
    var cb = document.createElement("input"); cb.type = "checkbox"; cb.checked = !!seenMem[v.id];
    cb.setAttribute("aria-label", "Mark as watched: " + v.match);
    lab.appendChild(cb); lab.appendChild(document.createTextNode("Watched"));
    if (cb.checked) c.classList.add("seen");
    cb.addEventListener("change", function(){
      if (cb.checked) c.classList.add("seen"); else c.classList.remove("seen");
      setSeen(v.id, cb.checked);
      if (fading[v.id]) { clearTimeout(fading[v.id].t1); clearTimeout(fading[v.id].t2); delete fading[v.id]; c.classList.remove("leaving"); c.classList.remove("fading"); c.style.maxHeight = ""; }
      if (cb.checked && hideSeen) fadeOut(v.id, c);
    });
    act.appendChild(lab); act.appendChild(a); row.appendChild(act); c.appendChild(row); var pv = prevEl(v); if (pv) c.appendChild(pv); return c;
  }

  function group(title, sub, vids){
    var sec = el("section", "week"); var h = el("div", "week-head");
    h.appendChild(el("h2", "", title)); h.appendChild(el("span", "", sub)); sec.appendChild(h);
    vids.forEach(function(v){ sec.appendChild(card(v)); });
    return sec;
  }
  function count(n){ return n + (n === 1 ? " match" : " matches"); }
  function newest(a){ return a.slice().sort(function(x, y){ return new Date(y.published) - new Date(x.published); }); }

  var hideSeen = false;
  try { hideSeen = localStorage.getItem("hh-hideseen") === "1"; } catch (e) {}
  var onlyNew = $("onlynew"); onlyNew.checked = hideSeen;
  onlyNew.addEventListener("change", function(){
    hideSeen = onlyNew.checked;
    try { localStorage.setItem("hh-hideseen", hideSeen ? "1" : "0"); } catch (e) {}
    rerender();
  });
  var hotOn = false;
  try { hotOn = localStorage.getItem("hh-hot") === "1"; } catch (e) {}
  var hotBox = $("hotflag"); hotBox.checked = hotOn;
  hotBox.addEventListener("change", function(){
    hotOn = hotBox.checked;
    try { localStorage.setItem("hh-hot", hotOn ? "1" : "0"); } catch (e) {}
    rerender();
  });
  var fading = {};
  function unseen(v){ return !seenMem[v.id] || !!fading[v.id]; }
  function fadeOut(id, c){
    var calm = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    var f = fading[id] = {};
    c.classList.add("fading");
    f.t1 = setTimeout(function(){
      if (calm) { done(); return; }
      c.style.maxHeight = c.offsetHeight + "px";
      void c.offsetHeight;
      c.classList.add("leaving"); c.style.maxHeight = "0px";
      f.t2 = setTimeout(done, 950);
    }, 900);
    function done(){ delete fading[id]; if (seenMem[id]) rerender(); }
  }

  // Club search: looks across every competition. Clearing the box or choosing a tab returns to the tabs.
  var query = "";
  function fold(s){
    var d = String(s).normalize("NFD"), o = "";
    for (var i = 0; i < d.length; i++) { var c = d.charCodeAt(i); if (c < 768 || c > 879) o += d.charAt(i); }
    return o.toLowerCase();
  }
  $("q").addEventListener("input", function(){ query = fold($("q").value).trim(); render(); });

  // "Updated ... ago": the time of the last successful run of the update job, read from GitHub.
  var lastRun = 0;
  function ago(ms){
    var m = Math.round(ms / 60000);
    if (m < 1) return "just now";
    if (m < 60) return m + (m === 1 ? " minute ago" : " minutes ago");
    var h = Math.round(m / 60);
    if (h < 48) return h + (h === 1 ? " hour ago" : " hours ago");
    return Math.round(h / 24) + " days ago";
  }
  function showUpd(){
    var u = $("upd");
    if (!lastRun) { u.textContent = ""; return; }
    var age = Date.now() - lastRun;
    u.textContent = "Updated " + ago(age) + (age > 3 * 3600 * 1000 ? ". Updates are running late, so the newest matches may be missing." : ".");
  }
  function loadRun(){
    fetch("https://api.github.com/repos/chwats/highlights-hub/actions/workflows/update.yml/runs?status=success&per_page=1", { cache: "no-store" })
      .then(function(r){ return r.ok ? r.json() : null; })
      .then(function(d){
        var r = d && d.workflow_runs && d.workflow_runs[0];
        if (r) { lastRun = new Date(r.updated_at).getTime(); showUpd(); }
      })
      .catch(function(){});
  }
  loadRun(); setInterval(showUpd, 60000);

  function render(){
    var tabs = $("tabs"); tabs.innerHTML = "";
    leagues.forEach(function(l){
      var b = el("button", "", l); b.type = "button"; b.setAttribute("role", "tab");
      b.setAttribute("aria-selected", l === active && !query ? "true" : "false");
      b.appendChild(el("span", "", String(hideSeen ? byLeague[l].filter(unseen).length : byLeague[l].length)));
      b.addEventListener("click", function(){ active = l; query = ""; $("q").value = ""; location.hash = slug(l); render(); });
      tabs.appendChild(b);
    });
    var list = $("list"); list.innerHTML = "";
    if (query) {
      var words = query.split(" ").filter(Boolean), any = false;
      $("latest").textContent = "";
      leagues.forEach(function(l){
        var vs = newest(byLeague[l]).filter(function(v){
          var h = fold(v.match);
          return words.every(function(w){ return h.indexOf(w) >= 0; }) && (!hideSeen || unseen(v));
        });
        if (vs.length) { any = true; list.appendChild(group(l, count(vs.length), vs)); }
      });
      if (!any) list.appendChild(el("p", "later", "No matches for that search."));
      return;
    }
    var all = newest(byLeague[active] || []);
    var vids = hideSeen ? all.filter(unseen) : all;
    $("latest").textContent = all.length ? "Latest " + active + " video posted " + fmt(all[0].published, FULL) + "." : "";
    if (!vids.length) { list.appendChild(el("p", "later", all.length ? "Nothing unwatched here. Untick the Hide watched matches box above to see everything." : "No highlights yet.")); return; }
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
  }

  if (!leagues.length) { $("list").appendChild(el("p", "later", "No highlights found yet.")); return; }
  fromHash(); window.addEventListener("hashchange", function(){ fromHash(); render(); });
  render();

  // Pick up new videos without a manual reload: re-read videos.json every 30 minutes, and when the tab is shown again.
  var lastJson = JSON.stringify(VIDEOS), lastCheck = Date.now();
  function refresh(){
    lastCheck = Date.now(); loadRun();
    fetch("videos.json?t=" + Date.now(), { cache: "no-store" })
      .then(function(r){ return r.ok ? r.json() : null; })
      .then(function(list){
        if (!list || !list.length) return;
        var j = JSON.stringify(list);
        if (j === lastJson) return;
        lastJson = j; VIDEOS = list; groupVideos();
        var y = window.scrollY; render(); window.scrollTo(0, y);
      })
      .catch(function(){});
  }
  setInterval(refresh, 30 * 60 * 1000);
  document.addEventListener("visibilitychange", function(){
    if (!document.hidden && Date.now() - lastCheck > 10 * 60 * 1000) refresh();
  });

  // Optional sync across devices. Sign in with Google and your ticks are kept in your own Firestore record.
  // The page works the same without it: ticks stay in this browser.
  var FB_CONFIG = {apiKey: "AIzaSyBwDF0YNCCS1phum9uLziNdPFvxIBy2N-c", authDomain: "game-highlights-hub.firebaseapp.com",
                   projectId: "game-highlights-hub", appId: "1:532162449701:web:cc0ab6a4e1c6f8652bcacc"};
  var FB_BASE = "https://www.gstatic.com/firebasejs/10.12.5/";
  var fbAuth = null, fbDb = null, fbDoc = null, fbUnsub = null, syncUser = null, syncNote = "";

  function loadScript(src, ok){
    var s = document.createElement("script"); s.src = src; s.onload = ok; s.onerror = function(){};
    document.head.appendChild(s);
  }
  function rerender(){ var y = window.scrollY; render(); window.scrollTo(0, y); }
  function noteError(e, what){
    var code = (e && e.code) || "error";
    syncNote = code === "auth/unauthorized-domain" ? "Sign-in is not switched on for this web address yet."
      : code === "permission-denied" || code === "firestore/permission-denied" ? "Sync is not allowed yet (database rules)."
      : what + " (" + code + ")";
    syncUI();
  }
  function syncUI(){
    var box = $("sync"); box.innerHTML = "";
    if (!fbAuth) return;
    if (syncUser) {
      box.appendChild(el("span", "", "Synced as " + (syncUser.displayName || syncUser.email || "your account")));
      var o = el("button", "", "Sign out"); o.type = "button";
      o.addEventListener("click", function(){ fbAuth.signOut(); });
      box.appendChild(o);
    } else {
      var b = el("button", "", "Sign in with Google to sync watched games"); b.type = "button";
      b.addEventListener("click", signIn);
      box.appendChild(b);
    }
    if (syncNote) box.appendChild(el("span", "", syncNote));
  }
  function signIn(){
    syncNote = "";
    var p = new firebase.auth.GoogleAuthProvider();
    fbAuth.signInWithPopup(p).catch(function(e){
      var c = e && e.code;
      if (c === "auth/popup-blocked" || c === "auth/operation-not-supported-in-this-environment") fbAuth.signInWithRedirect(p);
      else if (c !== "auth/popup-closed-by-user" && c !== "auth/cancelled-popup-request") noteError(e, "Sign-in failed");
    });
  }
  // The newest choice for each game wins, whichever device made it.
  function mergeRemote(w, u){
    var ids = {}, changed = false;
    [seenMem, seenGone, w, u].forEach(function(m){ Object.keys(m).forEach(function(k){ ids[k] = 1; }); });
    Object.keys(ids).forEach(function(id){
      var tw = Math.max(seenMem[id] || 0, w[id] || 0), tu = Math.max(seenGone[id] || 0, u[id] || 0);
      if (tw > tu) {
        if (seenMem[id] !== tw) { seenMem[id] = tw; changed = true; }
        delete seenGone[id];
      } else if (tu > 0) {
        if (seenMem[id]) { delete seenMem[id]; changed = true; }
        seenGone[id] = tu;
      }
    });
    seenPrune();
    return changed;
  }
  function initSync(){
    try { firebase.initializeApp(FB_CONFIG); fbAuth = firebase.auth(); fbDb = firebase.firestore(); } catch (e) { return; }
    fbAuth.getRedirectResult().catch(function(e){ noteError(e, "Sign-in failed"); });
    fbAuth.onAuthStateChanged(function(user){
      syncUser = user; syncNote = "";
      if (fbUnsub) { fbUnsub(); fbUnsub = null; }
      fbDoc = null; pushSeen = function(){};
      if (user) {
        fbDoc = fbDb.collection("users").doc(user.uid);
        pushSeen = function(id, on, t){
          var d = {}; d[on ? "w" : "u"] = {}; d[on ? "w" : "u"][id] = t;
          fbDoc.set(d, { merge: true }).catch(function(e){ noteError(e, "Could not save"); });
        };
        var first = true;
        fbUnsub = fbDoc.onSnapshot(function(snap){
          var d = snap.exists ? snap.data() : {};
          if (mergeRemote(d.w || {}, d.u || {})) { seenSave(); rerender(); }
          if (first) {
            first = false;
            fbDoc.set({ w: seenMem, u: seenGone }, { merge: true }).catch(function(e){ noteError(e, "Could not save"); });
          }
        }, function(e){ noteError(e, "Sync problem"); });
      }
      syncUI();
    });
  }
  loadScript(FB_BASE + "firebase-app-compat.js", function(){
    loadScript(FB_BASE + "firebase-auth-compat.js", function(){
      loadScript(FB_BASE + "firebase-firestore-compat.js", initSync);
    });
  });
})();
</script></body></html>
"""

if __name__ == "__main__":
    main()
