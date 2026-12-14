#!/usr/bin/env python3
"""Edge Board daily builder.

Writes data/picks.json and data/espn_<league>.json from free public sources:
  * ESPN scoreboards  -> DraftKings moneylines -> no-vig "fair" price
  * ESPN game summary -> ESPN Analytics win projection (FPI / BPI) = "model"
  * Kalshi public API -> live ask price for each team, plus Kalshi's trading fee
  * data/overrides.json -> your manual notes (goalies, injuries) win over everything

Standard library only, so it runs on the Mac's built-in python3 with no installs.
Tune thresholds in config.json.
"""
import datetime as dt
import json
import math
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
TZ = ZoneInfo("America/Chicago")
ESPN = "https://site.api.espn.com/apis/site/v2/sports/"
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"

LEAGUES = {
    "nfl": {"path": "football/nfl", "week": True, "boards": ["scoreboard"], "kalshi": "KXNFLGAME"},
    "ncaaf": {"path": "football/college-football", "week": True,
              "boards": ["scoreboard?limit=200", "scoreboard?seasontype=3&limit=200", "scoreboard?groups=81&limit=200"],
              "kalshi": "KXNCAAFGAME"},
    "ncaab": {"path": "basketball/mens-college-basketball", "week": False,
              "boards": ["scoreboard?dates={d}&groups=50&limit=400"], "kalshi": "KXNCAAMBGAME"},
    "nhl": {"path": "hockey/nhl", "week": False, "boards": ["scoreboard?dates={d}"], "kalshi": "KXNHLGAME"},
}

DEFAULT_CONFIG = {
    "model_weight": 0.5,     # blended model = weight*ESPN + (1-weight)*market fair price
    "lean_edge": 1.0,        # blended model minus Kalshi price, in points, after Kalshi fee
    "value_edge": 2.0,
    "max_raw_edge": 10,      # ESPN this far off the market = stale model or news; flag "Check", don't play
    "bowl_max_rating": "Lean",  # bowl games capped at Lean (opt-outs, coaching changes)
    "buy_margin": 1.0,       # buyAt = highest price that still leaves this many points after fee
    "skip_favorite_at": 88,  # skip games where either side's fair price is this high or higher
    "kalshi_fee_coef": 0.07, # Kalshi taker fee = coef * P * (1-P) per $1 contract
    "use_kalshi": True,
    "pinnacle_hours": [8, 17],
    "pinnacle_veto": True,      # no play unless Pinnacle also beats the Kalshi price after fee  # CT hours to pull Pinnacle (each pull = 4 of your 500 free monthly requests)
}

LOG = []


def log(*a):
    msg = " ".join(str(x) for x in a)
    LOG.append(msg)
    print(msg, flush=True)


def get_json(url, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 EdgeBoard/1.0", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:  # network hiccup or 5xx
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"{url}: {last}")


def num(x):
    try:
        v = float(str(x).replace("%", "").strip())
        return v if math.isfinite(v) else None
    except Exception:
        return None


def implied(ml):
    m = num(str(ml).lower().replace("even", "100")) if ml is not None else None
    if m is None or m == 0:
        return None
    return 100 / (m + 100) if m > 0 else -m / (-m + 100)


def fee_cents(price_cents, coef):
    p = price_cents / 100
    return math.ceil(coef * p * (1 - p) * 100 * 100) / 100  # cents, rounded up like Kalshi


def ct_date(iso):
    return dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(TZ).date()


# ---------------------------------------------------------------- ESPN
def load_board(lg, day):
    L = LEAGUES[lg]
    d = day.strftime("%Y%m%d")
    events = {}
    for b in L["boards"]:
        try:
            j = get_json(ESPN + L["path"] + "/" + b.format(d=d))
            for e in j.get("events", []):
                events[e["id"]] = e
        except Exception as e:
            log(f"  ! {lg} board failed: {e}")
    out = []
    for e in events.values():
        gd = ct_date(e["date"])
        if L["week"]:
            if not (day <= gd <= day + dt.timedelta(days=6)):
                continue
        elif gd != day:
            continue
        out.append(e)
    return out


