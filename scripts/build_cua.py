#!/usr/bin/env python3
"""Build the static data for Catholic U Live straight from catholicathletics.com (Sidearm).

Writes:
  data/schedule.json  every 2026-27 event, all sports, slimmed down
  data/rosters.json   every roster: number, name, position, class, hometown, photo, Instagram
  data/sports.json    sport list
  data/season.json    every Catholic player's line in every finished game

Sources (all public, no keys):
  /services/adaptive_components.ashx?type=scoreboard  the site-wide feed: every posted schedule, with line scores
  /sports/{slug}/roster   roster pages, parsed from HTML. Catholic runs an older Sidearm build with no /api/v2,
                          so there is no roster or per-sport schedule API like Kent State has.
  /api/livestats          box scores for the season rollup

Live scores are NOT built here. The page reads those from sidearmstats.com in the browser.

Usage: python3 scripts/build_ks.py [--no-rosters] [--no-season]
"""
import datetime, html, json, os, re, sys, urllib.request
from concurrent.futures import ThreadPoolExecutor

SITE = "https://catholicathletics.com"
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"
SEASON_START = "2026-07-01"
SEASON_END = "2027-07-01"

# Sidearm shortname -> the id the page uses
MAP = {"mbball": "mbb", "wbball": "wbb", "wvball": "vb", "football": "fb", "fhockey": "fh", "softball": "sb", "wsoc": "wsoc",
       "wlax": "wlax", "mgolf": "mgolf", "wgolf": "wgolf", "mtrack": "mtrack", "wtrack": "wtrack", "wrestling": "wrestling",
       "wwrestling": "wwrestling", "gymnastics": "gym", "cross": "cross", "baseball": "base", "msoc": "msoc", "mlax": "mlax", "mten": "mten", "wten": "wten",
       "mswim": "mswim", "wswim": "wswim", "swim": "swim", "mvball": "mvb", "mcross": "mcross", "wcross": "wcross", "mrow": "mrow", "wrow": "wrow", "rugby": "rugby"}
H2H = {"mbb", "wbb", "vb", "fb", "fh", "wsoc", "msoc", "wlax", "mlax", "sb", "wrestling", "wwrestling", "base", "mten", "wten", "mvb", "rugby"}
SLUG = {"mbb": "mens-basketball", "wbb": "womens-basketball", "vb": "womens-volleyball", "fb": "football", "fh": "field-hockey",
        "wsoc": "womens-soccer", "wlax": "womens-lacrosse", "sb": "softball", "mgolf": "mens-golf", "wgolf": "womens-golf",
        "wrestling": "wrestling", "wwrestling": "wwrestling", "gym": "gymnastics", "cross": "cross-country", "base": "baseball",
        "mtrack": "mens-track-and-field", "wtrack": "womens-track-and-field", "msoc": "mens-soccer", "mlax": "mens-lacrosse",
        "mten": "mens-tennis", "wten": "womens-tennis", "mswim": "mens-swimming-and-diving", "wswim": "womens-swimming-and-diving",
        "swim": "swimming-and-diving", "mvb": "mens-volleyball", "mcross": "mens-cross-country",
        "wcross": "womens-cross-country", "mrow": "mens-rowing", "wrow": "womens-rowing", "rugby": "rugby"}


class _Redirect(urllib.request.HTTPRedirectHandler):
    def http_error_308(self, req, fp, code, msg, headers):
        return self.http_error_302(req, fp, 302, msg, headers)


_OPENER = urllib.request.build_opener(_Redirect)


def fetch(url, timeout=30):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with _OPENER.open(req, timeout=timeout) as r:
            return r.read().decode("utf-8", "replace")
    except Exception as e:
        if "404" not in str(e):
            print("  fetch failed", url, e, file=sys.stderr)
        return ""


def jget(url):
    t = fetch(url)
    try:
        return json.loads(t) if t.strip() else None
    except Exception:
        return None


def absu(u):
    if not u:
        return None
    u = html.unescape(u)
    if u.startswith("//"):
        return "https:" + u
    if u.startswith("/"):
        return SITE + u
    if not u.startswith("http") and "." in u.split("/")[0]:
        return "https://" + u
    return u


_folder_cache = {}
IG = {}


