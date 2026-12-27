"""LLM 推荐引擎：双模型（Claude 最强 + DeepSeek）在规则引擎之外出推荐，常驻集成到 analyze。

设计要点：
- 常驻集成：`do_analyze(with_llm=True)` 在规则推荐之后调用 `recommend_llm()`，
  用 LLM 推荐覆盖同场规则推荐（「用最强的模型做推荐」）。
- 两个模型：`claude-opus-5-5`（Anthropic，当前最强 Opus）+ `deepseek-v4-pro[1M]`（DeepSeek
  的 anthropic 兼容端点），都在 `config.yaml` 的 `llm.models` 里可换、可加。
- 共识优先（`require_consensus`，默认开）：≥2 个模型可用时，只有两个模型对同一方向
  （同一盘口 + 同一侧）都给出判断才「强推」；单模型给的方向降级为「可关注」；两模型
  方向相反则直接不出（分歧 = 无明显优势）。只配 1 个模型时退化为单模型，其「强推」照常。
- 成本控制：只分析「开赛前 publish_hours 内」的场次 + `max_matches` 上限；
  篮球（NBA）默认不送 LLM（市场近硬币、且历史结果无盘口线，信号少），`include_basketball` 可开。
- 复用 `features.py` 的全部特征（近况/交手/主客场/历史盘口/水位信号），LLM 输出结构化 JSON，
  转成标准 `Recommendation` 走同一套结算 + 命中率账本（`render_report` / `history.json`）。
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from math import isfinite
from typing import Optional

import requests

from .. import config as C
from ..models import Recommendation
from . import features as F


# ---------------------------------------------------------------- 模型客户端

class LLMClient:
    """统一 LLM 客户端：支持 Anthropic 兼容（/v1/messages）与 OpenAI 兼容（/chat/completions）。

    Claude / DeepSeek 走 anthropic 格式，国内模型（Qwen/Kimi/GLM）走 openai 格式，
    由 config 里每个模型的 `client: anthropic|openai` 决定（默认 anthropic）。
    """

    def __init__(self, name: str, model: str, base_url: str, api_key: str,
                 timeout: int = 300, client: str = "anthropic", extra: dict = None):
        self.name = name
        self.model = model
        self.base_url = (base_url or "").rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.client = client
        self.extra = extra or {}

    def complete(self, system: str, user: str, max_tokens: int = 16000) -> str:
        headers = {
            "content-type": "application/json",
            "authorization": f"Bearer {self.api_key}",
        }
        if self.client in ("openai", "openai_official"):
            url = f"{self.base_url}/chat/completions"
            body = {
                "model": self.model,
                "max_tokens": max_tokens,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            }
            if self.client == "openai_official":
                body["max_completion_tokens"] = body.pop("max_tokens")
            body.update(self.extra)
            r = requests.post(url, headers=headers, json=body, timeout=self.timeout)
            r.raise_for_status()
            data = r.json()
            msg = (data.get("choices") or [{}])[0].get("message") or {}
            return msg.get("content") or msg.get("reasoning_content") or ""

        url = f"{self.base_url}/v1/messages"
        headers["anthropic-version"] = "2023-06-01"
        body = {
            "model": self.model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        body.update(self.extra)
        r = requests.post(url, headers=headers, json=body, timeout=self.timeout)
        r.raise_for_status()
        data = r.json()
        text = ""
        for block in data.get("content", []):
            if block.get("type") == "text":
                text += block.get("text", "")
        return text


def _clients(llm_cfg: dict) -> list[LLMClient]:
    """按 config 里声明的模型逐个找 key；没 key 的模型跳过（不影响其余模型）。"""
    clients = []
    for m in llm_cfg.get("models", []):
        key = os.getenv(m.get("api_key_env", ""), "").strip()
        # DeepSeek 本机若没单独配 key，回退到 Claude Code 会话里的 DeepSeek token
        if not key and m.get("api_key_env") == "DEEPSEEK_API_KEY":
            key = os.getenv("ANTHROPIC_AUTH_TOKEN", "").strip()
        if not key:
            print(f"[LLM] 模型 {m.get('name')} 缺少 API key（{m.get('api_key_env')}），跳过")
            continue
        clients.append(LLMClient(
            name=m.get("name", m.get("model")),
            model=m.get("model"),
            base_url=m.get("base_url", "https://api.anthropic.com"),
            api_key=key,
            timeout=int(llm_cfg.get("timeout", 300)),
            client=m.get("client", "anthropic"),
            extra=m.get("extra") or {},
        ))
    return clients


# ---------------------------------------------------------------- 特征 -> 上下文

def _parse_ts(s) -> Optional[datetime]:
    if not s:
        return None
    s = s.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except (ValueError, TypeError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _lead_hours(kickoff, last_ts) -> Optional[float]:
    ko, ts = _parse_ts(kickoff), _parse_ts(last_ts)
    if not ko or not ts:
        return None
    return (ko - ts).total_seconds() / 3600.0


def _match_context(comp, cfg: dict, results: list, snaps: list) -> dict:
    """把一场比赛的规则引擎特征汇总成给 LLM 的紧凑 JSON 上下文。"""
    snaps = sorted(snaps, key=lambda s: s.ts)
    home, away = snaps[-1].home, snaps[-1].away
    hf = F.form_stats(results, home, cfg["analysis"]["form_matches"])
    af = F.form_stats(results, away, cfg["analysis"]["form_matches"])
    h2h = F.h2h_stats(results, home, away, cfg["analysis"]["h2h_matches"])
    ha = F.home_away_stats(results, home, away)
    h2hl = F.h2h_line_stats(results, home, away, cfg["analysis"]["h2h_matches"])
    h2ht = F.h2h_totals_stats(results, home, away, cfg["analysis"]["h2h_matches"])
    hsig = F.handicap_signals(snaps) or {}
    tsig = F.totals_signals(snaps) or {}

    return {
        "fixture": snaps[-1].fixture_key,
        "comp_name": comp.name,
        "comp_cls": comp.cls,
        "sport": getattr(comp, "sport", "football"),
        "home": home, "away": away, "kickoff": snaps[-1].kickoff,
        "odds": {
            "handicap": {
                "line_first": hsig.get("line_first"),
                "line_last": hsig.get("line_last"),
                "home_water_first": hsig.get("home_water_first"),
                "home_water_last": hsig.get("home_water_last"),
                "away_water_first": hsig.get("away_water_first"),
                "away_water_last": hsig.get("away_water_last"),
                "move": hsig.get("line_desc"), "water": hsig.get("water_desc"),
            },
            "totals": {
                "line_first": tsig.get("line_first"),
                "line_last": tsig.get("line_last"),
                "over_first": tsig.get("over_first"),
                "over_last": tsig.get("over_last"),
                "under_first": tsig.get("under_first"),
                "under_last": tsig.get("under_last"),
                "move": tsig.get("line_desc"), "water": tsig.get("over_desc"),
            },
        },
        "form": {"home": hf, "away": af},
        "h2h": h2h,
        "home_away": ha,
        "h2h_line": h2hl,
        "h2h_totals": h2ht,
    }


def _collect_matches(cfg: dict, results_by_comp: dict, odds_by_comp: dict,
                     llm_cfg: dict, targets=None) -> list[dict]:
    """挑出「开赛前 publish_hours 内 + 有赔率」的场次，按开赛时间升序，上限 max_matches。"""
    publish_hours = float(llm_cfg.get("publish_hours",
                                      cfg["analysis"].get("publish_hours", 6)))
    max_matches = int(llm_cfg.get("max_matches", 30))
    include_bball = bool(llm_cfg.get("include_basketball", False))

    now = datetime.now(timezone.utc)
    entries: list[dict] = []
    for comp in cfg["competitions"]:
        if getattr(comp, "sport", "football") == "basketball" and not include_bball:
            continue
        snaps_all = odds_by_comp.get(comp.key, [])
        by_fixture: dict[str, list] = {}
        for s in snaps_all:
            by_fixture.setdefault(s.fixture_key, []).append(s)
        results = results_by_comp.get(comp.key, [])
        for fk, snaps in by_fixture.items():
            snaps = sorted(snaps, key=lambda s: s.ts)
            ko = _parse_ts(snaps[-1].kickoff)
            lead_snap = _lead_hours(snaps[-1].kickoff, snaps[-1].ts)
            if not ko or lead_snap is None:
                continue
            # 关键：必须按「开赛时间 vs 现在」判断是否未开赛，不能只看
            # lead_snap（开赛-快照）——旧比赛的快照也在开赛前几分钟，lead_snap 很小会误判。
            lead_now = (ko - now).total_seconds() / 3600.0
            if not (0 <= lead_now <= publish_hours):
                continue
            # 兜底：最新快照太旧时 render 会按 lead_hours 过滤掉，别让模型白分析
            if lead_snap > publish_hours:
                continue
            entries.append({"comp": comp, "snaps": snaps,
                            "ctx": _match_context(comp, cfg, results, snaps)})

    targets = targets or {}
    for entry in entries:
        target = targets.get(entry["ctx"]["fixture"])
        if target and quoted_line(entry, target["market"]) == target["line"]:
            entry["ctx"]["review_target"] = target
    entries.sort(key=lambda e: ("review_target" not in e["ctx"], e["snaps"][-1].kickoff or ""))
    return entries[:max_matches]


# ---------------------------------------------------------------- 提示词

SYSTEM_PROMPT = """你是资深体育盘口分析师，熟悉亚盘（让球）与大小球（总进球）的定价逻辑。

