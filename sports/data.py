"""Download and normalise schedules and scores. One row per game:
season, group (NFL week or US Eastern date), kickoff (UTC ISO), away, home, as_, hs, done,
plus market lines for the NFL (closing spread, total and moneylines from nflverse)."""
from __future__ import annotations

import io
import json
import urllib.request
from datetime import date

import pandas as pd


def _get(url: str, ua: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": ua})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def _season_end_year(today: date) -> int:
    return today.year + 1 if today.month >= 8 else today.year


def nfl(cfg: dict, ua: str, today: date) -> tuple[pd.DataFrame, pd.DataFrame]:
    g = pd.read_csv(io.BytesIO(_get(cfg["games_url"], ua)), low_memory=False)
    g = g[g.game_type == "REG"].copy()
    started = g[pd.to_datetime(g.gameday) <= pd.Timestamp(today)]
    season = int(started.season.max())

    def norm(s: pd.DataFrame) -> pd.DataFrame:
        et = pd.to_datetime(s.gameday + " " + s.gametime.fillna("13:00")).dt.tz_localize("America/New_York", ambiguous="NaT", nonexistent="shift_forward")
        return pd.DataFrame({
            "season": s.season.values, "group": s.week.astype(int).values,
            "kickoff": et.dt.tz_convert("UTC").dt.strftime("%Y-%m-%dT%H:%M:%SZ").values,
            "away": s.away_team.values, "home": s.home_team.values,
            "as_": s.away_score.values, "hs": s.home_score.values, "done": s.result.notna().values,
            "spread": s.spread_line.values, "total": s.total_line.values,
            "ml_away": s.away_moneyline.values, "ml_home": s.home_moneyline.values,
        })
    return norm(g[g.season == season]), norm(g[g.season == season - 1])


def _espn_like(cfg: dict, ua: str, year: int, kind: str) -> pd.DataFrame:
    d = pd.read_parquet(io.BytesIO(_get(cfg["schedule_url"].format(year=year), ua)))
    if kind == "nba":
        d = d[d.season_type == 2]
        out = pd.DataFrame({"away": d.away_abbreviation, "home": d.home_abbreviation,
                            "as_": pd.to_numeric(d.away_score, errors="coerce"), "hs": pd.to_numeric(d.home_score, errors="coerce"),
                            "done": d.status_type_completed == True, "t": pd.to_datetime(d.game_date_time, utc=True)})  # noqa: E712
    else:
        d = d[d.game_type == "R"]
        out = pd.DataFrame({"away": d.away_team_abbr, "home": d.home_team_abbr, "as_": d.away_score, "hs": d.home_score,
                            "done": d.home_score.notna(), "t": pd.to_datetime(d.game_time, utc=True), "gid": d.game_id.astype("int64")})
    out = out[out.t.notna()].copy()
    out["season"] = year
    out["group"] = out.t.dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d")
    out["kickoff"] = out.t.dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return out.drop(columns="t").sort_values("kickoff").reset_index(drop=True)


ESPN_SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates={day}"


def espn_finals(j: dict) -> dict:
    """(home, away) ESPN codes -> (home score, away score) for the games ESPN marks as completed."""
    out = {}
    for e in j.get("events", []):
        c = (e.get("competitions") or [{}])[0]
        if not (c.get("status") or e.get("status") or {}).get("type", {}).get("completed"):
            continue
        side = {t.get("homeAway"): t for t in c.get("competitors", [])}
        try:
            h, a = side["home"], side["away"]
            out[(h["team"]["abbreviation"], a["team"]["abbreviation"])] = (int(h["score"]), int(a["score"]))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def fill_nba_from_espn(cur: pd.DataFrame, ua: str, now: pd.Timestamp, days: int = 4) -> int:
    """The NBA schedule file is rebuilt once or twice a day and sometimes leaves last night's games
    unfinished. For games that should be over (started 3+ hours ago, last few days), take the final
    score from ESPN's scoreboard, the same feed the schedule file is built from (same team codes)."""
    t = pd.to_datetime(cur.kickoff, utc=True)
    todo = cur[(~cur.done.astype(bool)) & (t < now - pd.Timedelta(hours=3)) & (t > now - pd.Timedelta(days=days))]
    filled = 0
    for day in sorted(set(todo.group)):
        try:
            fin = espn_finals(json.loads(_get(ESPN_SCOREBOARD.format(day=day.replace("-", "")), ua)))
        except Exception:  # noqa: BLE001 - keep the schedule file's state
            continue
        for i in todo.index[todo.group == day]:
            sc = fin.get((cur.at[i, "home"], cur.at[i, "away"]))
            if sc:
                cur.at[i, "hs"], cur.at[i, "as_"], cur.at[i, "done"] = sc[0], sc[1], True
                filled += 1
    return filled


def daily(kind: str, cfg: dict, ua: str, today: date, min_home: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    end = _season_end_year(today)
    cur = _espn_like(cfg, ua, end, kind)
    if not len(cur) or not cur.done.any():
        end -= 1
        cur = _espn_like(cfg, ua, end, kind)
    prev = _espn_like(cfg, ua, end - 1, kind)
    # Exhibition sides (All-Star teams and the like) play only a handful of games.
    teams = cur.home.value_counts()
    keep = set(teams[teams >= min(min_home, int(teams.max()))].index) if len(teams) else set()
    if not cur.done.any() or cur.home.value_counts().max() < min_home:
        keep = set(cur.home) | set(cur.away)
    cur = cur[cur.home.isin(keep) & cur.away.isin(keep)]
    if kind == "nba":
        cur = cur.copy()
        cur["hs"], cur["as_"] = cur.hs.astype("float"), cur.as_.astype("float")
        fill_nba_from_espn(cur, ua, pd.Timestamp.now(tz="UTC"))
    pt = prev.home.value_counts(); pkeep = set(pt[pt >= min_home].index)
    prev = prev[prev.home.isin(pkeep) & prev.away.isin(pkeep)]
    return cur.reset_index(drop=True), prev.reset_index(drop=True)


def nhl_period_types(cfg: dict, ua: str, cur: pd.DataFrame, today: date) -> dict:
    """Last period of each finished game (REG, OT or SO) from the NHL's own schedule feed.

    Returns {} if the feed cannot be reached; the page then shows final scores only.
    """
    out: dict[int, str] = {}
    if not len(cur):
        return out
    day = pd.Timestamp(cur.group.min())
    end = pd.Timestamp(today) + pd.Timedelta(days=1)
    for _ in range(60):
        if day > end:
            break
        try:
            j = json.loads(_get(cfg["period_feed"].format(date=day.strftime("%Y-%m-%d")), ua))
        except Exception:  # noqa: BLE001 - optional detail
            return out
        for w in j.get("gameWeek", []):
            for g in w.get("games", []):
                t = (g.get("gameOutcome") or {}).get("lastPeriodType")
                if t:
                    out[int(g["id"])] = t
        nxt = j.get("nextStartDate")
        day = pd.Timestamp(nxt) if nxt else day + pd.Timedelta(days=7)
    return out
