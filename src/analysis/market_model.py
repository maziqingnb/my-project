"""Out-of-time Dixon-Coles forecasts and Asian-market settlement values.

The model is supplemental: its probabilities never change the original rule
score, model votes, strong-pick threshold, ledger or notifications.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import math

from penaltyblog.models import DixonColesGoalModel, dixon_coles_weights

from .. import config as C
from ..models import norm_team
from ..storage import write_json

MODEL_NAME = "Penaltyblog Dixon-Coles"
MODEL_VERSION = "1.14.0"
WINDOW_DAYS = 365
MIN_TRAIN = 90
MIN_TEAMS = 14
MIN_VALIDATION = 20


def _fit(history):
    weights=dixon_coles_weights([date.fromisoformat(str(m.date)[:10]) for m in history],xi=0.0018)
    model=DixonColesGoalModel(
        [m.home_goals for m in history],[m.away_goals for m in history],
        [norm_team(m.home) for m in history],[norm_team(m.away) for m in history],
        weights=weights,
    )
    model.fit(minimizer_options={"maxiter":250,"ftol":1e-8})
    return model


def _outcomes(model, matches):
    rows=[]
    for match in matches:
        try:
            forecast=model.predict(norm_team(match.home),norm_team(match.away),max_goals=12).home_draw_away
        except (ValueError,IndexError,KeyError,AttributeError):
            continue
        actual=(float(match.home_goals>match.away_goals),float(match.home_goals==match.away_goals),
                float(match.home_goals<match.away_goals))
        if all(math.isfinite(p) and 0<=p<=1 for p in forecast):
            rows.append((forecast,actual))
    return rows


def _brier(rows):
    return sum(sum((p-y)**2 for p,y in zip(forecast,actual))/3 for forecast,actual in rows)/len(rows)


def _triple(probability,price):
    win,push,lose=(float(probability[k]) for k in ("win","push","lose"))
    if not all(math.isfinite(x) and 0<=x<=1+1e-8 for x in (win,push,lose)):
        raise ValueError("Invalid settlement probabilities")
    if not math.isfinite(price) or price<=0:
        raise ValueError("Invalid market price")
    return {"win":win,"push":push,"lose":lose,"price":price,
            "expected_return":win*price-lose}


def build_market_model(cfg,results_by_comp,odds_by_comp,now=None):
    now=now or datetime.now(timezone.utc)
    window=timedelta(hours=24)
    comps={c.key:c for c in cfg["competitions"] if getattr(c,"sport","football")=="football"}
    reports=[]
    for key,comp in comps.items():
        by_fixture={}
        for snap in odds_by_comp.get(key,[]):
            try:
                kickoff=datetime.fromisoformat(snap.kickoff.replace("Z","+00:00"))
                observed=datetime.fromisoformat(snap.ts.replace("Z","+00:00"))
            except (ValueError,AttributeError,TypeError):
                continue
            if not kickoff.tzinfo:kickoff=kickoff.replace(tzinfo=timezone.utc)
            if not observed.tzinfo:observed=observed.replace(tzinfo=timezone.utc)
            if not (now<kickoff<=now+window) or observed>now or now-observed>timedelta(hours=24):
                continue
            old=by_fixture.get(snap.fixture_key)
            old_at=datetime.fromisoformat(old.ts.replace("Z","+00:00")) if old else None
            if old_at and not old_at.tzinfo:old_at=old_at.replace(tzinfo=timezone.utc)
            if old is None or observed>old_at:by_fixture[snap.fixture_key]=snap
        if not by_fixture:continue
        try:
            cutoff=(now-timedelta(days=WINDOW_DAYS)).date().isoformat()
            history=sorted((m for m in results_by_comp.get(key,[])
                if cutoff<=str(m.date)[:10]<now.date().isoformat()
                and type(m.home_goals)is int and type(m.away_goals)is int
                and 0<=m.home_goals<=12 and 0<=m.away_goals<=12
                and norm_team(m.home) and norm_team(m.away)),
                key=lambda m:(str(m.date),norm_team(m.home),norm_team(m.away)))
            teams={norm_team(m.home) for m in history}|{norm_team(m.away) for m in history}
            split=int(len(history)*0.8)
            training,holdout=history[:split],history[split:]
            if len(training)<MIN_TRAIN or len(teams)<MIN_TEAMS or len(holdout)<MIN_VALIDATION:continue
            validation_model=_fit(training)
            validation=_outcomes(validation_model,holdout)
            if len(validation)<MIN_VALIDATION:continue
            counts=[sum(m.home_goals>m.away_goals for m in training),
                    sum(m.home_goals==m.away_goals for m in training),
                    sum(m.home_goals<m.away_goals for m in training)]
            frequency=[x/sum(counts) for x in counts]
            baseline=[(frequency,actual) for _,actual in validation]
            brier,baseline_brier=_brier(validation),_brier(baseline)
            validated=brier<baseline_brier
            model=_fit(history)
            audit={"method":MODEL_NAME,"version":MODEL_VERSION,"validated":validated,
                   "train_matches":len(training),"all_matches":len(history),
                   "validation_matches":len(validation),"validation_brier":round(brier,4),
                   "baseline_brier":round(baseline_brier,4),"window_days":WINDOW_DAYS,
                   "cutoff":cutoff,"through":str(history[-1].date)}
            for fixture,snap in by_fixture.items():
                try:
                    prediction=model.predict(norm_team(snap.home),norm_team(snap.away),max_goals=12)
                    hand,totals={},{}
                    if snap.handicap_line is not None and snap.handicap_home is not None and snap.handicap_away is not None:
                        home=prediction.asian_handicap_probs("home",snap.handicap_line)
                        away=prediction.asian_handicap_probs("away",-snap.handicap_line)
                        hand={"line":snap.handicap_line,"home":_triple(home,snap.handicap_home),
                              "away":_triple(away,snap.handicap_away)}
                    if snap.total_line is not None and snap.over is not None and snap.under is not None:
                        under,push,over=prediction.totals(snap.total_line)
                        totals={"line":snap.total_line,"over":_triple({"win":over,"push":push,"lose":under},snap.over),
                                "under":_triple({"win":under,"push":push,"lose":over},snap.under)}
                    quote_time=datetime.fromisoformat(snap.ts.replace("Z","+00:00"))
                    if not quote_time.tzinfo:quote_time=quote_time.replace(tzinfo=timezone.utc)
                    report={"fixture_key":fixture,"competition":key,"home":snap.home,"away":snap.away,
                            "kickoff":snap.kickoff,"quote_ts":quote_time.isoformat(),
                            "quote":{"handicap_line":snap.handicap_line,"handicap_home":snap.handicap_home,
                                     "handicap_away":snap.handicap_away,"total_line":snap.total_line,
                                     "over":snap.over,"under":snap.under},
                            "forecast":{"home":float(prediction.home_win),"draw":float(prediction.draw),
                                        "away":float(prediction.away_win),"expected_home_goals":float(prediction.home_goal_expectation),
                                        "expected_away_goals":float(prediction.away_goal_expectation)},
                            "handicap":hand,"totals":totals,"audit":audit}
                    reports.append(report)
                except (ValueError,IndexError,KeyError,AttributeError,TypeError,OverflowError):continue
            print(f"[Penaltyblog] {key} Brier {brier:.3f} / 联赛基线 {baseline_brier:.3f}，样本外 {len(validation)} 场；"+('纳入概率比较' if validated else '未胜过基线、不参与排名'))
        except Exception as exc:
            print(f"[Penaltyblog] {key} 不可用：{type(exc).__name__}")
    return {"generated_at":now.isoformat(),"model":MODEL_NAME,"version":MODEL_VERSION,
            "window_hours":24,"records":reports}


def publish_market_model(cfg,results_by_comp,odds_by_comp):
    report=build_market_model(cfg,results_by_comp,odds_by_comp)
    write_json(C.DOCS_REPORTS_DIR/"market_model.json",report)
    return report