def parse_game(e):
    c = e["competitions"][0]
    cs = {x["homeAway"]: x for x in c["competitors"]}
    o = (c.get("odds") or [{}])[0]
    ml = o.get("moneyline") or {}
    am = ((ml.get("away") or {}).get("close") or {}).get("odds")
    hm = ((ml.get("home") or {}).get("close") or {}).get("odds")
    if am is None:
        am = (o.get("awayTeamOdds") or {}).get("moneyLine")
    if hm is None:
        hm = (o.get("homeTeamOdds") or {}).get("moneyLine")
    ia, ih = implied(am), implied(hm)
    fa = fh = None
    if ia and ih:
        fa, fh = ia / (ia + ih) * 100, ih / (ia + ih) * 100
    st = (e.get("status") or {}).get("type") or {}
    return {
        "id": e["id"], "date": e["date"], "state": st.get("state"),
        "away": cs["away"]["team"], "home": cs["home"]["team"],
        "fairAway": fa, "fairHome": fh,
        "bowl": (c.get("type") or {}).get("abbreviation") == "Bowl Game",
    }


def espn_summary(lg, g):
    try:
        return get_json(f"{ESPN}{LEAGUES[lg]['path']}/summary?event={g['id']}")
    except Exception as e:
        log(f"  ! summary {g['id']}: {e}")
        return {}


def espn_model(j, g):
    """ESPN Analytics pregame projection (FPI for football, BPI for college hoops)."""
    p = (j or {}).get("predictor") or {}
    h, a = p.get("homeTeam") or {}, p.get("awayTeam") or {}
    hp, ap = num(h.get("gameProjection")), num(a.get("gameProjection"))
    if hp is None and ap is None:
        return None, None
    if str(h.get("id", g["home"]["id"])) == str(g["away"]["id"]):
        hp, ap = ap, hp
    if hp is None:
        hp = 100 - ap
    if ap is None:
        ap = 100 - hp
    tot = hp + ap
    return ap / tot * 100, hp / tot * 100


def espn_details(j, g):
    """Injuries, last five, season series and team stat comparison from the ESPN summary."""
    out = {}
    abbr = {str(g["away"]["id"]): "away", str(g["home"]["id"]): "home"}
    try:
        inj = {}
        for t in j.get("injuries") or []:
            side = abbr.get(str((t.get("team") or {}).get("id")))
            if not side:
                continue
            rows = []
            for i in t.get("injuries") or []:
                ath = i.get("athlete") or {}
                st = i.get("status") or ((i.get("type") or {}).get("description")) or ""
                if str(st).lower() in ("active",):
                    continue
                pos = ((ath.get("position") or {}).get("abbreviation")) or ""
                rows.append(f"{ath.get('displayName', '?')}{' ' + pos if pos else ''}: {st}")
            inj[side] = rows[:8]
        if inj:
            out["injuries"] = inj
    except Exception:
        pass
    try:
        l5 = {}
        for t in j.get("lastFiveGames") or []:
            side = abbr.get(str((t.get("team") or {}).get("id")))
            if not side:
                continue
            rows = []
            for e in t.get("events") or []:
                opp = (e.get("opponent") or {}).get("abbreviation", "")
                rows.append(f"{e.get('gameResult', '')} {e.get('score', '')} {e.get('atVs', 'vs')} {opp}".strip())
            l5[side] = rows[:5]
        if l5:
            out["last5"] = l5
    except Exception:
        pass
    try:
        ss = j.get("seasonseries") or []
        if ss:
            out["series"] = [x.get("summary") or x.get("description") for x in ss if x.get("summary") or x.get("description")][:2]
    except Exception:
        pass
    try:
        stats = {}
        for t in (j.get("boxscore") or {}).get("teams") or []:
            side = abbr.get(str((t.get("team") or {}).get("id")))
            if side:
                stats[side] = {s.get("label") or s.get("name"): s.get("displayValue") for s in t.get("statistics") or [] if s.get("displayValue") not in (None, "")}
        if stats.get("away") and stats.get("home"):
            keys = [k for k in stats["away"] if k in stats["home"]][:10]
            out["stats"] = [[k, stats["away"][k], stats["home"][k]] for k in keys]
    except Exception:
        pass
    return out