def live_source(stats_url):
    """Where the live feed for a game lives: {"k":"sa","f":folder,"s":sport} or {"k":"sb"} or {"k":"link"}."""
    if not stats_url:
        return None
    stats_url = absu(stats_url)
    m = re.match(r"https?://(?:www\.)?sidearmstats\.com/([^/]+)/([^/?#]+)", stats_url)
    if m:
        return {"k": "sa", "f": m.group(1).lower(), "s": m.group(2).lower()}
    m = re.match(r"https?://([^/]+)/sidearmstats/([^/?#]+)", stats_url)
    if m:
        host, sport = m.group(1).lower(), m.group(2).lower()
        if host not in _folder_cache:
            page = fetch(f"https://{host}/sidearmstats/{sport}/summary")
            f = re.search(r'livestats_foldername\s*=\s*"([^"]+)"', page)
            _folder_cache[host] = f.group(1).lower() if f else None
        if _folder_cache[host]:
            return {"k": "sa", "f": _folder_cache[host], "s": sport}
    if "statbroadcast.com" in stats_url or "statb.us" in stats_url:
        return {"k": "sb"}
    return {"k": "link"}


def slim(g):
    res = g.get("result") or {}
    med = g.get("media") or {}
    ls = res.get("line_scores") or None
    opp = g.get("opponent") or {}
    out = {
        "id": g["id"], "sp": g["sport"]["shortname"], "d": g["date"], "u": g.get("date_utc"), "t": g.get("time"),
        "tbd": g.get("tbd"), "all": g.get("allday"), "ha": g.get("location_indicator"), "loc": g.get("location"),
        "conf": g.get("is_conference"), "opp": opp.get("title") or opp.get("name"), "logo": absu(opp.get("image")),
        "tour": g.get("tournament") or None, "st": g.get("status"), "res": res.get("status"), "us": res.get("team_score"),
        "them": res.get("opponent_score"), "box": bool(res.get("boxscore")), "video": med.get("video"), "tv": med.get("tv"),
        "stats": absu(med.get("stats")), "tix": med.get("tickets"), "aud": med.get("audio") or med.get("radio"), "story": absu((g.get("story") or {}).get("url")),
    }
    if ls and ls.get("periods"):
        out["ls"] = {"home": ls.get("this_team_is_home_team"), "p": ls.get("periods"), "h": ls.get("period_home_score"),
                     "a": ls.get("period_away_score"), "hn": ls.get("home_short_name"), "an": ls.get("away_short_name")}
    promo = " ".join(x or "" for x in [med.get("game_promotion_name"), (g.get("promotion") or {}).get("name"), opp.get("title"), opp.get("name")])
    pn = (med.get("game_promotion_name") or "").strip()
    if pn and g.get("location_indicator") == "H" and not re.search(r"exhib|club|course|field house|center|links|track|pool", pn, re.I):
        out["promo"] = pn  # theme nights: Senior Night, Kids Day...
    if re.search(r"exhib", promo, re.I):
        out["ex"] = True  # doesn't count toward the record or season stats
    if res.get("prescore") or res.get("postscore"):
        out["note"] = " ".join(x for x in [res.get("prescore"), res.get("postscore")] if x)
    return {k: v for k, v in out.items() if v not in (None, "", False)}


def from_v2(g):
    """A /api/v2/Schedule game, reshaped like a scoreboard-feed game so slim() can read it."""
    opp = g.get("opponent") or {}
    r = g.get("result") or {}
    m = g.get("media") or {}
    url = lambda x: x.get("url") if isinstance(x, dict) else x
    img = opp.get("image")
    tour = g.get("tournament")
    return {
        "id": g["id"], "date": g["date"], "date_utc": g.get("dateUtc"), "time": (g.get("time") or "").replace(" ET", ""),
        "tbd": g.get("tbd"), "allday": g.get("allDay"), "location_indicator": g.get("locationIndicator"),
        "location": g.get("location"), "is_conference": g.get("conference"),
        "opponent": {"title": opp.get("title"), "image": (img or {}).get("fullpath") if isinstance(img, dict) else img},
        "tournament": (tour.get("title") if isinstance(tour, dict) else tour) or None, "status": g.get("status"),
        "result": ({"status": r.get("status"), "team_score": r.get("teamScore"), "opponent_score": r.get("opponentScore"),
                    "boxscore": bool(r.get("boxscore")), "prescore": r.get("prescoreInfo"), "postscore": r.get("postscoreInfo")}
                   if r.get("status") else {}),
        "media": {"video": url(m.get("video")), "tv": m.get("tv"), "stats": url(m.get("stats")), "tickets": url(m.get("tickets")), "audio": url(m.get("audio")),
                  "game_promotion_name": g.get("gamePromotionText")},
        "story": {"url": url(r.get("recap"))} if r.get("recap") else None,
        "sport": {"shortname": g["sport"]["shortname"], "title": g["sport"]["title"]},
    }


