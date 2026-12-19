"""Draw picker v1.2 (football-data.org free plan).
python picks.py          -> morning picks + reasons
python picks.py results  -> end-of-day results report
Env: FOOTBALL_DATA_TOKEN, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID"""
import os, sys, json, time, math, datetime as dt, requests

MODE = sys.argv[1] if len(sys.argv) > 1 else "picks"
BASE = "https://api.football-data.org/v4"
HEAD = {"X-Auth-Token": os.environ["FOOTBALL_DATA_TOKEN"]}
TOP_N = 10
today = dt.date.today()
tomorrow = (today + dt.timedelta(days=1)).isoformat()

def get(path, **params):
    time.sleep(7)  # free plan: 10 requests per minute
    r = requests.get(BASE + path, headers=HEAD, params=params, timeout=30)
    r.raise_for_status()
    return r.json()

def load(name, default):
    try:
        return json.load(open(name))
    except Exception:
        return default

def send(text):
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if tok and chat:
        requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                      json={"chat_id": chat, "text": text[:3900]}, timeout=30)

def pois(k, lam):
    return math.exp(-lam) * lam ** k / math.factorial(k)

def wat(iso):
    return (dt.datetime.fromisoformat(iso.replace("Z", "+00:00")) + dt.timedelta(hours=1)).strftime("%H:%M")

history = load("history.json", [])

# ---------- settle finished picks ----------
status_of = {}
def settle(include_today):
    lim = today.isoformat()
    pend = [h for h in history if h["result"] is None and (h["date"] <= lim if include_today else h["date"] < lim)]
    if not pend:
        return
    d0 = min(h["date"] for h in pend)
    res = {m["id"]: m for m in get("/matches", dateFrom=d0, dateTo=tomorrow)["matches"]}
    for h in pend:
        m = res.get(h["id"])
        if not m:
            continue
        status_of[h["id"]] = m["status"]
        if m["status"] == "FINISHED":
            ft = m["score"]["fullTime"]
            h["score"] = f"{ft['home']}-{ft['away']}"
            h["result"] = "draw" if ft["home"] == ft["away"] else "no"

# ---------- RESULTS MODE ----------
if MODE == "results":
    settle(True)
    json.dump(history, open("history.json", "w"), indent=1)
    mine = [h for h in history if h["date"] == today.isoformat()]
    if not mine:
        send(f"Results {today.isoformat()}: no picks were made today, nothing to settle.")
        sys.exit(0)
    lines, won = [f"Results {today.isoformat()}"], 0
    for h in mine:
        if h["result"] is None:
            lines.append(f"? {h['home']} vs {h['away']}: not finished ({status_of.get(h['id'], 'unknown')})")
            continue
        gh, ga = map(int, h["score"].split("-"))
        goals, xg = gh + ga, h.get("xg")
        if h["result"] == "draw":
            won += 1
            note = "draw landed" + (f", {goals} goals vs {xg} expected" if xg else "")
        else:
            winner = h["home"] if gh > ga else h["away"]
            note = f"{winner} won by {abs(gh - ga)}"
            if xg:
                note += (", more goals than expected (open game)" if goals > xg + 0.8
                         else ", fewer goals than expected, one goal decided it" if goals < xg - 0.8
                         else ", goals as expected but one side took it")
        lines.append(f"{'WON' if h['result'] == 'draw' else 'LOST'} {h['home']} {h['score']} {h['away']} (model {h['draw_pct']}%): {note}")
    done = [h for h in history if h["result"]]
    if done:
        hit = sum(h["result"] == "draw" for h in done)
        lines.append(f"\nToday: {won}/{len([h for h in mine if h['result']])} draws")
        lines.append(f"All time: {hit}/{len(done)} = {hit / len(done) * 100:.1f}% (model average {sum(h['draw_pct'] for h in done) / len(done):.1f}%)")
    lines.append("Notes are rule-based from score and expected goals, not match reports.")
    send("\n".join(lines))
    sys.exit(0)

# ---------- PICKS MODE ----------
settle(False)

all_today = [m for m in get("/matches", dateFrom=today.isoformat(), dateTo=tomorrow)["matches"]
             if m["utcDate"].startswith(today.isoformat())]
codes = sorted({m["competition"]["code"] for m in all_today if m["status"] in ("TIMED", "SCHEDULED")})
print(f"Matches today in free leagues: {len(all_today)}")

stats, stats_err = {}, {}
for code in codes:
    try:
        tabs = get(f"/competitions/{code}/standings")["standings"]
    except Exception as e:
        stats_err[code] = str(e)[:100]
        print(f"STANDINGS FAILED {code}: {stats_err[code]}")
        continue
    t = {}
    for s in tabs:
        typ = str(s.get("type", "")).upper()
        for row in s["table"]:
            row["draws"] = row.get("draw", row.get("draws", 0))
            t.setdefault(typ, {})[row["team"]["id"]] = row
    # fallbacks: build TOTAL from HOME+AWAY if missing
    if "TOTAL" not in t and "HOME" in t and "AWAY" in t:
        t["TOTAL"] = {}
        for i, hr in t["HOME"].items():
            ar = t["AWAY"].get(i)
            if ar:
                t["TOTAL"][i] = {k: hr[k] + ar[k] for k in ("playedGames", "draws", "goalsFor", "goalsAgainst")}
    stats[code] = t
    print(f"{code}: tables found {({k: len(v) for k, v in t.items()})}")

