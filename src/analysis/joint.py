"""Publish a second opinion without changing the original picks or settlement."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from math import isfinite

from .. import config as C
from ..storage import write_json
from .features import market_snaps

MARKETS = {
    "handicap": ("handicap_line", "handicap_home", "handicap_away"),
    "totals": ("total_line", "over", "under"),
}
SIDES = {"handicap": {"home", "away"}, "totals": {"over", "under"}}


def _ts(value):
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError, AttributeError):
        return None


def _valid_number(value):
    return type(value) in (int, float) and isfinite(value)


def _quote_history(snaps, market, now):
    """Compare snapshots of the same market and provider as the analysis."""
    fields = MARKETS[market]
    available = [s for s in snaps if (ts := _ts(s.ts)) and ts <= now]
    series = [(_ts(s.ts), s, tuple(getattr(s, f) for f in fields))
              for s in market_snaps(available, market)]
    if not series:
        return None
    series.sort(key=lambda item: item[0])
    last_ts, last, current = series[-1]

    def complete(quote):
        return all(_valid_number(v) for v in quote) and min(quote[1:]) > 0

    if not last.bookmaker or not complete(current):
        return None
    first = next((item for item in series if item[0] < last_ts
                  and item[1].bookmaker == last.bookmaker and complete(item[2])), None)
    if not first:
        first = series[-1]  # A single observation is not an opening line.
    return {"bookmaker": last.bookmaker, "first_at": first[0].isoformat(),
            "last_at": last_ts.isoformat(), "first": first[2], "last": current}


def _review_status(fixture_key, audit):
    if fixture_key in audit.get("issues", {}):
        return audit["issues"][fixture_key]
    if fixture_key in audit.get("passes", {}):
        return "pass"
    if audit.get("status") == "unconfigured":
        return "unconfigured"
    if "reviewed" in audit:
        return "outside_batch"
    return "missing"


def _view(rec):
    if rec is None:
        return None
    return {"market": rec.market, "pick": rec.pick, "side": rec.side,
            "line": rec.line if _valid_number(rec.line) else None,
            "confidence": rec.confidence, "reasons": rec.reasons[:4],
            "models": list(rec.signals.get("models", {}))}


def combine_ai_reviews(existing, openai, audit=None):
    """Add the extra reviewer as an independent vote only when configured.

    A missing or dissenting vote cannot be silently replaced by another model's
    conclusion. The original recommendations and provider opinions stay intact.
    """
    if openai is None:
        return list(existing)
    audit = audit or {}
    reviewer = audit.get("provider", "OpenAI")
    key = lambda r: (r.competition, r.fixture_key)
    legacy = {key(r): r for r in existing}
    extra = {key(r): r for r in openai}
    output = []
    for fixture in sorted(legacy.keys() | extra.keys()):
        prior, fresh = legacy.get(fixture), extra.get(fixture)
        base = prior or fresh
        opinions = {}
        for rec in (prior, fresh):
            if rec:
                opinions.update(rec.signals.get("models", {}))
        signals = {**base.signals, "models": opinions}
        if not prior:
            confidence = "watch"
            reasons = [f"仅 {reviewer} 给出方向，缺少已有模型的确认。", *fresh.reasons]
        elif not fresh:
            confidence = "pass" if audit else ("watch" if prior.confidence == "strong" else prior.confidence)
            abstained = audit.get("passes", {})
            if base.fixture_key in abstained:
                note = f"{reviewer} 选择观望。{abstained[base.fixture_key]}"
            elif base.fixture_key in audit.get("issues", {}):
                note = f"{reviewer} 本场复核未完成，以下是已有模型的判断。"
            elif "reviewed" in audit:
                note = f"本场未纳入 {reviewer} 本轮复核，仅展示已有模型的判断。"
            else:
                note = f"{reviewer} 未给出有效方向，本场不作综合推荐。"
            reasons = [note, *prior.reasons]
        else:
            market = {"handicap": "亚盘", "totals": "大小球"}.get(fresh.market, fresh.market)
            summary = f"{reviewer}：{market} {fresh.pick}。"
            compatible = (prior.market == fresh.market and prior.side == fresh.side
                          and _valid_number(prior.line) and prior.line == fresh.line
                          and _ts(prior.kickoff) == _ts(fresh.kickoff))
            if not compatible:
                confidence = "pass"
                signals["review_disagreement"] = True
                detail = f"{reviewer} 与已有模型的市场、方向或盘口线位不一致。"
                signals["review_disagreement_detail"] = detail
            elif prior.confidence == fresh.confidence == "strong":
                confidence = "strong"
                detail = f"{reviewer} 与已有模型均支持同一盘口、线位和方向。"
            else:
                confidence = "pass" if "pass" in (prior.confidence, fresh.confidence) else "watch"
                detail = f"{reviewer} 与已有模型方向一致，信号不足时只关注。"
            reasons = [detail, summary, *fresh.reasons[:1], *prior.reasons[:1]]
        if audit:
            signals["extra_status"] = "voted" if fresh else _review_status(base.fixture_key, audit)
        output.append(replace(base, confidence=confidence, reasons=reasons, signals=signals))
    return output


def matched_rule_candidates(cfg, rules, reviews, results, odds, now=None):
    """If the legacy shortlist chose the other market, test the AI market independently.

    Keep only eligible rule/AI pairs as priority targets for the third reviewer.
    Neither the original rating nor a dissenting AI opinion is overridden.
    """
    from .recommender import market_candidates

    now = now or datetime.now(timezone.utc)
    window = timedelta(hours=float(cfg["analysis"].get("publish_hours", 6)))
    comps = {c.key: c for c in cfg["competitions"] if c.sport == "football"}
    initial = {(r.competition, r.fixture_key): r for r in rules}
    by_fixture = {}
    for key in comps:
        for snap in odds.get(key, ()):
            by_fixture.setdefault((key, snap.fixture_key), []).append(snap)
    targets = {}
    for ai in reviews:
        ko = _ts(ai.kickoff)
        if (ai.competition not in comps or ai.confidence != "strong" or ai.market not in MARKETS
                or ai.side not in SIDES[ai.market] or not ko or not now < ko <= now + window):
            continue
        key = (ai.competition, ai.fixture_key)
        snaps = by_fixture.get(key, [])
        quote = _quote_history(snaps, ai.market, now)
        if (not quote or quote["first_at"] == quote["last_at"] or quote["last"][0] != ai.line
                or _ts(quote["last_at"]) + timedelta(minutes=90) <= now):
            continue
        if any(v.get("market") == ai.market and v.get("side") in SIDES[ai.market]
               and v["side"] != ai.side for v in ai.signals.get("models", {}).values()):
            continue
        rule = initial.get(key)
        if not rule or rule.market != ai.market:
            rule = next((p for p in market_candidates(comps[ai.competition], cfg, results.get(ai.competition, []),
                                                     sorted(snaps, key=lambda s:s.ts)) if p.market == ai.market), None)
        if (rule is None or rule.confidence != "strong" or rule.side != ai.side or rule.line != ai.line
                or _ts(rule.kickoff) != ko or rule.signals.get("conflict")):
            continue
        # Market and line are given to the reviewer, but not the desired answer.
        targets[ai.fixture_key] = {"market": ai.market, "line": ai.line}
        initial[key] = rule
    return list(initial.values()), targets


def build_joint_report(cfg, rules, reviews, odds_by_comp, now=None):
    """Only name a direction when both engines and a recent quote agree."""
    now = now or datetime.now(timezone.utc)
    window = float(cfg["analysis"].get("publish_hours", 6))
    freshness = timedelta(minutes=90)
    comps = {c.key: c for c in cfg["competitions"] if c.sport == "football"}
    snapshots = {}
    for comp in comps:
        for s in odds_by_comp.get(comp, ()):
            snapshots.setdefault((comp, s.fixture_key), []).append(s)
    original = {(r.competition, r.fixture_key): r for r in rules}
    second = {(r.competition, r.fixture_key): r for r in reviews}
    items = []
    for key in original.keys() | second.keys():
        comp = comps.get(key[0])
        rule, ai = original.get(key), second.get(key)
        base = rule or ai
        ko = _ts(base.kickoff)
        if not comp or ko is None or not (now < ko <= now + timedelta(hours=window)):
            continue
        quote = (_quote_history(snapshots.get(key, []), base.market, now)
                 if base.market in MARKETS else None)
        quotes = {market: value for market in MARKETS
                  if (value := _quote_history(snapshots.get(key, []), market, now))}
        expires = min(ko, _ts(quote["last_at"]) + freshness) if quote else now
        status, pick = "pass", None
        if not rule or not ai:
            detail = "原推荐或 AI 未给出有效方向，不合成推荐。"
        elif (_ts(rule.kickoff) != _ts(ai.kickoff) or rule.market != ai.market
              or rule.side != ai.side or rule.side not in SIDES.get(rule.market, ())):
            detail = "原推荐与 AI 的市场、方向或开赛时间不一致。"
        elif ai.signals.get("review_disagreement"):
            detail = ai.signals["review_disagreement_detail"]
        elif not quote or quote["first_at"] == quote["last_at"] or expires <= now:
            detail = "缺少同一机构的双边水位对照，或水位快照已过期。"
        elif not (_valid_number(rule.line) and _valid_number(ai.line)
                  and rule.line == ai.line == quote["last"][0]):
            detail = "原推荐、AI 或最新盘口的线位不一致。"
        elif rule.signals.get("conflict"):
            detail = "盘口与水位方向背离。"
        elif any(v.get("market") == rule.market and v.get("side") in SIDES[rule.market]
                 and v["side"] != rule.side for v in ai.signals.get("models", {}).values()):
            detail = "AI 模型对同一盘口仍有相反方向。"
        elif not any(v.get("market") == rule.market and v.get("side") == rule.side
                     and _valid_number(v.get("line")) and v["line"] == rule.line
                     for v in ai.signals.get("models", {}).values()):
            detail = "AI 没有明确确认这条盘口线。"
        elif rule.confidence == ai.confidence == "strong":
            status, pick = "recommend", rule.pick
            detail = "原推荐与 AI 均支持同一方向，且与最新盘口线位一致。"
        elif rule.confidence in ("strong", "watch") and ai.confidence in ("strong", "watch"):
            status = "watch"
            detail = "方向一致，但至少一方仅建议关注。"
        else:
            detail = "至少一方选择观望。"
        items.append({"fixture_key": key[1], "competition_name": comp.name,
                      "market": base.market, "home": base.home, "away": base.away,
                      "kickoff": ko.isoformat(), "rule": _view(rule), "ai": _view(ai),
                      "quote": quote, "quotes": quotes, "status": status, "pick": pick, "reason": detail,
                      "expires_at": expires.isoformat()})
    items.sort(key=lambda row: (row["status"] != "recommend", row["kickoff"], row["fixture_key"]))
    return {"generated_at": now.isoformat(), "matches": items}


def publish_joint_report(cfg, rules, reviews, odds_by_comp, audit=None):
    report = build_joint_report(cfg, rules, reviews, odds_by_comp)
    if audit:
        report["reviewer"] = {k: audit[k] for k in ("provider", "model", "status", "requested",
                                                   "picks", "abstentions", "reviewed", "errors", "batches",
                                                   "retries", "attempts") if k in audit}
        by_key = {rec.fixture_key: rec for rec in reviews}
        for item in report["matches"]:
            fk = item["fixture_key"]
            record = by_key.get(fk)
            item["extra_status"] = (record.signals.get("extra_status") if record else None) or _review_status(fk, audit)
            if item["extra_status"] not in ("voted", "pass"):
                item.update(status="pass", pick=None, reason="第三路复核未完成，仅展示原规则与已有模型的分析。")
            elif item["extra_status"] == "pass":
                item.update(status="pass", pick=None, reason="第三路模型明确选择观望。")
    write_json(C.DOCS_REPORTS_DIR / "joint.json", report)
    return report