def in_season(d):
    return SEASON_START <= (d or "") < SEASON_END


def learn_sports(feed):
    """Any sport in the feed we don't know yet still gets pulled in, keyed by its own shortname."""
    for g in feed:
        sp = g.get("sport") or {}
        sn = sp.get("shortname")
        if not sn or sp.get("non_sport") or sn in MAP:
            continue
        MAP[sn] = sn
        SLUG.setdefault(sn, re.sub(r"[^a-z0-9]+", "-", (sp.get("title") or sn).lower().replace("'", "")).strip("-"))
        if not re.search(r"golf|track|cross|swim|div|gym|rowing|crew|equest|bowl|ski|rifle", sp.get("title") or sn, re.I):
            H2H.add(sn)


def build_schedule(sports_api):
    feed = jget(f"{SITE}/services/adaptive_components.ashx?type=scoreboard&start=0&count=1500&sport_id=0") or []
    learn_sports(feed)
    games = {g["id"]: g for g in feed if in_season(g["date"]) and g["sport"]["shortname"] in MAP}
    n_feed = len(games)

    # per-sport schedules: scan the id range around each sport's current schedule
    ids = [s["scheduleId"] for s in sports_api if s.get("scheduleId") and s.get("shortName") in MAP]
    if not ids:
        scheds = []  # older Sidearm (Catholic): no /api/v2, the feed already has every posted schedule
    else:
      with ThreadPoolExecutor(12) as ex:
        scheds = list(ex.map(lambda i: jget(f"{SITE}/api/v2/Schedule/{i}"), range(min(ids) - 40, max(ids) + 15)))
    titles = {s["shortName"]: s for s in sports_api}
    for sc in scheds:
        if not sc or not sc.get("games") or sc.get("hidden"):
            continue
        for g in sc["games"]:
            if g.get("gameScheduleInclude") is False and g.get("gameCalendarExclude"):
                continue
            sn = (g.get("sport") or {}).get("shortname")
            if sn in MAP and in_season(g.get("date")) and g["id"] not in games:
                games[g["id"]] = from_v2(g)
    print(f"  feed {n_feed} events, +{len(games) - n_feed} from per-sport schedules")

    IG.update(sport_instagrams())
    games = list(games.values())
    with ThreadPoolExecutor(8) as ex:
        srcs = list(ex.map(lambda g: live_source((g.get("media") or {}).get("stats")), games))
    sports, out = {}, []
    for g, src in zip(games, srcs):
        sn = g["sport"]["shortname"]
        sid = MAP[sn]
        g2 = dict(g)
        g2["sport"] = dict(g["sport"], shortname=sid)
        s = slim(g2)
        if src:
            s["src"] = src
        out.append(s)
        api = titles.get(sn, {})
        sports.setdefault(sid, {"id": sid, "title": api.get("title") or g["sport"]["title"],
                                "g": api.get("globalSportGender") or g["sport"].get("gender"), "gs": sn,
                                "slug": SLUG.get(sid), "h2h": sid in H2H, "_roster": api.get("rosterId"),
                                "ig": api.get("instagramName") or IG.get(sid) or None})
    out.sort(key=lambda x: x.get("u") or x["d"])
    return out, sports


def ht(p):
    f, i = p.get("heightFeet"), p.get("heightInches")
    return f"{f}' {i or 0}''" if f else ""


def _txt(b, cls):
    m = re.search(r'class="sidearm-roster-player-' + cls + r'(?:\s[^"]*)?"[^>]*>(.*?)</(?:span|div|p)>', b, re.S)
    if not m:
        return ""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", m.group(1)))).strip()


def own_li(b):
    """Cut a chunk that starts just inside an <li> at that <li>'s own closing tag."""
    depth = 1
    for m in re.finditer(r"<li\b|</li\s*>", b, re.I):
        depth += -1 if m.group(0).startswith("</") else 1
        if depth == 0:
            return b[:m.start()]
    return b


