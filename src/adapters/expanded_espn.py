"""ESPN fixtures and published two-sided prices for the additional leagues."""
from datetime import datetime, timedelta, timezone
from math import isfinite
import re

import requests
from .base import FixturesClient, OddsClient
from ..models import Fixture, Result, OddsSnapshot, fixture_key

SLUGS = {"championship": "eng.2", "eredivisie": "ned.1", "belgium": "bel.1",
         "scotland": "sco.1", "bundesliga2": "ger.2", "ligue2": "fra.2", "laliga2": "esp.2"}
URL = "https://site.web.api.espn.com/apis/v2/scoreboard/header"


def _utc(value):
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo else None
    except (ValueError, AttributeError):
        return None


def _line(value, prefix=""):
    text = str(value).strip()
    if prefix and text[:1].lower() == prefix:
        text = text[1:]
    if text.lower() in ("even", "pk", "pick") and not prefix:
        return 0.0
    try:
        n = float(text)
    except ValueError:
        return None
    return n if isfinite(n) and abs(n) <= 15 and n*4 == round(n*4) else None


def _water(value):
    text = str(value).strip()
    if text.upper() in ("EVEN", "EVS"):
        return 1.0
    if not re.fullmatch(r"[+-]?\d+", text):
        return None
    n = int(text)
    if not 100 <= abs(n) <= 10000:
        return None
    return round(n/100 if n > 0 else 100/-n, 6)


def _teams(event):
    teams = {t.get("homeAway"): t for t in event.get("competitors", [])}
    return tuple((teams.get(s, {}).get("displayName"), teams.get(s, {}).get("score")) for s in ("home", "away"))


def _pair(odds, market, sides, prefixes=("", "")):
    a, b = (odds.get(market, {}).get(s, {}).get("close", {}) for s in sides)
    lines = [_line(v.get("line"), p) for v,p in zip((a,b),prefixes)]
    prices = [_water(v.get("odds")) for v in (a,b)]
    if None in (*lines,*prices) or lines[0] != (lines[1] if market == "total" else -lines[1]):
        return None, None, None
    if market == "total" and lines[0] <= 0:
        return None, None, None
    return lines[0], *prices


class ExpandedESPN(FixturesClient, OddsClient):
    name = "espn-header"

    def __init__(self, now=None):
        self.now = now or datetime.now(timezone.utc)
        self.future = {}
        self.days = 7

    def _events(self, comp, start, end):
        slug = SLUGS[comp.key]
        response = requests.get(URL, params={"sport":"soccer", "league":slug,
            "dates":f"{start:%Y%m%d}-{end:%Y%m%d}", "limit":400}, timeout=(5,15))
        response.raise_for_status()
        for sport in response.json().get("sports", []):
            for league in sport.get("leagues", []):
                if league.get("slug") == slug:
                    return league.get("events", [])
        raise ValueError("Missing requested ESPN league in response")

    def _upcoming(self, comp, days):
        if comp.key not in self.future:
            self.future[comp.key] = self._events(comp, self.now, self.now+timedelta(days=max(days, self.days)+1))
        for e in self.future[comp.key]:
            when = _utc(e.get("date"))
            (home,_),(away,_) = _teams(e)
            state = (e.get("fullStatus") or {}).get("type", {})
            if (e.get("status") != "pre" or state.get("name") != "STATUS_SCHEDULED"
                    or not when or not self.now < when <= self.now+timedelta(days=days) or not home or not away):
                continue
            ko = when.replace(tzinfo=None).isoformat(timespec="seconds")
            yield Fixture(fixture_key(comp.key,home,away,ko),comp.key,home,away,ko), e.get("odds") or {}

    def fetch_upcoming(self, comp, days):
        return [f for f,_ in self._upcoming(comp,days)]

    def fetch_odds(self, comp):
        rows = []
        for f, odds in self._upcoming(comp,self.days):
            provider = str((odds.get("provider") or {}).get("id", ""))
            if not provider.isdecimal():
                continue
            handicap, h, a = _pair(odds,"pointSpread",("home", "away"))
            total, over, under = _pair(odds,"total",("over", "under"),("o", "u"))
            if handicap is None and total is None:
                continue
            rows.append(OddsSnapshot(f.key,comp.key,f.home,f.away,f.kickoff,
                f"espn:{provider}",self.now.isoformat(),handicap,h,a,total,over,under))
        return rows

    def fetch_results(self, comp, days_back):
        limit = min(max(days_back,1),150)
        rows = {}
        # Keep the date batches small enough for the scoreboard to return every fixture.
        start = datetime.combine((self.now-timedelta(days=limit)).date(), datetime.min.time(), tzinfo=timezone.utc)
        while start < self.now:
            end = min(start+timedelta(days=29),self.now)
            for e in self._events(comp,start,end):
                when = _utc(e.get("date"))
                state = (e.get("fullStatus") or {}).get("type", {})
                if (e.get("status") != "post" or state.get("name") != "STATUS_FULL_TIME"
                        or not when or not start.date() <= when.date() <= end.date() or when >= self.now):
                    continue
                (home,h),(away,a) = _teams(e)
                if not home or not away or not str(h).isdigit() or not str(a).isdigit():
                    continue
                odds = e.get("odds") or {}
                handicap,_,_ = _pair(odds,"pointSpread",("home", "away"))
                total,_,_ = _pair(odds,"total",("over", "under"),("o", "u"))
                day = when.date().isoformat()
                rows[fixture_key(comp.key,home,away,day)] = Result(comp.key,comp.cls,home,away,int(h),int(a),day,handicap,total)
            start = end+timedelta(days=1)
        return list(rows.values())

    def fetch_live(self, comp):
        rows = []
        for e in self._events(comp,self.now-timedelta(days=1),self.now):
            when = _utc(e.get("date"))
            (home,h),(away,a) = _teams(e)
            if e.get("status") != "in" or when is None or not home or not away:
                continue
            ko = when.replace(tzinfo=None).isoformat(timespec="seconds")
            rows.append(Fixture(fixture_key(comp.key,home,away,ko),comp.key,home,away,ko,"live",
                int(h) if str(h).isdigit() else None,int(a) if str(a).isdigit() else None))
        return rows

    def fetch_lineup(self, comp, fixture):
        return None