def avg(rows, key):
    rows = list(rows)
    n = sum(r["playedGames"] for r in rows)
    return sum(r[key] for r in rows) / n if n else 0

picks, checked = [], []
for m in all_today:
    name = f"{m['homeTeam']['name']} vs {m['awayTeam']['name']}"
    code = m["competition"]["code"]
    row = {"game": name, "league": m["competition"]["name"]}
    if m["status"] not in ("TIMED", "SCHEDULED"):
        row["why"] = f"already {m['status']} when the script ran"
    elif code in stats_err:
        row["why"] = f"league table failed to load ({stats_err[code]})"
    else:
        t = stats[code]
        T = t.get("TOTAL", {})
        h, a = m["homeTeam"]["id"], m["awayTeam"]["id"]
        H = t.get("HOME", {}).get(h) or T.get(h)
        A = t.get("AWAY", {}).get(a) or T.get(a)
        if not H or not A or h not in T or a not in T:
            row["why"] = f"team not in table (tables: {({k: len(v) for k, v in t.items()})})"
        elif H["playedGames"] < 4 or A["playedGames"] < 4:
            row["why"] = "fewer than 4 games played"
        else:
            lg_h = avg((t.get("HOME") or T).values(), "goalsFor") or 1.4
            lg_a = avg((t.get("AWAY") or T).values(), "goalsFor") or 1.1
            lam_h = (H["goalsFor"] / H["playedGames"]) * (A["goalsAgainst"] / A["playedGames"]) / lg_h
            lam_a = (A["goalsFor"] / A["playedGames"]) * (H["goalsAgainst"] / H["playedGames"]) / lg_a
            if not t.get("HOME"):  # free plan gives only the TOTAL table: add a small home advantage
                lam_h, lam_a = lam_h * 1.15, lam_a * 0.87
            grid = [[pois(i, lam_h) * pois(j, lam_a) for j in range(11)] for i in range(11)]
            pd_ = sum(grid[i][i] for i in range(11))
            ph = sum(grid[i][j] for i in range(11) for j in range(11) if i > j)
            pa = sum(grid[i][j] for i in range(11) for j in range(11) if i < j)
            tot = pd_ + ph + pa
            pd_, ph, pa = pd_ / tot, ph / tot, pa / tot
            lg_draw = sum(r["draws"] for r in T.values()) / max(1, sum(r["playedGames"] for r in T.values()))
            dh, da = T[h]["draws"] / T[h]["playedGames"], T[a]["draws"] / T[a]["playedGames"]
            if lg_draw:
                pd_ *= 1 + 0.5 * ((dh + da) / 2 - lg_draw) / lg_draw
            why = f"expected goals {lam_h:.1f}-{lam_a:.1f}; teams draw {dh:.0%}/{da:.0%} of games (league {lg_draw:.0%})"
            row["why"] = "analysed"
            row["draw_pct"] = round(pd_ * 100, 1)
            picks.append({
                "id": m["id"], "date": today.isoformat(), "kickoff": m["utcDate"],
                "league": m["competition"]["name"], "country": m["area"]["name"],
                "home": m["homeTeam"]["name"], "away": m["awayTeam"]["name"],
                "draw_pct": round(pd_ * 100, 1), "home_pct": round(ph * 100, 1),
                "away_pct": round(pa * 100, 1), "draw_odds": round(1 / pd_, 2),
                "xg": round(lam_h + lam_a, 1), "why": why,
            })
    checked.append(row)
    print(f"  {row['league']}: {name} -> {row['why']}" + (f" | draw {row['draw_pct']}%" if "draw_pct" in row else ""))

picks.sort(key=lambda x: x["draw_pct"], reverse=True)
top = picks[:TOP_N]
json.dump({"date": today.isoformat(), "scanned": len(picks), "picks": top, "checked": checked},
          open("picks.json", "w"), indent=1)
history = [h for h in history if h["date"] != today.isoformat()]
for p in top:
    history.append({k: p[k] for k in ("id", "date", "league", "home", "away", "draw_pct", "xg")} | {"result": None, "score": None})
json.dump(history, open("history.json", "w"), indent=1)
print(f"Analysed {len(picks)} games, saved {len(top)} picks.")

if top:
    lines = [f"Draw picks {today.isoformat()} ({len(checked)} games found, {len(picks)} analysed)"]
    for i, p in enumerate(top, 1):
        lines.append(f"{i}) {p['draw_pct']}%  {p['home']} vs {p['away']} ({p['league']}, {wat(p['kickoff'])} WAT)\n    Why: {p['why']}")
else:
    reasons = {}
    for c in checked:
        reasons[c["why"]] = reasons.get(c["why"], 0) + 1
    lines = [f"No picks today ({today.isoformat()}). Games found: {len(all_today)}."]
    lines += [f"- {n}x {w}" for w, n in reasons.items()] or ["The free plan returned no games for today."]
send("\n".join(lines))