def roster_html(sid):
    """Parse /sports/{slug}/roster. Catholic has no roster API."""
    page = fetch(f"{SITE}/sports/{SLUG[sid]}/roster")
    pl = []
    for b in page.split('<li class="sidearm-roster-player"')[1:]:
        b = b.split('<li class="sidearm-roster-player"')[0]
        b = own_li(b)  # the last player's chunk runs on into the coaches and the rest of the page
        url = re.search(r'data-player-url="([^"]+)"', b)
        nm = re.search(r'<h3>\s*<a[^>]*>([^<]+)</a>', b) or re.search(r'aria-label="([^"]+?) - View', b)
        if not nm:
            continue
        img = re.search(r'data-src="([^"?]+)', b) or re.search(r'<img[^>]+src="([^"?]+)', b)
        photo = absu(img.group(1)) if img else None
        if photo and re.search(r"silhouette|logo|placeholder|blank", photo, re.I):
            photo = None
        pos = _txt(b, "position-long-short") or _txt(b, "position")
        pos = re.sub(r"\s*\d+'.*$", "", pos).strip()
        ig = re.search(r'instagram\.com/([A-Za-z0-9_.]+)', b)
        prev = _txt(b, "previous-school")
        hs = _txt(b, "highschool")
        row = {"n": _txt(b, "jersey-number"), "nm": html.unescape(nm.group(1)).strip(), "pos": pos,
               "yr": _txt(b, "academic-year"), "ht": _txt(b, "height").replace('"', "''"), "wt": _txt(b, "weight"),
               "home": _txt(b, "hometown"), "hs": hs, "prev": prev if prev != hs else "", "ph": photo,
               "ig": ig.group(1) if ig else None, "url": absu(url.group(1)) if url else None}
        pl.append({k: v for k, v in row.items() if v})
    return pl


# Catholic's team Instagram handles end in a sport code; nav order doesn't line up with sports, so match by name.
IG_SUFFIX = {"base": "bsb", "sb": "sb", "fb": "fb", "fh": "fh", "mbb": "mbb", "wbb": "wbb", "mgolf": "mgolf", "wgolf": "wgolf",
             "mlax": "mlax", "wlax": "wlax", "mrow": "mrow", "wrow": "wrow", "msoc": "msoc", "wsoc": "wsoc", "mswim": "sd",
             "wswim": "sd", "mten": "mtennis", "wten": "wtennis", "mcross": "xctf", "wcross": "xctf", "mtrack": "xctf",
             "wtrack": "xctf", "vb": "vb", "rugby": "cuarfc"}


def sport_instagrams():
    """sport id -> team Instagram, only for handles the site actually links."""
    found = set(re.findall(r'instagram\.com/([A-Za-z0-9_.]+)', fetch(f"{SITE}/sports/mens-basketball/roster")))
    out = {}
    for sid, suf in IG_SUFFIX.items():
        for h in found:
            if h == suf or h.lower() == f"catholicu_{suf}":
                out[sid] = h
    return out


def build_rosters(sports):
    def one(sid):
        if not sports[sid].get("_roster"):
            return sid, roster_html(sid)
        rid = sports[sid].get("_roster")
        d = jget(f"{SITE}/api/v2/Rosters/{rid}") if rid else None
        pl = []
        for p in (d or {}).get("players") or []:
            if p.get("hide"):
                continue
            nm = f"{p.get('firstName') or ''} {p.get('lastName') or ''}".strip()
            photo = absu(((p.get("image") or {}).get("absoluteUrl")) or ((p.get("image") or {}).get("url")))
            if photo and re.search(r"silhouette|logo|placeholder", photo, re.I):
                photo = None
            slug = re.sub(r"[^a-z0-9]+", "-", nm.lower()).strip("-")
            row = {"n": p.get("jerseyNumber"), "nm": nm, "pos": p.get("positionShort"), "yr": p.get("academicYearShort"),
                   "ht": ht(p), "wt": f"{p['weight']} lbs" if p.get("weight") else "", "home": p.get("hometown"),
                   "hs": p.get("highSchool"), "prev": p.get("previousSchool") if p.get("previousSchool") != p.get("highSchool") else "",
                   "ph": photo, "ig": p.get("instagramUsername"),
                   "url": f"{SITE}/sports/{SLUG[sid]}/roster/{slug}/{p['rosterPlayerId']}"}
            pl.append({k: v for k, v in row.items() if v})
        return sid, pl
    with ThreadPoolExecutor(6) as ex:
        res = dict(ex.map(one, list(sports)))
    for sid, pl in res.items():
        print(f"  {sid:10} {len(pl):3} players  photos={sum(1 for p in pl if p.get('ph'))}  ig={sum(1 for p in pl if p.get('ig'))}")
    return res


