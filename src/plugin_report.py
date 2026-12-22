"""Read-only historical review: SoccerData -> Shin -> Sports Betting."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from importlib.metadata import version
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

from .storage import write_json

PACKAGES = ("penaltyblog", "soccerdata", "sports-betting", "shin")
LEAGUES = {
    "epl": ("ENG-Premier League", "E0", "英超"),
    "laliga": ("ESP-La Liga", "SP1", "西甲"),
    "seriea": ("ITA-Serie A", "I1", "意甲"),
    "bundesliga": ("GER-Bundesliga", "D1", "德甲"),
    "ligue1": ("FRA-Ligue 1", "F1", "法甲"),
    "primeira": ("POR-Primeira Liga", "P1", "葡超"),
}
COLUMNS = ("B365H", "B365D", "B365A")
OUTCOMES = ("H", "D", "A")


def fetch_csv(url, expected):
    """Use standard HTTPS against the single public CSV origin, with bounded size and timeouts."""
    import requests

    parsed = urlsplit(url)
    if (parsed.scheme, parsed.netloc, parsed.path, parsed.query, parsed.fragment) != (
            "https", "football-data.co.uk", expected, "", ""):
        raise ValueError("Unexpected football data source")
    with requests.get(url, timeout=(4, 8), stream=True, allow_redirects=False) as response:
        if response.status_code != 200:
            raise ValueError(f"HTTP {response.status_code}")
        content = bytearray()
        for chunk in response.iter_content(65536):
            content.extend(chunk)
            if len(content) > 2_000_000:
                raise ValueError("CSV too large")
    if not content or b"HomeTeam" not in bytes(content).split(b"\n", 1)[0]:
        raise ValueError("Unexpected CSV header")
    return bytes(content)


def parse_games(payload, league, code, season):
    from soccerdata import MatchHistory
    from soccerdata._config import LEAGUE_DICT

    # Register Football-Data's documented Portuguese CSV alongside upstream's built-in leagues.
    # This module runs in an isolated process; SoccerData's config isn't shared with the main job.
    LEAGUE_DICT.setdefault("POR-Primeira Liga", {
        "MatchHistory": "P1", "season_start": "Aug", "season_end": "May",
    })

    class CsvReader(MatchHistory):
        @classmethod
        def _all_leagues(cls):
            return {league: code}

        def _init_session(self, headers=None):
            return None  # fetch_csv supplies the bytes; do not initialize a second HTTP stack

        def get(self, url, filepath=None, **kwargs):
            if url != f"https://www.football-data.co.uk/mmz4281/{season}/{code}.csv":
                raise ValueError("Unexpected SoccerData request")
            return BytesIO(payload)

    return CsvReader(leagues=league, seasons=season, no_store=True).read_games()


def evaluate(games, now):
    import numpy as np
    import pandas as pd
    import shin
    from sklearn.linear_model import LogisticRegression
    from sklearn.multioutput import MultiOutputClassifier
    from sportsbet.evaluation import ClassifierBettor

    frame = games.reset_index().drop_duplicates(subset=["game"]).sort_values("date")
    # Football-Data dates are local and may lack precise time. Exclude every current-day row.
    frame = frame[(frame["date"].dt.date < now.date()) & frame["FTR"].isin(OUTCOMES)]
    rows, labels, dates, ids = [], [], [], []
    for values in frame[["date", "game", "FTR", *COLUMNS]].itertuples(index=False, name=None):
        stamp, game, label, *odds = values
        try:
            if not all(np.isfinite(x) and 1 < x <= 1000 for x in odds):
                continue
            probs = shin.calculate_implied_probabilities(odds)
            if not all(np.isfinite(x) and 0 <= x <= 1 for x in probs) or abs(sum(probs)-1) > 1e-6:
                continue
        except (ValueError, TypeError, ZeroDivisionError, RuntimeError):
            continue
        rows.append(probs)
        labels.append(label)
        dates.append(stamp)
        ids.append(str(game))
    result = {"finished_matches": len(frame), "valid_1x2": len(rows), "model": "insufficient"}
    if not rows:
        return result
    result["latest"] = {
        "date": dates[-1].date().isoformat(),
        "game": ids[-1],
        "shin": [round(p, 5) for p in rows[-1]],
    }
    # Whole match days stay on one side of the train/test split.
    days = [t.date() for t in dates]
    split_day = days[int(len(days)*0.75)]
    n = next(i for i, day in enumerate(days) if day >= split_day)
    if n < 60 or len(rows)-n < 20 or set(labels[:n]) != set(OUTCOMES):
        return result
    X = pd.DataFrame(rows, index=pd.DatetimeIndex(dates), columns=["home", "draw", "away"])
    Y = pd.DataFrame({f"{name}__post__full": [int(x == value) for x in labels]
                      for name, value in zip(("home_win", "draw", "away_win"), OUTCOMES)}, index=X.index)
    model = ClassifierBettor(MultiOutputClassifier(LogisticRegression(max_iter=300)))
    model.fit(X.iloc[:n], Y.iloc[:n])
    forecast = model.predict_proba(X.iloc[n:])
    actual = Y.iloc[n:].to_numpy()
    if forecast.shape != actual.shape or not np.isfinite(forecast).all():
        raise ValueError("Invalid forecast")
    baseline = float(np.mean((X.iloc[n:].to_numpy()-actual)**2))
    brier = float(np.mean((forecast-actual)**2))
    result.update(model="evaluated", train=n, test=len(rows)-n, split=split_day.isoformat(),
                  shin_brier=round(baseline, 5), calibration_brier=round(brier, 5), beats_baseline=brier<baseline)
    return result


def build(now=None, fetch=fetch_csv):
    now = now or datetime.now(timezone.utc)
    start = now.year if now.month >= 8 else now.year-1
    season = f"{start%100:02d}{(start+1)%100:02d}"

    def download(code):
        location = f"/mmz4281/{season}/{code}.csv"
        try:
            return fetch("https://football-data.co.uk"+location, location)
        except (ValueError, OSError) as exc:
            return exc

    with ThreadPoolExecutor(max_workers=4) as pool:
        payloads = list(pool.map(download, (row[1] for row in LEAGUES.values())))
    leagues = []
    for (key, (league, code, label)), payload in zip(LEAGUES.items(), payloads):
        row = {"key": key, "label": label}
        try:
            if isinstance(payload, Exception):
                raise payload
            row.update(evaluate(parse_games(payload, league, code, season), now))
            row["status"] = "ok"
        except Exception as exc:
            row.update(status="unavailable", error=type(exc).__name__)
        leagues.append(row)
    return {"generated_at": now.isoformat(), "season": season, "source": "Football-Data.co.uk",
            "plugins": {name: version(name) for name in PACKAGES}, "leagues": leagues}


if __name__ == "__main__":
    import sys

    if len(sys.argv) != 2:
        raise SystemExit("Usage: python -m src.plugin_report REPORT_PATH")
    report = build()
    if not any(row["status"] == "ok" for row in report["leagues"]):
        raise SystemExit("No historical feeds could be refreshed: " + ", ".join(
            f"{row['key']}={row.get('error', 'unknown')}" for row in report["leagues"]))
    write_json(Path(sys.argv[1]), report)
    print("[plugins]", report["plugins"], sum(x["status"] == "ok" for x in report["leagues"]), "leagues")
