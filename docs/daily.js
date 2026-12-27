// One relative leader, distinct from the original strong-pick ledger.
(function (root) {
  "use strict";
  const hour = 3600000;
  const list = (xs) => (Array.isArray(xs) ? xs : []);
  function time(s) {
    if (typeof s !== "string" || !s) return 0;
    return Date.parse(/Z$|[+-]\d\d:\d\d$/i.test(s) ? s : s + "Z") || 0;
  }
  function marketInfo(p) {
    if (p.market === "handicap" && ["home", "away"].includes(p.side)) return ["handicap_home", "handicap_away"];
    if (p.market === "totals" && ["over", "under"].includes(p.side)) return ["over", "under"];
    return null;
  }
  function quote(p, pair, now) {
    const latest = list(p.history).reduce((a, b) => (time(b?.ts) > time(a?.ts) ? b : a), null);
    const at = time(latest?.ts);
    if (!at || at > now || now - at >= 24 * hour) return null;
    const water = pair.map((k) => latest[k]);
    if (!water.every((x) => Number.isFinite(x) && x > 0)) return null;
    return { at, water, bookmaker: latest.bookmaker || null, line_type: latest.line_type || null };
  }
  function modelEstimate(record, pick, quote, at) {
    if (!record?.audit || !quote || Math.abs(time(record.quote_ts) - at) > 2000) return null;
    const selected = record[pick.market]?.[pick.side];
    const container = record[pick.market];
    if (!selected || !container) return null;
    const line = container.line;
    const recordedLine = record.quote?.[pick.market === "totals" ? "total_line" : "handicap_line"];
    if (!Number.isFinite(line) || !Number.isFinite(recordedLine) || Math.abs(line - recordedLine) > 0.001)
      return null;
    if (
      ![
        selected.win,
        selected.push,
        selected.lose,
        selected.expected_return,
        record.audit.validation_brier,
        record.audit.baseline_brier,
      ].every(Number.isFinite)
    )
      return null;
    const match = String(pick.pick || "").match(/([0-9]+(?:\.[0-9]+)?)/);
    if (!match) return null;
    const number = Number(match[1]);
    const desc = String(pick.pick);
    let expectedLine = number;
    if (pick.market === "handicap") {
      const home = pick.side === "home";
      const teamWord = home ? "主队" : "客队";
      const isHomeGiving = home ? desc.includes("主队（让") : desc.includes("客队（受让");
      if (!desc.includes(teamWord) || (!isHomeGiving && !desc.includes(home ? "主队（受让" : "客队（让")))
        return null;
      expectedLine = isHomeGiving ? -number : number;
    }
    if (Math.abs(line - expectedLine) > 0.001) return null;
    const q = record.quote || {};
    const samePrice =
      pick.market === "totals"
        ? Math.abs((q.over ?? NaN) - quote.water[0]) < 0.001 &&
          Math.abs((q.under ?? NaN) - quote.water[1]) < 0.001
        : Math.abs((q.handicap_home ?? NaN) - quote.water[0]) < 0.001 &&
          Math.abs((q.handicap_away ?? NaN) - quote.water[1]) < 0.001;
    if (!samePrice) return null;
    return {
      method: record.audit.method || "Penaltyblog Dixon-Coles",
      version: record.audit.version,
      validated: record.audit.validated === true,
      samples: record.audit.validation_matches,
      brier: record.audit.validation_brier,
      baseline: record.audit.baseline_brier,
      win: selected.win,
      push: selected.push,
      lose: selected.lose,
      expected_return: selected.expected_return,
      expected_home_goals: record.forecast?.expected_home_goals,
      expected_away_goals: record.forecast?.expected_away_goals,
    };
  }

  function choose(data, now = Date.now()) {
    const candidates = [],
      entries = new Map(),
      games = new Map(),
      forecasts = new Map(list(data.market_model?.records).map((x) => [x.fixture_key, x]));
    let next = Infinity;
    const due = (t) => {
      if (t > now && t < next) next = t;
    };
    const joints = new Map(list(data.joint?.matches).map((m) => [m.fixture_key, m]));
    const live = new Set(
      [...list(data.live?.matches), ...list(data.inPlay)].map((m) => m.fixture_key).filter(Boolean),
    );
    const finalKeys = new Set(
      list(data.latest?.recommendations)
        .filter((m) => m?.result?.settled || m?.settled)
        .map((m) => m.fixture_key),
    );
    const valid = (m) =>
      m &&
      m.sport === "football" &&
      m.competition !== "nba" &&
      m.home &&
      m.away &&
      m.fixture_key &&
      !live.has(m.fixture_key) &&
      !finalKeys.has(m.fixture_key) &&
      !m.result?.settled &&
      !m.settled;
    for (const t of list(data.team_analysis?.teams)) {
      for (const m of list(t.matches)) if (valid(m) && !games.has(m.fixture_key)) games.set(m.fixture_key, m);
    }
    for (const m of games.values()) {
      for (const kind of ["handicap", "totals"]) {
        const p = m[kind];
        if (p && p.market === kind) entries.set(m.fixture_key + "|" + kind, { m, p, official: false });
      }
    }
    for (const r of list(data.latest?.recommendations)) {
      if (!valid(r) || r.confidence !== "strong") continue;
      const k = r.fixture_key + "|" + r.market;
      if (time(r.kickoff) <= now) continue;
      const old = entries.get(k);
      const recent = (x) => Math.max(0, ...list(x?.history).map((h) => time(h?.ts)));
      if (old && recent(old.p) > recent(r)) continue;
      entries.set(k, { m: r, p: r, official: true });
    }
    for (const { m, p, official } of entries.values()) {
      const ko = time(m.kickoff),
        pair = marketInfo(p);
      if (
        !pair ||
        ko <= now ||
        !["strong", "watch"].includes(p.confidence) ||
        typeof p.pick !== "string" ||
        !p.pick.trim() ||
        !Number.isFinite(p.score) ||
        p.score < 0 ||
        p.score > 100
      )
        continue;
      due(ko - 24 * hour);
      if (ko > now + 24 * hour) continue;
      const q = quote(p, pair, now);
      if (!q) continue;
      const j = joints.get(m.fixture_key);
      const sameTime = j && time(j.kickoff) === ko;
      const current = sameTime && time(j.expires_at) > now;
      const same =
        current &&
        j.market === p.market &&
        j.rule?.side === p.side &&
        (Number.isFinite(p.line) ? j.rule?.line === p.line : j.rule?.pick === p.pick);
      const agreed = same && j.status === "recommend" && j.pick;
      const fresh = now - q.at < 90 * 60000;
      const model = modelEstimate(forecasts.get(m.fixture_key), p, q, q.at);
      // Only the official feed may confer a strong rating. A stale or conflicting signal stays a preview.
      const strong = !!(official && fresh && ko - now <= 6 * hour && (!sameTime || agreed));
      const review = agreed
        ? "综合复核同向"
        : current && j.status === "pass"
          ? "综合复核观望"
          : current
            ? "综合复核待确认"
            : sameTime
              ? "综合复核已过期"
              : ko - now > 6 * hour
                ? "等待赛前复核"
                : "暂无综合复核";
      due(ko);
      due(ko - 6 * hour);
      due(q.at + 90 * 60000);
      due(q.at + 24 * hour);
      if (current) due(time(j.expires_at));
      candidates.push({
        fixture_key: m.fixture_key,
        competition: m.competition,
        competition_name: m.competition_name,
        sport: "football",
        home: m.home,
        away: m.away,
        kickoff: m.kickoff,
        ko,
        market: p.market,
        side: p.side,
        pick: p.pick,
        score: p.score,
        confidence: p.confidence,
        reasons: list(p.reasons).filter((x) => typeof x === "string"),
        strong,
        agreed: !!agreed,
        model,
        review,
        fresh,
        official,
        ...q,
      });
    }
    candidates.sort(
      (a, b) =>
        Number(b.strong) - Number(a.strong) ||
        Number(b.agreed) - Number(a.agreed) ||
        Number(!!b.model?.validated && b.model.expected_return > 0) -
          Number(!!a.model?.validated && a.model.expected_return > 0) ||
        Number(b.fresh) - Number(a.fresh) ||
        b.score - a.score ||
        a.ko - b.ko ||
        a.fixture_key.localeCompare(b.fixture_key),
    );
    return { leader: candidates[0] || null, next, count: new Set(candidates.map((x) => x.fixture_key)).size };
  }
  if (typeof module !== "undefined" && module.exports) module.exports = { choose };
  else root.DailyFootball = { choose };
})(globalThis);