SKIP_COLS = {"Uni", "Name", "Position", "PersonId", "CurrentlyInGame"}
MERGE_GROUPS = {"Starters": "Players", "Substitutes": "Players"}


def livestats(gid):
    r = fetch(f"{SITE}/api/livestats?game_id={gid}&detail=full&callback=cb")
    try:
        body = r[r.index("(") + 1:r.rindex(")")]
        return json.loads(body) if body.strip() else None
    except Exception:
        return None


def pkey(row):
    nm = (row.get("Name") or "").strip()
    last = nm.split(".", 1)[-1].strip() if "." in nm[:3] else nm.split(" ")[-1]
    return f"{(row.get('Uni') or '').lstrip('0') or '0'}|{re.sub('[^A-Z]', '', last.upper())}"


def is_us(team):
    nm = team.get("Name") or ""
    return bool(re.search(r"\bcatholic\b", nm, re.I)) or (team.get("Id") or "").upper() in ("CUA", "CATH", "CATHOLIC", "CU")


def build_season(sched):
    done = [g for g in sched if g.get("box") and g.get("res") in ("W", "L", "T") and not g.get("ex")]
    with ThreadPoolExecutor(8) as ex:
        boxes = list(ex.map(lambda g: livestats(g["id"]), done))
    season = {}
    for g, d in zip(done, boxes):
        if not d or not d.get("Game"):
            continue
        gm = d["Game"]
        side = ("HomeTeam" if is_us(gm["HomeTeam"]) else "VisitingTeam" if is_us(gm["VisitingTeam"])
                else "HomeTeam" if g.get("ha") == "H" else "VisitingTeam")
        st = (d.get("Stats") or {}).get(side) or {}
        sp = season.setdefault(g["sp"], {"keys": {}, "players": {}, "games": []})
        sp["games"].append(g["id"])
        for gname, grp in (st.get("PlayerGroups") or {}).items():
            gname2 = MERGE_GROUPS.get(gname, gname)
            keys = {k: v for k, v in (grp.get("Key") or {}).items() if k not in SKIP_COLS}
            sp["keys"].setdefault(gname2, {"t": MERGE_GROUPS.get(gname, grp.get("Title") or gname), "k": keys})
            for row in grp.get("Values") or []:
                vals = {k: row[k] for k in keys if row.get(k) not in (None, "")}
                if vals:
                    sp["players"].setdefault(pkey(row), {}).setdefault(str(g["id"]), {})[gname2] = vals
    for sid, sp in season.items():
        print(f"  season {sid:10} {len(sp['games']):3} games  {len(sp['players'])} players")
    return season


def dump(name, obj):
    with open(os.path.join(ROOT, name), "w") as f:
        json.dump(obj, f, separators=(",", ":"))


def build_news():
    raw = jget(f"{SITE}/services/adaptive_components.ashx?type=stories&count=40&start=0&sport_id=0") or []
    out = []
    for x in raw:
        sp = x.get("sport") or {}
        out.append({k: v for k, v in {
            "t": x.get("content_title") or x.get("title"),
            "u": x.get("content_url") or absu(x.get("url")),
            "img": x.get("content_image_url") or absu(x.get("image_source")),
            "d": x.get("content_date") or x.get("date"),
            "sp": sp.get("shortname"),
            "spn": x.get("sport_display") or sp.get("title"),
        }.items() if v})
    return [n for n in out if n.get("t") and n.get("u")]


def main():
    os.makedirs(ROOT, exist_ok=True)
    sports_api = jget(f"{SITE}/api/v2/Sports") or []
    sched, sports = build_schedule(sports_api)
    if len(sched) < 20:
        sys.exit(f"only {len(sched)} events came back; not overwriting data/")
    try:
        news = build_news()
        with open(os.path.join(ROOT, "news.json"), "w") as f:
            json.dump(news, f, separators=(",", ":"))
        print(f"news: {len(news)} stories")
    except Exception as e:
        print("news failed:", e)
    print(f"schedule: {len(sched)} events, {len(sports)} sports")
    if "--no-season" not in sys.argv:
        dump("season.json", build_season(sched))
    dump("schedule.json", {"built": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "games": sched})
    if "--no-rosters" not in sys.argv:
        dump("rosters.json", build_rosters(sports))
        for s in sports.values():
            s.pop("_roster", None)
            if not s.get("ig"):
                s.pop("ig", None)
        dump("sports.json", sorted(sports.values(), key=lambda s: s["title"]))


if __name__ == "__main__":
    main()
