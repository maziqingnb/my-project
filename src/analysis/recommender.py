"""推荐引擎：临场水位 + 历史战绩 -> 亚盘 / 大小球 推荐。

规则化打分，透明可解释；分数 0-100，越远离 50 代表方向越明确。
"""
from __future__ import annotations

from typing import Optional

from ..models import OddsSnapshot, Recommendation, Result
from . import features as F


def _clamp(x: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def _form_signal(hf: dict, af: dict) -> float:
    """主队 vs 客队近期状态（同口径）。"""
    if not hf["played"] or not af["played"]:
        return 0.0
    win_diff = hf["win_rate"] - af["win_rate"]                        # [-1,1]
    gd_diff = (hf["avg_gf"] - hf["avg_ga"]) - (af["avg_gf"] - af["avg_ga"])
    return _clamp(0.7 * win_diff + 0.3 * (gd_diff / 2.0))


def _h2h_signal(h2h: dict) -> float:
    if not h2h["meetings"]:
        return 0.0
    home_pts = h2h["home_wins"] * 3 + h2h["draws"]
    away_pts = h2h["away_wins"] * 3 + h2h["draws"]
    return _clamp((home_pts - away_pts) / (3 * h2h["meetings"]))


def _home_away_signal(ha: dict) -> float:
    return _clamp(ha["home_home_win_rate"] - ha["away_away_win_rate"])


def _confidence(score: float, thresholds: dict) -> str:
    if score >= thresholds["strong"]:
        return "strong"
    if score >= thresholds["watch"]:
        return "watch"
    return "pass"


def recommend_handicap(comp, cfg: dict, results: list[Result],
                       snaps: list[OddsSnapshot]) -> Optional[Recommendation]:
    snaps = F.market_snaps(snaps, "handicap")
    sig = F.handicap_signals(snaps)
    if not sig:
        return None

    home, away = snaps[-1].home, snaps[-1].away
    hf = F.form_stats(results, home, cfg["analysis"]["form_matches"])
    af = F.form_stats(results, away, cfg["analysis"]["form_matches"])
    h2h = F.h2h_stats(results, home, away, cfg["analysis"]["h2h_matches"])
    ha = F.home_away_stats(results, home, away)
    h2hl = F.h2h_line_stats(results, home, away, cfg["analysis"]["h2h_matches"])

    # 历史盘口覆盖：当前主队在历史交锋里打穿盘口的次数占比（相对客队）
    h2h_line_signal = 0.0
    if h2hl["meetings"]:
        h2h_line_signal = (h2hl["home_cover"] - h2hl["away_cover"]) / h2hl["meetings"]

    w = cfg["analysis"]["weights"]["handicap"]
    move_water = w["water_move"] * sig["water_signal"]
    move_line = w["line_move"] * sig["line_signal"]
    # 盘口与水位背离时两者都是噪声，按 0.4 折扣，避免两个反向信号互相抵消后残留错误方向
    if sig.get("conflict"):
        move_water *= 0.4
        move_line *= 0.4

    combined = (
        move_water + move_line
        + w["form"] * _form_signal(hf, af)
        + w["h2h"] * _h2h_signal(h2h)
        + w["home_away"] * _home_away_signal(ha)
        + w.get("h2h_line", 0.0) * h2h_line_signal
    )

    side = "home" if combined >= 0 else "away"
    line = sig["line_last"] if sig["line_last"] is not None else 0.0

    # 升盘陷阱：初盘→临场升盘（主队让球加深）后仍买主队，价值已下降——
    # 市场已把主队看强、盘口加深，再买主队要让更深，复盘里 laliga 主-1.5、primeira 主-2.5
    # 两场都是「升盘仍买主队」没打穿。让球 ≥0.5 且升盘时按升幅扣分。
    trap = 0.0
    if side == "home" and sig["line_signal"] > 0 and line <= -0.5:
        deepen = (sig["line_first"] or 0.0) - (sig["line_last"] or 0.0)
        trap = min(0.2, 0.4 * max(0.0, deepen))
        combined -= trap

    score = 50 + 50 * abs(_clamp(combined))
    # 篮球市场高度有效，盘口/水位变动基本已定价、无信息优势（历史命中率~硬币），
    # 整体降分让篮球更难强推，只有信号极强的场次才上架。
    if comp.sport == "basketball":
        score -= cfg["analysis"].get("basketball_penalty", 8)
    conf = _confidence(score, cfg["analysis"]["thresholds"])

    # 信号可靠性：水位缺失 / 盘口水位背离 / 升盘陷阱，都会降权（供「大小球改走方向」比较用）
    reliability = 1.0
    if sig.get("conflict"):
        reliability *= 0.7
    if sig.get("home_water_first") is None or sig.get("home_water_last") is None:
        reliability *= 0.85
    if trap > 0:
        reliability *= 0.85

    # line 从主队视角：<=0 主队让球，>0 主队受让；方向侧决定"让"还是"受让"
    if abs(line) < 0.01:
        pick = f"{'主队' if side == 'home' else '客队'}（平手盘）"
    elif side == "home":
        pick = f"主队（{'让' if line <= 0 else '受让'} {abs(line):g}）"
    else:
        pick = f"客队（{'受让' if line <= 0 else '让'} {abs(line):g}）"

    reasons = [
        f"亚盘 {sig['line_desc']}",
        sig["water_desc"],
        f"主队近{hf['played']}场 {hf['wins']}胜{hf['draws']}平{hf['losses']}负，场均进{hf['avg_gf']:.1f}/失{hf['avg_ga']:.1f}",
        f"客队近{af['played']}场 {af['wins']}胜{af['draws']}平{af['losses']}负，场均进{af['avg_gf']:.1f}/失{af['avg_ga']:.1f}",
        f"交手{h2h['meetings']}次：主队{h2h['home_wins']}胜{h2h['draws']}平{h2h['away_wins']}负",
    ]
    if h2hl["meetings"]:
        reasons.append(
            f"历史交锋盘口覆盖：主队{h2hl['home_cover']}次打穿/客队{h2hl['away_cover']}次打穿"
            f"（均线 {h2hl['avg_line']:+.2f}）"
        )
    if sig.get("conflict"):
        reasons.append("盘口与水位方向背离，信号可靠性降低")
    if trap > 0:
        reasons.append("升盘后仍买主队，让球线已深，注意诱盘风险")

    history = [
        {"ts": s.ts, "bookmaker": s.bookmaker, "handicap_line": s.handicap_line,
         "handicap_home": s.handicap_home, "handicap_away": s.handicap_away}
        for s in sorted(snaps, key=lambda x: x.ts)
    ]

    return Recommendation(
        fixture_key=snaps[-1].fixture_key, competition=comp.key,
        home=home, away=away, kickoff=snaps[-1].kickoff,
        market="handicap", pick=pick, side=side, line=line, confidence=conf,
        score=round(score, 1), reasons=reasons, reliability=round(reliability, 2),
        signals=dict(line_desc=sig["line_desc"], water_desc=sig["water_desc"],
                     line_first=sig["line_first"], line_last=sig["line_last"],
                     home_water_first=sig["home_water_first"], home_water_last=sig["home_water_last"],
                     away_water_first=sig["away_water_first"], away_water_last=sig["away_water_last"],
                     conflict=sig.get("conflict", False)),
        history=history,
    )


def recommend_totals(comp, cfg: dict, results: list[Result],
                     snaps: list[OddsSnapshot]) -> Optional[Recommendation]:
    snaps = F.market_snaps(snaps, "totals")
    sig = F.totals_signals(snaps)
    if not sig:
        return None

    home, away = snaps[-1].home, snaps[-1].away
    hf = F.form_stats(results, home, cfg["analysis"]["form_matches"])
    af = F.form_stats(results, away, cfg["analysis"]["form_matches"])
    h2ht = F.h2h_totals_stats(results, home, away, cfg["analysis"]["h2h_matches"])

    # 「大小球不好买就换方向」：双方近况样本太少（合计 < min_totals_form）且历史交手
    # 大小球也几乎没数据时，大小球只剩水位/盘口噪声（复盘已证对大小球多次反向），
    # 直接不出大小球推荐，让 recommend_competition 改走方向（亚盘）或观望。
    # 杯赛小组赛阶段（同口径近况常只有 0-1 场）尤其会触发此分支。
    if (comp.sport != "basketball"
            and (hf["played"] + af["played"]) < cfg["analysis"].get("min_totals_form", 4)
            and h2ht["meetings"] < 2):
        return None

    # 历史交手大小球覆盖：大球次数越多越偏向大球
    h2h_total_signal = 0.0
    if h2ht["meetings"]:
        h2h_total_signal = (h2ht["over"] - h2ht["under"]) / h2ht["meetings"]

    # 进攻：双方场均进球之和；防守：双方场均失球之和（相对每队 1.3 球 / 两队 2.6 球基线）。
    # 篮球（NBA）场均得分 ~110，若套用 2.6 基线，attack/defense 恒被 clamp 到 +1，
    # 会把所有 NBA 总分方向压向「大分」，故篮球只走盘口/水位/历史大小球信号。
    # 关键：无近况样本时不要把「场均 0 球」当成「极弱」，否则会错误地把大小球压向小球。
    if comp.sport == "basketball":
        attack = defense = 0.0
    else:
        n_hf = hf["played"]
        n_af = af["played"]
        n_form = int(n_hf > 0) + int(n_af > 0)
        if n_form == 0:
            attack = defense = 0.0
        else:
            gf_sum = (hf["avg_gf"] if n_hf else 0.0) + (af["avg_gf"] if n_af else 0.0)
            ga_sum = (hf["avg_ga"] if n_hf else 0.0) + (af["avg_ga"] if n_af else 0.0)
            baseline = 1.3 * n_form          # 只有一方有近况时按单队基线，不再多扣
            attack = (gf_sum - baseline) / 0.9
            defense = (ga_sum - baseline) / 0.9
        # 近况样本少时，场均进球/失球是噪声（单场 0-0 / 5-0 都会把方向带偏），
        # 按样本量向 0 收缩（约 4 场才可信一半）。样本不足时大小球得分自然跌到
        # 强推线以下，让位给方向（亚盘）——落实「大小球不好买就换方向」。
        n_samples = n_hf + n_af
        shrink = n_samples / (n_samples + 4.0)
        attack *= shrink
        defense *= shrink

    w = cfg["analysis"]["weights"]["totals"]
    move_water = w["water_move"] * sig["over_signal"]
    move_line = w["line_move"] * sig["line_signal"]
    # 大小球的水位尤其噪声（复盘多次「大球降水→反而小球」），盘口与水位背离时按 0.4 折扣
    if sig.get("conflict"):
        move_water *= 0.4
        move_line *= 0.4

    combined = (
        move_water + move_line
        + w["attacking_form"] * _clamp(attack)
        + w["defensive_form"] * _clamp(defense)
        + w.get("h2h_total", 0.0) * h2h_total_signal
    )

    side = "over" if combined >= 0 else "under"
    score = 50 + 50 * abs(_clamp(combined))
    if comp.sport == "basketball":
        score -= cfg["analysis"].get("basketball_penalty", 8)
    conf = _confidence(score, cfg["analysis"]["thresholds"])

    line = sig["line_last"] if sig["line_last"] is not None else 2.5
    if comp.sport == "basketball":
        pick = f"{'大分' if side == 'over' else '小分'}（{line:g}）"
    else:
        pick = f"{'大球' if side == 'over' else '小球'}（{line:g}）"

    # 可靠性：没有大小球水位 / 盘口与水位背离 / 盘口没动，都算「不好买」，
    # 供 recommend_competition 决定是否改走方向（亚盘）。
    reliability = 1.0
    if sig.get("over_first") is None or sig.get("under_first") is None:
        reliability *= 0.6
    if sig.get("conflict"):
        reliability *= 0.6
    if abs(sig["line_signal"]) < 0.05 and abs(sig["over_signal"]) < 0.05:
        reliability *= 0.85          # 盘口、水位都几乎没动，纯靠近况猜方向

    reasons = [
        f"大小球 {sig['line_desc']}",
        sig["over_desc"],
        f"主队近{hf['played']}场场均总进球 {hf['avg_total']:.1f}",
        f"客队近{af['played']}场场均总进球 {af['avg_total']:.1f}",
    ]
    if h2ht["meetings"]:
        reasons.append(
            f"历史交锋大小球：{h2ht['over']}次大/{h2ht['under']}次小（均线 {h2ht['avg_line']:.2f}）"
        )
    if sig.get("conflict"):
        reasons.append("大小球盘口与水位方向背离，不好买")
    elif sig.get("over_first") is None or sig.get("under_first") is None:
        reasons.append("缺少大小球水位，可靠性降低")

    history = [
        {"ts": s.ts, "bookmaker": s.bookmaker, "total_line": s.total_line, "over": s.over, "under": s.under}
        for s in sorted(snaps, key=lambda x: x.ts)
    ]

    return Recommendation(
        fixture_key=snaps[-1].fixture_key, competition=comp.key,
        home=home, away=away, kickoff=snaps[-1].kickoff,
        market="totals", pick=pick, side=side, line=line, confidence=conf,
        score=round(score, 1), reasons=reasons, reliability=round(reliability, 2),
        signals=dict(line_desc=sig["line_desc"], over_desc=sig["over_desc"],
                     line_first=sig["line_first"], line_last=sig["line_last"],
                     over_first=sig["over_first"], over_last=sig["over_last"],
                     under_first=sig["under_first"], under_last=sig["under_last"],
                     conflict=sig.get("conflict", False)),
        history=history,
    )


def _effective_score(r: Recommendation) -> float:
    """二选一时用的「有效分」：大小球可靠性低（不好买）时打折，方向（亚盘）天然更稳。

    可靠性每降 0.1 扣 1.5 分——大小球「盘口与水位背离 / 无水位」时，即便原始分略高，
    也会让位给方向更明确的亚盘。命中率目标：把大小球的噪声推荐压下去，稳住整体 >80%。
    """
    if r.market == "totals":
        return r.score - (1.0 - r.reliability) * 15.0
    return r.score


def market_candidates(comp, cfg, results, snaps):
    """Apply the same scoring independently; leave choice of a single market to callers."""
    return [r for maker in (recommend_handicap, recommend_totals)
            if (r := maker(comp, cfg, results, snaps)) is not None and r.confidence != "pass"]


def recommend_competition(comp, cfg: dict, results: list[Result],
                          odds_by_fixture: dict) -> list[Recommendation]:
    """对某联赛/杯赛的所有场次出推荐（联赛与杯赛各自独立调用、独立口径）。

    同一场比赛若同时有亚盘和大小球两个候选，只保留一个：
    优先分数最高者，但大小球「不好买」（可靠性低）时改走方向（亚盘）。
    """
    recs: list[Recommendation] = []
    for fk, snaps in odds_by_fixture.items():
        snaps = sorted(snaps, key=lambda s: s.ts)
        candidates = market_candidates(comp, cfg, results, snaps)
        if not candidates:
            continue
        # 亚盘 / 大小球二选一：取有效分最高者（大小球可靠性低会被打折）；
        # 同分时方向（亚盘）优先——大小球不可靠时宁可走方向。
        candidates.sort(key=lambda r: (_effective_score(r), r.market == "handicap"),
                        reverse=True)
        recs.append(candidates[0])
    return recs
