"""Daily draw picker v1.1 for football-data.org (free plan) with a full "games checked" report.
Needs env vars FOOTBALL_DATA_TOKEN (and optionally TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID)."""
import os, json, time, math, datetime as dt, requests

BASE = "https://api.football-data.org/v4"
HEAD = {"X-Auth-Token": os.environ["FOOTBALL_DATA_TOKEN"]}
TOP_N = 10

def get(path, **params):
    time.sleep(7)  # free plan allows 10 requests per minute
    r = requests.get(BASE + path, headers=HEAD, params=params, timeout=30)
    r.raise_for_status()
    return r.json()

def load(name, default):
    try:
        return json.load(open(name))
    except Exception:
        return default

def pois(k, lam):
    return math.exp(-lam) * lam ** k / math.factorial(k)

today = dt.date.today()
history = load("history.json", [])

# 1) Settle old picks
pending = [h for h in history if h["result"] is None and h["date"] < today.isoformat()]
if pending:
    d0 = min(h["date"] for h in pending)
    res = {m["id"]: m for m in get("/matches", dateFrom=d0, dateTo=today.isoformat())["matches"]}
    for h in pending:
        m = res.get(h["id"])
        if m and m["status"] == "FINISHED":
            ft = m["score"]["fullTime"]
            h["score"] = f"{ft['home']}-{ft['away']}"
            h["result"] = "draw" if ft["home"] == ft["away"] else "no"

# 2) Today's matches in the free leagues
tomorrow = (today + dt.timedelta(days=1)).isoformat()
all_today = [m for m in get("/matches", dateFrom=today.isoformat(), dateTo=tomorrow)["matches"]
             if m["utcDate"].startswith(today.isoformat())]
matches = [m for m in all_today if m["status"] in ("TIMED", "SCHEDULED")]
print(f"Matches today in free leagues: {len(all_today)} (not started yet: {len(matches)})")

# 3) League tables -> team stats
stats, stats_err = {}, {}
for code in sorted({m["competition"]["code"] for m in matches}):
    try:
        tabs = get(f"/competitions/{code}/standings")["standings"]
    except Exception as e:
        stats_err[code] = str(e)[:120]
        print(f"STANDINGS FAILED for {code}: {stats_err[code]}")
        continue
    t = {"HOME": {}, "AWAY": {}, "TOTAL": {}}
    for s in tabs:
        for row in s["table"]:
            t.get(s["type"], {})[row["team"]["id"]] = row
    stats[code] = t

def avg(rows, key):
    n = sum(r["playedGames"] for r in rows)
    return sum(r[key] for r in rows) / n if n else 0

# 4) Draw probability per match, and a reason for every game
picks, checked = [], []
for m in all_today:
    name = f"{m['homeTeam']['name']} vs {m['awayTeam']['name']}"
    code = m["competition"]["code"]
    row = {"game": name, "league": m["competition"]["name"], "status": m["status"]}
    if m["status"] not in ("TIMED", "SCHEDULED"):
        row["why"] = f"skipped: already {m['status']}"
    elif code in stats_err:
        row["why"] = f"skipped: could not load table ({stats_err[code]})"
    else:
        t = stats.get(code)
        h, a = m["homeTeam"]["id"], m["awayTeam"]["id"]
        H, A, T = t["HOME"].get(h), t["AWAY"].get(a), t["TOTAL"]
        if not H or not A or h not in T or a not in T:
            row["why"] = "skipped: team not found in league table"
        elif H["playedGames"] < 4 or A["playedGames"] < 4:
            row["why"] = "skipped: fewer than 4 home/away games played"
        else:
            lg_home = avg(t["HOME"].values(), "goalsFor") or 1.4
            lg_away = avg(t["AWAY"].values(), "goalsFor") or 1.1
            lam_h = (H["goalsFor"] / H["playedGames"]) * (A["goalsAgainst"] / A["playedGames"]) / lg_home
            lam_a = (A["goalsFor"] / A["playedGames"]) * (H["goalsAgainst"] / H["playedGames"]) / lg_away
            grid = [[pois(i, lam_h) * pois(j, lam_a) for j in range(11)] for i in range(11)]
            pd_ = sum(grid[i][i] for i in range(11))
            ph = sum(grid[i][j] for i in range(11) for j in range(11) if i > j)
            pa = sum(grid[i][j] for i in range(11) for j in range(11) if i < j)
            tot = pd_ + ph + pa
            pd_, ph, pa = pd_ / tot, ph / tot, pa / tot
            lg_draw = sum(r["draws"] for r in T.values()) / max(1, sum(r["playedGames"] for r in T.values()))
            team_draw = (T[h]["draws"] / T[h]["playedGames"] + T[a]["draws"] / T[a]["playedGames"]) / 2
            if lg_draw:
                pd_ *= 1 + 0.5 * (team_draw - lg_draw) / lg_draw
            row["draw_pct"] = round(pd_ * 100, 1)
            row["why"] = "analysed"
            picks.append({
                "id": m["id"], "date": today.isoformat(), "kickoff": m["utcDate"],
                "league": m["competition"]["name"], "country": m["area"]["name"],
                "home": m["homeTeam"]["name"], "away": m["awayTeam"]["name"],
                "draw_pct": round(pd_ * 100, 1), "home_pct": round(ph * 100, 1),
                "away_pct": round(pa * 100, 1), "draw_odds": round(1 / pd_, 2),
            })
    checked.append(row)
    print(f"  {row['league']}: {name} -> {row['why']}" + (f" | draw {row['draw_pct']}%" if "draw_pct" in row else ""))

picks.sort(key=lambda x: x["draw_pct"], reverse=True)
top = picks[:TOP_N]
json.dump({"date": today.isoformat(), "scanned": len(picks), "picks": top, "checked": checked},
          open("picks.json", "w"), indent=1)

history = [h for h in history if h["date"] != today.isoformat()]
for p in top:
    history.append({k: p[k] for k in ("id", "date", "league", "home", "away", "draw_pct")} | {"result": None, "score": None})
json.dump(history, open("history.json", "w"), indent=1)
print(f"Analysed {len(picks)} games, saved {len(top)} picks.")

# 5) Telegram: picks, or a no-picks note that says why
tg_token = os.environ.get("TELEGRAM_BOT_TOKEN")
tg_chat = os.environ.get("TELEGRAM_CHAT_ID")
if tg_token and tg_chat:
    if top:
        lines = [f"Draw picks {today.isoformat()} (checked {len(checked)} games)"]
        for p in top:
            ko = dt.datetime.fromisoformat(p["kickoff"].replace("Z", "+00:00")) + dt.timedelta(hours=1)
            lines.append(f"{p['draw_pct']}%  {p['home']} vs {p['away']} ({p['league']}, {ko:%H:%M} WAT)")
        text = "\n".join(lines)
    else:
        reasons = {}
        for c in checked:
            reasons[c["why"]] = reasons.get(c["why"], 0) + 1
        text = f"No picks today ({today.isoformat()}). Games found: {len(all_today)}."
        if reasons:
            text += "\n" + "\n".join(f"- {n}x {w}" for w, n in reasons.items())
        else:
            text += "\nThe free plan returned no games for today."
    requests.post(f"https://api.telegram.org/bot{tg_token}/sendMessage",
                  json={"chat_id": tg_chat, "text": text[:3900]}, timeout=30)
