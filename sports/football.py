"""Football picks for the Bets page, read from the top-5 football site (czakopeti/soccer_stats), which is not changed.

The site's Value picks page publishes data/value.json: the next matches with the rules' marks
(upcoming[].marks), the rules themselves, each rule's tracking start, and every match of the season
with its score (season_rows). It updates on Tuesday, Wednesday and Friday. Like the other leagues,
a pick goes into the bet log when it is first shown before kickoff, at that price (the bookmakers'
average), and stays even if the signal goes away.
"""
from __future__ import annotations

import json
from datetime import datetime

from sports.data import _get

RAW = "https://raw.githubusercontent.com/czakopeti/soccer_stats/main/data/value.json"


def _when(t: str) -> datetime:
    return datetime.fromisoformat(t.replace("Z", "+00:00"))


def build(fc: dict, ua: str, log: dict, now: datetime) -> dict:
    v = json.loads(_get(RAW, ua))
    rules = v.get("rules") or {}
    tracking = v.get("tracking") or {}
    fl = log.setdefault("football", {})
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    picks, seen = [], set()
    for m in v.get("upcoming", []):
        if not m.get("avg") or _when(m["t"]) <= now:
            continue
        for k in m.get("marks") or []:
            idx = 0 if k["side"] == "1" else 2
            kind = rules.get(k["rule"], {}).get("kind")
            # Our chance for the pick where the rule has one; rule P (table_fav) works from the table, not a model.
            chances = m.get("nh") if kind == "away_dog" else m.get("ha") if kind == "reverse" else None if kind == "table_fav" else m.get("p")
            prob = chances[idx] if chances else None
            p = {"t": m["t"], "lg": m["lg"], "h": m["h"], "a": m["a"], "rule": k["rule"], "side": k["side"],
                 "price": m["avg"][idx], "prob": prob, "fair": round(1 / prob, 2) if prob else None}
            picks.append(p)
            key = f"{m['t'][:10]}|{m['h']}|{m['a']}|{k['rule']}"
            seen.add(key)
            e = fl.get(key)
            if e is None or e["side"] != k["side"]:
                fl[key] = {x: p[x] for x in ("t", "lg", "h", "a", "rule", "side")} | {
                    "first_at": stamp, "price": p["price"], "last_at": stamp, "last_price": p["price"], "on": True}
            else:
                e.update(last_at=stamp, last_price=p["price"], on=True)
                e.pop("off_at", None)
    # A logged pick for a match still to come that the latest marks no longer carry: the signal went away.
    for key, e in fl.items():
        if key not in seen and e.get("on") and "won" not in e and _when(e["t"]) > now:
            e.update(on=False, off_at=stamp)
    # Settle from the season's scores.
    cols = v.get("season_cols") or []
    if cols:
        ix = {c: i for i, c in enumerate(cols)}
        scores = {(r[ix["lg"]], r[ix["h"]], r[ix["a"]]): (r[ix["hs"]], r[ix["as"]]) for r in v.get("season_rows", [])
                  if r[ix["hs"]] is not None}
        for e in fl.values():
            sc = scores.get((e["lg"], e["h"], e["a"]))
            if "won" not in e and sc and _when(e["t"]) < now:
                res = "1" if sc[0] > sc[1] else "X" if sc[0] == sc[1] else "2"
                won = res == e["side"]
                e.update(won=won, hs=sc[0], as_=sc[1], profit=round(e["price"] - 1 if won else -1, 3))
    out_rules = []
    for name, r in rules.items():
        since = tracking.get(name) or v.get("tracking_from") or "9999"
        live = sorted((e for e in fl.values() if e["rule"] == name and e["t"][:10] >= since), key=lambda e: e["t"])
        s = (v.get("summary") or {}).get(name, {}).get("season") or {}
        back = (f"This season, average prices: {s['n']} bets, {s['won']} won, {s['profit']:+.1f} units ({s['roi'] * 100:+.1f}%)"
                if s.get("n") else "")
        out_rules.append({"name": name, "text": r.get("what") or "", "found": r.get("found_text") or "", "since": since,
                          "backtest": back, "live": live,
                          "live_all": {"n": sum(1 for e in live if "won" in e), "won": sum(1 for e in live if e.get("won")),
                                       "profit": round(sum(e.get("profit", 0) for e in live if "won" in e), 2)}})
    return {"key": "football", "label": fc.get("label", "Football"), "picks": sorted(picks, key=lambda p: p["t"]), "rules": out_rules}