# ---------------------------------------------------------------- Kalshi
MONTHS = {m: i for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}


def norm(s):
    import unicodedata
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    s = s.lower().replace("&", " and ").replace(".", "")
    s = re.sub(r"\bst\b", "state", s)
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def team_keys(t):
    keys = {norm(t.get(k)) for k in ("displayName", "shortDisplayName", "location", "name", "abbreviation") if t.get(k)}
    keys.add(norm(f"{t.get('location', '')} {t.get('name', '')}"))
    return {k for k in keys if k}


def team_matches(t, label):
    lab = norm(label)
    if not lab:
        return False
    keys = team_keys(t)
    return lab in keys or any(lab == k or lab.startswith(k + " ") or k.startswith(lab + " ") for k in keys if len(k) > 3)


def ask_cents(m, side="yes"):
    v = num(m.get(f"{side}_ask_dollars"))
    v = v * 100 if v is not None else num(m.get(f"{side}_ask"))
    return v if v is not None and 0 < v < 100 else None


def kalshi_markets(series):
    events = {}
    cursor = ""
    for _ in range(10):
        q = {"series_ticker": series, "status": "open", "limit": 1000}
        if cursor:
            q["cursor"] = cursor
        j = get_json(f"{KALSHI}/markets?{urllib.parse.urlencode(q)}")
        for m in j.get("markets", []):
            events.setdefault(m.get("event_ticker", ""), []).append(m)
        cursor = j.get("cursor") or ""
        if not cursor:
            break
    return events


def ticker_date(tk):
    m = re.search(r"-(\d{2})([A-Z]{3})(\d{2})", tk or "")
    if not m or m.group(2) not in MONTHS:
        return None
    try:
        return dt.date(2000 + int(m.group(1)), MONTHS[m.group(2)], int(m.group(3)))
    except ValueError:
        return None


