"""One-off: last season's NHL and NBA games with ESPN closing moneylines (probe branch only)."""
import json, sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
sys.path.insert(0, ".")
from sports.data import _get
from sports.market import SCOREBOARD, CORE_ODDS, closing_price

UA = json.load(open("config.json"))["user_agent"]

def day_games(path, d):
    j = json.loads(_get(SCOREBOARD.format(path=path, day=d.strftime("%Y%m%d")), UA))
    out = []
    for e in j.get("events", []):
        c = (e.get("competitions") or [{}])[0]
        st = (c.get("status") or e.get("status") or {})
        if not st.get("type", {}).get("completed") or (e.get("season") or {}).get("type") != 2:
            continue
        side = {t.get("homeAway"): t for t in c.get("competitors", [])}
        try:
            out.append({"id": e["id"], "t": e["date"], "h": side["home"]["team"]["abbreviation"], "a": side["away"]["team"]["abbreviation"],
                        "hs": int(side["home"]["score"]), "as_": int(side["away"]["score"]), "period": st.get("period")})
        except (KeyError, ValueError):
            pass
    return out

def odds(path, g):
    sport, league = path.split("/")
    try:
        c = closing_price(json.loads(_get(CORE_ODDS.format(sport=sport, league=league, id=g["id"]), UA)))
    except Exception:
        c = None
    if c:
        g.update(bh=c["bh"], ba=c["ba"], book=c["book"])
    return g

for name, path, start, end in (("nhl", "hockey/nhl", date(2025, 10, 5), date(2026, 4, 20)),
                               ("nba", "basketball/nba", date(2025, 10, 19), date(2026, 4, 15))):
    days = [start + timedelta(days=k) for k in range((end - start).days + 1)]
    with ThreadPoolExecutor(8) as ex:
        games = [g for L in ex.map(lambda d: day_games(path, d), days) for g in L]
    with ThreadPoolExecutor(8) as ex:
        games = list(ex.map(lambda g: odds(path, g), games))
    json.dump(sorted(games, key=lambda g: g["t"]), open(f"probe/{name}_2025_26.json", "w"))
    print(name, len(games), "games,", sum(1 for g in games if g.get("bh")), "with closing prices")