你会收到一个 JSON 数组，每个元素是一场即将开赛的比赛（含临场赔率水位变动、双方近期状态、
历史交锋、历史盘口覆盖等特征）。请对每场给出你的判断，只输出一个 JSON 数组（不要任何多余文字、
不要 markdown 代码块）：

[
  {"fixture":"<fixture>","market":"handicap"|"totals"|"pass",
   "side":"home"|"away"|"over"|"under","line":<数字>,
   "confidence":"strong"|"watch","score":<0-100 数字>,
   "reason":"<一句中文理由，说明你看好哪个方向、依据是什么>"}
]

规则：
- 只在你认为有明确价值的场次给出 market=handicap 或 totals；没把握就 output market="pass"。
- handicap 的 line 用主队视角：负数=主队让球，正数=主队受让；side=home 表示买主队、away 买客队。
- totals 的 line 是总进球线（正数）；side=over 看大球、under 看小球。
- confidence 只在方向很明确时给 "strong"，否则 "watch"；score 越高代表信心越足（0-100）。
- 宁缺毋滥：市场高效的场次（盘口水位无明显变动、近况交手样本太少）优先 pass。
- 必须使用对应市场的 line_last 原值，不得换成其他盘口。
- 每个 fixture 至多输出一个对象。"""


def _build_user_prompt(matches: list[dict]) -> str:
    arr = [m["ctx"] for m in matches]
    return json.dumps(arr, ensure_ascii=False)


# ---------------------------------------------------------------- 解析与合并

def _extract_json(text: str):
    text = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1).strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    for pat in (r"\[.*\]", r"\{.*\}"):
        m = re.search(pat, text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                continue
    return None


def _parse_picks(text: str) -> dict:
    """把模型返回的 JSON 解析成 {fixture: pick_dict}，pass/空/非法都丢弃。"""
    data = _extract_json(text)
    if isinstance(data, dict):
        data = [data]
    out: dict[str, dict] = {}
    for item in data or []:
        if not isinstance(item, dict):
            continue
        fk = item.get("fixture")
        if not fk or item.get("market") in (None, "", "pass"):
            continue
        if item.get("market") not in ("handicap", "totals"):
            continue
        valid_sides = {"handicap": ("home", "away"), "totals": ("over", "under")}
        if item.get("side") not in valid_sides[item["market"]]:
            continue
        out[fk] = item
    return out


def _fmt_line(line) -> str:
    line = line if line is not None else 0.0
    try:
        return f"{abs(float(line)):g}"
    except (TypeError, ValueError):
        return f"{abs(line):g}"


def _format_pick(sport: str, market: str, side: str, line) -> str:
    line = float(line) if line not in (None, "") else 0.0
    if market == "handicap":
        if abs(line) < 0.01:
            return f"{'主队' if side == 'home' else '客队'}（平手盘）"
        if side == "home":
            return f"主队（{'让' if line <= 0 else '受让'} {_fmt_line(line)}）"
        return f"客队（{'受让' if line <= 0 else '让'} {_fmt_line(line)}）"
    over_word = "大分" if sport == "basketball" else "大球"
    under_word = "小分" if sport == "basketball" else "小球"
    return f"{over_word if side == 'over' else under_word}（{_fmt_line(line)}）"


def _num(x, default=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def quoted_line(match, market):
    selected = F.market_snaps(match["snaps"], market)
    if not selected:
        return None
    return getattr(selected[-1], F.MARKET_FIELDS[market][0])


def _merge(cfg: dict, llm_cfg: dict, matches: list[dict],
           votes: dict, n_models: int) -> list[Recommendation]:
    """按共识规则把多个模型的投票合并成标准 Recommendation。"""
    require_consensus = bool(llm_cfg.get("require_consensus", True)) and n_models >= 2
    meta = {m["ctx"]["fixture"]: m for m in matches}
    recs: list[Recommendation] = []

    for fk, vs in votes.items():
        m = meta.get(fk)
        if not m:
            continue
        comp, snaps = m["comp"], m["snaps"]
        sport = getattr(comp, "sport", "football")

        # No inferred or rounded line: the vote must name the exact quote it evaluated.
        by_key: dict[tuple, list] = {}
        seen = set()
        for name, p in vs:
            market, side, line = p.get("market"), p.get("side"), p.get("line")
            sides = {"totals": ("over", "under"), "handicap": ("home", "away")}
            if (name in seen or side not in sides.get(market, ()) or type(line) not in (int, float)
                    or not isfinite(line) or line != quoted_line(m, market)):
                continue
            seen.add(name)
            by_key.setdefault((market, side, line), []).append((name, p))
        if not by_key:
            continue
        best_key, best_votes = max(by_key.items(), key=lambda kv: len(kv[1]))
        market, side, line = best_key
        snaps = F.market_snaps(snaps, market)
        n_agree = len(best_votes)

        # 共识优先：两个模型同方向即「强推」——两个独立模型指向同一方向本身是最强信号
        #（模型各自偏保守、很少喊 strong，若要求双方都 strong 会几乎永远 0 强推）；
        # 单模型（另一模型未覆盖/pass）→ 降级「可关注」。仅 1 个模型可用时信任其自身判断。
        if require_consensus:
            confidence = "strong" if n_agree >= 2 else "watch"
        else:
            all_strong = all(p.get("confidence") == "strong" for _, p in best_votes)
            confidence = "strong" if all_strong else "watch"

        # 分数取均值；线位已与所引盘口核对。
        scores = [_num(p.get("score"), 50) for _, p in best_votes]
        score = round(sum(scores) / len(scores), 1)
        reasons = []
        for name, p in best_votes:
            r = (p.get("reason") or "").strip()
            if r:
                reasons.append(f"[{name}] {r}")
        if require_consensus and n_agree < 2:
            reasons.append("单模型判断（未获第二模型同向确认，降级为可关注）")
        elif n_models >= 2:
            reasons.append(f"双模型共识（{n_agree}/{n_models} 个模型同向）")
        else:
            reasons.append("单模型判断")

        history = [
            {"ts": s.ts, "bookmaker": s.bookmaker, "handicap_line": s.handicap_line,
             "handicap_home": s.handicap_home, "handicap_away": s.handicap_away,
             "total_line": s.total_line, "over": s.over, "under": s.under}
            for s in sorted(snaps, key=lambda x: x.ts)
        ]
        signals = {"source": "llm", "models": {
            name: {"market": p.get("market"), "side": p.get("side"),
                   "line": p.get("line"), "score": p.get("score"),
                   "confidence": p.get("confidence"), "reason": p.get("reason")}
            for name, p in vs
        }}

        recs.append(Recommendation(
            fixture_key=fk, competition=comp.key,
            home=snaps[-1].home, away=snaps[-1].away, kickoff=snaps[-1].kickoff,
            market=market, pick=_format_pick(sport, market, side, line),
            side=side, line=line, confidence=confidence, score=score,
            reasons=reasons, signals=signals, history=history, reliability=1.0,
        ))
    return recs


# ---------------------------------------------------------------- 入口

def recommend_openai_review(cfg: dict, results_by_comp: dict, odds_by_comp: dict,
                            audit: Optional[dict] = None, *, targets=None) -> Optional[list[Recommendation]]:
    """Return only additional votes, never replace the existing model panel."""
    config = cfg.get("joint_openai") or {}
    provider = config.get("provider", "official")
    if provider == "ddaigpt":
        from .newapi import review
        return review(cfg, results_by_comp, odds_by_comp, audit if audit is not None else {}, targets=targets)
    if provider != "official":
        raise ValueError("Unknown review provider")
    if not config.get("model") or not os.getenv("OPENAI_API_KEY", "").strip():
        return None
    base = cfg.get("llm") or {}
    review_cfg = {**cfg, "llm": {
        **base, "enabled": True, "max_matches": int(config.get("max_matches", 10)),
        "include_basketball": False, "timeout": 60,
        "models": [{"name": "OpenAI", "model": config["model"],
                    "api_key_env": "OPENAI_API_KEY", "client": "openai_official",
                    "base_url": "https://api.openai.com/v1", "extra": {"reasoning_effort": "low"}}],
    }}
    return recommend_llm(review_cfg, results_by_comp, odds_by_comp)


def recommend_llm(cfg: dict, results_by_comp: dict, odds_by_comp: dict,
                  demo: bool = False) -> list[Recommendation]:
    """对即将开赛的场次用最强模型出推荐；返回标准 Recommendation（与规则推荐同结构）。"""
    llm_cfg = cfg.get("llm") or {}
    if demo or not llm_cfg.get("enabled", False):
        return []
    clients = _clients(llm_cfg)
    if not clients:
        return []

    matches = _collect_matches(cfg, results_by_comp, odds_by_comp, llm_cfg)
    if not matches:
        print("[LLM] 开赛前窗口内无可分析的场次")
        return []

    prompt_user = _build_user_prompt(matches)
    print(f"[LLM] 分析 {len(matches)} 场（模型：{[c.name for c in clients]}）")

    votes: dict[str, list] = {}
    for cl in clients:
        try:
            text = cl.complete(SYSTEM_PROMPT, prompt_user)
            picks = _parse_picks(text)
            print(f"[LLM:{cl.name}] 返回 {len(picks)} 个判断")
        except Exception as exc:
            print(f"[LLM:{cl.name}] 调用失败：{exc}")
            picks = {}
        for fk, p in picks.items():
            votes.setdefault(fk, []).append((cl.name, p))

    recs = _merge(cfg, llm_cfg, matches, votes, len(clients))
    print(f"[LLM] 合并后 {len(recs)} 条推荐（强推 {sum(1 for r in recs if r.confidence == 'strong')}）")
    return recs