def kalshi_for(g, events):
    gd = dt.datetime.fromisoformat(g["date"].replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York")).date()
    for tk, mkts in events.items():
        d = ticker_date(tk)
        if d and abs((d - gd).days) > 1:
            continue
        a = h = None
        for m in mkts:
            label = m.get("yes_sub_title") or m.get("subtitle") or ""
            if team_matches(g["away"], label):
                a = m
            elif team_matches(g["home"], label):
                h = m
        if a or h:
            if a and h:
                return ask_cents(a), ask_cents(h), tk
            # one-market events: the NO side is the other team
            only = a or h
            yes, no = ask_cents(only), ask_cents(only, "no")
            return (yes, no, tk) if a else (no, yes, tk)
    return None, None, None


# ---------------------------------------------------------------- MoneyPuck (NHL)
def get_text(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) EdgeBoard/1.0"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read().decode("utf-8", "replace")


def moneypuck_games(day):
    """MoneyPuck's daily page: win % for each team and confirmed starting goalies. Left team = away."""
    html = get_text(f"https://moneypuck.com/moneypuck/dates/{day:%Y%m%d}.htm")
    out = []
    for row in re.split(r"<tr[ >]", html, flags=re.I)[1:]:
        teams = re.findall(r'alt="([^"]+)"', row)
        pcts = [float(x) for x in re.findall(r"<h2>\s*([\d.]+)%\s*</h2>", row, flags=re.I)]
        if len(teams) < 2 or len(pcts) < 2:
            continue
        starters = re.findall(r"Starter:\s*([^<]+)<", row)
        live = "Chance of Winning" in row  # game already started: these are in-game odds, skip
        out.append({"away": teams[0], "home": teams[1], "pa": pcts[0], "ph": pcts[1],
                    "starters": [x.strip() for x in starters], "live": live})
    return out


def moneypuck_for(g, mp):
    for m in mp:
        if team_matches(g["away"], m["away"]) and team_matches(g["home"], m["home"]) and not m["live"]:
            tot = m["pa"] + m["ph"]
            return m["pa"] / tot * 100, m["ph"] / tot * 100, m["starters"]
    return None, None, []


# ---------------------------------------------------------------- Pinnacle (The Odds API)
ODDS_SPORT = {"nfl": "americanfootball_nfl", "ncaaf": "americanfootball_ncaaf",
              "ncaab": "basketball_ncaab", "nhl": "icehockey_nhl"}
ODDS_KEY_FILE = os.path.expanduser("~/.edgeboard_odds_key")          # never inside the repo
ODDS_CACHE = os.path.expanduser("~/.edgeboard_pinnacle_cache.json")  # reused between pulls


def pinnacle_all(now, cfg):
    """Pull Pinnacle moneylines only at the configured hours (free plan = 500 requests/month)."""
    try:
        cache = json.load(open(ODDS_CACHE))
    except Exception:
        cache = {}
    if not os.path.exists(ODDS_KEY_FILE):
        return cache.get("data", {})
    key = open(ODDS_KEY_FILE).read().strip()
    due = os.environ.get("PULL_PINNACLE") == "1" or now.hour in cfg.get("pinnacle_hours", [8, 17]) and cache.get("stamp", "")[:13] != now.strftime("%Y-%m-%dT%H")
    if not key or not due:
        return cache.get("data", {})
    data = {}
    for lg, sport in ODDS_SPORT.items():
        q = urllib.parse.urlencode({"apiKey": key, "bookmakers": "pinnacle", "markets": "h2h,spreads,totals", "oddsFormat": "american"})
        try:
            data[lg] = get_json(f"https://api.the-odds-api.com/v4/sports/{sport}/odds?{q}", tries=1)
        except Exception as e:
            log(f"  ! pinnacle {lg}: {str(e).replace(key, '***')}")
    if data:
        json.dump({"stamp": now.strftime("%Y-%m-%dT%H:%M"), "data": data}, open(ODDS_CACHE, "w"))
        log(f"  pinnacle: pulled {sum(len(v) for v in data.values())} events")
    return data or cache.get("data", {})


def pinnacle_event(g, events):
    gt = dt.datetime.fromisoformat(g["date"].replace("Z", "+00:00"))
    for ev in events or []:
        try:
            et = dt.datetime.fromisoformat(ev["commence_time"].replace("Z", "+00:00"))
        except Exception:
            continue
        if abs((et - gt).total_seconds()) <= 12 * 3600 and team_matches(g["away"], ev.get("away_team")) \
                and team_matches(g["home"], ev.get("home_team")):
            return ev
    return None


def pinnacle_markets(ev):
    """No-vig Pinnacle numbers: ml (away%, home%), spread (home line, away cover%, home cover%), total (line, over%, under%)."""
    out = {}
    if not ev:
        return out
    for bk in ev.get("bookmakers", []):
        for mk in bk.get("markets", []):
            oc = mk.get("outcomes", [])
            if mk.get("key") == "h2h":
                px = {o["name"]: implied(o["price"]) for o in oc}
                ia, ih = px.get(ev["away_team"]), px.get(ev["home_team"])
                if ia and ih:
                    out["ml"] = (ia / (ia + ih) * 100, ih / (ia + ih) * 100)
            elif mk.get("key") == "spreads":
                d = {o["name"]: o for o in oc}
                a, h = d.get(ev["away_team"]), d.get(ev["home_team"])
                if a and h and h.get("point") is not None:
                    ia, ih = implied(a["price"]), implied(h["price"])
                    if ia and ih:
                        out["spread"] = (float(h["point"]), ia / (ia + ih) * 100, ih / (ia + ih) * 100)
            elif mk.get("key") == "totals":
                d = {o["name"].lower(): o for o in oc}
                o_, u_ = d.get("over"), d.get("under")
                if o_ and u_ and o_.get("point") is not None:
                    io, iu = implied(o_["price"]), implied(u_["price"])
                    if io and iu:
                        out["total"] = (float(o_["point"]), io / (io + iu) * 100, iu / (io + iu) * 100)
    return out


def pinnacle_for(g, events):
    return pinnacle_markets(pinnacle_event(g, events)).get("ml", (None, None))


# ---------------------------------------------------------------- spreads & totals
SD = {"nfl": (13.5, 13.5), "ncaaf": (16.0, 16.0), "ncaab": (11.0, 11.0), "nhl": (2.3, 2.2)}  # (margin, total)


def ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def shift_prob(p_at_line, line, strike, sd):
    """Move a probability of 'more than line' to 'more than strike' with a normal approximation."""
    p = min(max(p_at_line / 100, 0.01), 0.99)
    lo, hi = -10.0, 10.0
    for _ in range(60):  # z such that 1-ncdf(z) = p
        mid = (lo + hi) / 2
        if 1 - ncdf(mid) > p:
            lo = mid
        else:
            hi = mid
    mean = line - lo * sd  # P(X > line) = p  ->  (line - mean)/sd = z
    return (1 - ncdf((strike - mean) / sd)) * 100


def kalshi_series(lg, kind):
    base = LEAGUES[lg]["kalshi"].replace("GAME", "")
    return f"{base}{kind}"


def kalshi_lines(g, events):
    """Kalshi markets for this game in a spread or total series: list of (team_or_None, strike, yes_ask, no_ask, ticker)."""
    gd = dt.datetime.fromisoformat(g["date"].replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York")).date()
    keys_a, keys_h = team_keys(g["away"]), team_keys(g["home"])
    out = []
    for tk, mkts in events.items():
        d = ticker_date(tk)
        if d and abs((d - gd).days) > 1:
            continue
        title = norm(" ".join(filter(None, [mkts[0].get("title"), mkts[0].get("event_title")])))
        has_a = any(k and k in title for k in keys_a if len(k) > 3)
        has_h = any(k and k in title for k in keys_h if len(k) > 3)
        if not (has_a and has_h):
            # fall back to the market labels
            labels = " ".join(norm(m.get("yes_sub_title") or "") for m in mkts)
            has_a = has_a or any(k in labels for k in keys_a if len(k) > 3)
            has_h = has_h or any(k in labels for k in keys_h if len(k) > 3)
        if not (has_a and has_h):
            continue
        for m in mkts:
            strike = num(m.get("floor_strike"))
            if strike is None:
                mm = re.search(r"(\d+(?:\.\d+)?)", m.get("yes_sub_title") or m.get("subtitle") or "")
                strike = float(mm.group(1)) if mm else None
            if strike is None:
                continue
            lab = m.get("yes_sub_title") or m.get("title") or ""
            team = "away" if team_matches(g["away"], re.sub(r"\s*(wins by|by|over)\b.*$", "", lab, flags=re.I)) else \
                   "home" if team_matches(g["home"], re.sub(r"\s*(wins by|by|over)\b.*$", "", lab, flags=re.I)) else None
            out.append((team, strike, ask_cents(m), ask_cents(m, "no"), m.get("ticker")))
    return out


def lean_rows(lg, g, pm, dk, ksp, ktot, cfg):
    """Spread and total leans: Pinnacle no-vig probability vs Kalshi ask (or DraftKings price if no Kalshi market)."""
    rows, coef = [], cfg["kalshi_fee_coef"]
    sd_m, sd_t = SD[lg]

    def add(market, pick, fair, price, src, line_note):
        if fair is None or price is None:
            return
        fee = fee_cents(price, coef) if src == "Kalshi" else 0
        edge = fair - price - fee
        buy = None
        for c in range(99, 0, -1):
            if fair - c - (fee_cents(c, coef) if src == "Kalshi" else 0) >= cfg["lean_edge"]:
                buy = c
                break
        rows.append({"market": market, "pick": pick, "fair": round(fair, 1), "price": round(price), "src": src,
                     "edge": round(edge, 1), "buyAt": buy if src == "Kalshi" else None,
                     "rating": "Lean" if edge >= cfg["lean_edge"] else "Pass", "line": line_note})

    an, hn = team_label(g["away"], lg), team_label(g["home"], lg)
    if "total" in pm:
        line, po, pu = pm["total"]
        note = f"Pinnacle total {line:g}: Over {po:.0f}% / Under {pu:.0f}%"
        used = False
        for team, strike, ya, na, tk in ktot:
            if abs(strike - line) > 3:
                continue
            p_over = shift_prob(po, line, strike, sd_t)
            add("Total", f"Over {strike:g}", p_over, ya, "Kalshi", note)
            add("Total", f"Under {strike:g}", 100 - p_over, na, "Kalshi", note)
            used = True
        if not used and dk.get("total"):
            dl, do, du = dk["total"]
            p_over = shift_prob(po, line, dl, sd_t)
            add("Total", f"Over {dl:g} (DraftKings)", p_over, do, "DraftKings", note)
            add("Total", f"Under {dl:g} (DraftKings)", 100 - p_over, du, "DraftKings", note)
    if "spread" in pm:
        hline, pa, ph = pm["spread"]  # home line, e.g. -3.5 means home favored by 3.5
        note = f"Pinnacle spread {hn} {hline:+g}: {an} {pa:.0f}% / {hn} {ph:.0f}%"
        used = False
        for team, strike, ya, na, tk in ksp:
            if team is None:
                continue
            # Kalshi: YES = team wins by more than strike. P(home margin > s) from Pinnacle home cover at -hline.
            if team == "home":
                p_yes = shift_prob(ph, -hline, strike, sd_m)
                nm = hn
            else:
                p_yes = shift_prob(pa, hline, strike, sd_m)
                nm = an
            if abs(strike - (-hline if team == "home" else hline)) > 7:
                continue
            add("Spread", f"{nm} by {strike:g}+", p_yes, ya, "Kalshi", note)
            add("Spread", f"{nm} NOT by {strike:g}+", 100 - p_yes, na, "Kalshi", note)
            used = True
        if not used and dk.get("spread"):
            dhl, dpa, dph = dk["spread"]
            p_h = shift_prob(ph, -hline, -dhl, sd_m)
            add("Spread", f"{hn} {dhl:+g} (DraftKings)", p_h, dph, "DraftKings", note)
            add("Spread", f"{an} {-dhl:+g} (DraftKings)", 100 - p_h, dpa, "DraftKings", note)
    rows = [r for r in rows if r["edge"] > -50]
    best = {}
    for r in rows:  # keep the best row per market+side direction
        k = (r["market"], re.sub(r"[\d.+-]+", "", r["pick"]).strip())
        if k not in best or r["edge"] > best[k]["edge"]:
            best[k] = r
    return sorted(best.values(), key=lambda r: -r["edge"])


def dk_lines(e):
    """DraftKings spread/total prices from the ESPN scoreboard, as implied cents (with vig)."""
    out = {}
    try:
        o = (e["competitions"][0].get("odds") or [{}])[0]
        ps = o.get("pointSpread") or {}
        hl = num(((ps.get("home") or {}).get("close") or {}).get("line"))
        ho = implied(((ps.get("home") or {}).get("close") or {}).get("odds"))
        ao = implied(((ps.get("away") or {}).get("close") or {}).get("odds"))
        if hl is not None and ho and ao:
            out["spread"] = (hl, ao * 100, ho * 100)
        tt = o.get("total") or {}
        ov, un = (tt.get("over") or {}).get("close") or {}, (tt.get("under") or {}).get("close") or {}
        line = num(re.sub(r"[ou]", "", str(ov.get("line") or ""))) or num(o.get("overUnder"))
        io, iu = implied(ov.get("odds")), implied(un.get("odds"))
        if line is not None and io and iu:
            out["total"] = (line, io * 100, iu * 100)
    except Exception:
        pass
    return out


# ---------------------------------------------------------------- rules# ---------------------------------------------------------------- rules
def team_label(t, lg):
    if lg in ("ncaab", "ncaaf"):
        return t.get("shortDisplayName") or t.get("location")
    return t.get("shortDisplayName") or t.get("name")


def rate(lg, g, ma, mh, ka, kh, cfg, sources=None, extra_note=None):
    fa, fh = g["fairAway"], g["fairHome"]
    rec = {"league": lg, "fairAway": fa, "fairHome": fh, "modelAway": ma, "modelHome": mh, "auto": True}
    if sources:
        rec["models"] = {k: [round(a, 1), round(h, 1)] for k, (a, h) in sources.items()}
    if extra_note:
        rec["note"] = extra_note
    if ka is not None:
        rec["kalshiAway"], rec["kalshiHome"] = round(ka), (round(kh) if kh is not None else None)
    if fa is None or fh is None:
        rec.update(pick="No line yet", rating="Skip")
        return rec
    if max(fa, fh) >= cfg["skip_favorite_at"]:
        rec.update(pick="Skip (heavy favorite, little upside)", rating="Skip")
        return rec
    if ma is None:
        rec.update(pick="Pass (no model read)", rating="Pass")
        return rec
    w = cfg["model_weight"]
    ba, bh = w * ma + (1 - w) * fa, w * mh + (1 - w) * fh
    rec.update(modelAway=ba, modelHome=bh, rawAway=ma, rawHome=mh)
    best = None
    for side, model, raw, fair, k in (("away", ba, ma, fa, ka), ("home", bh, mh, fh, kh)):
        price = k if k is not None and 1 <= k <= 99 else fair
        net = model - price - fee_cents(price, cfg["kalshi_fee_coef"])
        if best is None or net > best[1]:
            best = (side, net, model, price, k is not None, raw - price)
    side, net, model, price, live, raw_edge = best
    rec["netEdge"] = round(net, 1)
    rec["priceSource"] = "Kalshi ask" if live else "fair (no Kalshi market found)"
    team = g[side]
    if raw_edge > cfg["max_raw_edge"]:
        rec.update(pick=f"Check news: ESPN is {raw_edge:.0f} pts above market on {team_label(team, lg)}",
                   rating="Check", side=side,
                   note="A gap this big usually means the market knows something the model doesn't (opt-outs, injuries, lineup). Not a play unless you confirm otherwise.")
        return rec
    if net < cfg["lean_edge"]:
        rec.update(pick="Pass (priced fairly)", rating="Pass")
        return rec
    if sources and "Pinnacle" in sources and cfg.get("pinnacle_veto", True):
        pin = sources["Pinnacle"][0 if side == "away" else 1]
        if pin - price - fee_cents(price, cfg["kalshi_fee_coef"]) < 0:
            rec.update(pick="Pass (Pinnacle says Kalshi is priced right)", rating="Pass",
                       note=f"Model likes {team_label(team, lg)}, but Pinnacle has them at {pin:.0f}% vs Kalshi {price:.0f}¢. The sharp market disagrees with the model.")
            return rec
    buy = None
    for c in range(99, 0, -1):
        if model - c - fee_cents(c, cfg["kalshi_fee_coef"]) >= cfg["buy_margin"]:
            buy = c
            break
    rating = "Value" if net >= cfg["value_edge"] else "Lean"
    if g.get("bowl") and rating == "Value" and cfg.get("bowl_max_rating") == "Lean":
        rating = "Lean"
        rec["note"] = ((rec.get("note") or "") + " Bowl game: capped at Lean until opt-out news settles.").strip()
    rec.update(pick=f"{team_label(team, lg)} to win", side=side, buyAt=buy, rating=rating)
    return rec


# ---------------------------------------------------------------- main
def main():
    cfg = dict(DEFAULT_CONFIG)
    cpath = os.path.join(ROOT, "config.json")
    if os.path.exists(cpath):
        cfg.update(json.load(open(cpath)))
    day = dt.datetime.now(TZ).date()
    if len(sys.argv) > 1:
        day = dt.date.fromisoformat(sys.argv[1])
    log(f"Edge Board build for {day} ({dt.datetime.now(TZ):%H:%M} CT)")

    try:
        ov = json.load(open(os.path.join(DATA, "overrides.json")))
    except Exception:
        ov = {"games": {}}

    games, counts, fetched = {}, {}, dt.datetime.now(TZ).isoformat(timespec="minutes")
    pin = pinnacle_all(dt.datetime.now(TZ), cfg)
    details = {}
    for lg, L in LEAGUES.items():
        evs = load_board(lg, day)
        if evs:
            with open(os.path.join(DATA, f"espn_{lg}.json"), "w") as f:
                json.dump({"fetched": fetched, "events": evs}, f)
        kal, ksp_ev, ktot_ev = {}, {}, {}
        if cfg["use_kalshi"]:
            try:
                kal = kalshi_markets(L["kalshi"])
            except Exception as e:
                log(f"  ! kalshi {lg}: {e}")
            for kind, store in (("SPREAD", ksp_ev), ("TOTAL", ktot_ev)):
                try:
                    store.update(kalshi_markets(kalshi_series(lg, kind)))
                except Exception as e:
                    log(f"  ! kalshi {lg} {kind.lower()}: {e}")
        mp = []
        if lg == "nhl":
            try:
                mp = moneypuck_games(day)
                log(f"  moneypuck: {len(mp)} games")
            except Exception as e:
                log(f"  ! moneypuck: {e}")
        n = matched = leans = 0
        for e in evs:
            g = parse_game(e)
            if g["state"] != "pre":
                continue
            n += 1
            sources, note = {}, None
            summ = espn_summary(lg, g)
            time.sleep(0.15)
            if g["fairAway"] is not None:
                if lg != "nhl":
                    a, h = espn_model(summ, g)
                    if a is not None:
                        sources["ESPN"] = (a, h)
                else:
                    a, h, st = moneypuck_for(g, mp)
                    if a is not None:
                        sources["MoneyPuck"] = (a, h)
                        note = ("Starters: " + " vs ".join(st) + " (MoneyPuck)") if len(st) == 2 else "Goalies not confirmed yet; recheck before buying."
            pm = pinnacle_markets(pinnacle_event(g, pin.get(lg)))
            if g["fairAway"] is not None and "ml" in pm:
                sources["Pinnacle"] = pm["ml"]
            ma = sum(v[0] for v in sources.values()) / len(sources) if sources else None
            mh = sum(v[1] for v in sources.values()) / len(sources) if sources else None
            ka, kh, tk = kalshi_for(g, kal) if kal else (None, None, None)
            matched += tk is not None
            games[g["id"]] = rate(lg, g, ma, mh, ka, kh, cfg, sources, note)
            det = espn_details(summ, g)
            rows = lean_rows(lg, g, pm, dk_lines(e), kalshi_lines(g, ksp_ev), kalshi_lines(g, ktot_ev), cfg) if pm else []
            if rows:
                det["leans"] = rows
                leans += sum(r["rating"] == "Lean" for r in rows)
                games[g["id"]]["sideLeans"] = sum(r["rating"] == "Lean" for r in rows)
            if pm:
                det["pinnacle"] = {k: [round(x, 1) for x in v] for k, v in pm.items()}
            details[g["id"]] = det
        counts[lg] = n
        log(f"  {lg}: {n} upcoming games, {matched} matched to Kalshi, {len(kal)} Kalshi events open, "
            f"{len(ksp_ev)}/{len(ktot_ev)} spread/total events, {leans} spread/total leans")

    # manual overrides win (goalies, injuries, your own read)
    for gid, o in (ov.get("games") or {}).items():
        if gid in games:
            games[gid].update(o)
            games[gid]["auto"] = False

    plays = sorted((g for g in games.values() if g.get("rating") in ("Value", "Lean")), key=lambda g: -(g.get("netEdge") or 0))
    names = {"nfl": "NFL", "ncaaf": "CFB", "ncaab": "CBB", "nhl": "NHL"}
    summary = f"{day:%b} {day.day}: " + ", ".join(f"{counts[k]} {names[k]}" for k in LEAGUES if counts.get(k)) + f". {len(plays)} plays after Kalshi fees."
    if ov.get("notes") and ov.get("date") == day.isoformat():
        summary += " " + ov["notes"]
    out = {
        "generated": fetched, "slateDate": day.isoformat(), "games": games,
        "topPlays": [], "notes": summary, "config": cfg,
    }
    with open(os.path.join(DATA, "picks.json"), "w") as f:
        json.dump(out, f, indent=1)
    with open(os.path.join(DATA, "details.json"), "w") as f:
        json.dump({"generated": fetched, "games": details}, f)
    log(summary)


if __name__ == "__main__":
    main()
