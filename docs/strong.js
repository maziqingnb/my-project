// A final selection is a verified joint verdict, not a raw model vote or a daily ranking.
(function (root) {
  "use strict";
  const TTL = 90 * 60000;
  const rows = (xs) => (Array.isArray(xs) ? xs : []);
  function time(s) {
    if (typeof s !== "string" || !s) return 0;
    return Date.parse(/Z$|[+-]\d\d:\d\d$/i.test(s) ? s : s + "Z") || 0;
  }
  function until(r) {
    return Math.min(time(r?.expires_at), time(r?.kickoff), time(r?.quote?.last_at) + TTL);
  }
  function pick(r, now) {
    const { rule, ai, quote: q, market } = r;
    const sides = market === "handicap" ? ["home", "away"] : market === "totals" ? ["over", "under"] : [];
    if (
      !r.fixture_key ||
      !r.home ||
      !r.away ||
      r.sport === "basketball" ||
      r.competition === "nba" ||
      String(r.fixture_key).startsWith("nba|") ||
      r.settled ||
      r.result?.settled ||
      r.status !== "recommend" ||
      r.extra_status !== "voted" ||
      !r.pick ||
      r.pick !== rule?.pick ||
      rule?.confidence !== "strong" ||
      ai?.confidence !== "strong" ||
      market !== rule.market ||
      market !== ai.market ||
      !sides.includes(rule.side) ||
      rule.side !== ai.side ||
      !Number.isFinite(rule.line) ||
      ai.line !== rule.line
    )
      return null;
    if (
      !q?.bookmaker ||
      !Array.isArray(q.last) ||
      q.last.length !== 3 ||
      !q.last.every(Number.isFinite) ||
      q.last[0] !== rule.line ||
      q.last[1] <= 0 ||
      q.last[2] <= 0 ||
      (market === "totals" && rule.line <= 0)
    )
      return null;
    const at = time(q.last_at),
      ko = time(r.kickoff);
    if (
      !at ||
      at > now ||
      ko - now > 6 * 3600000 ||
      until(r) <= now ||
      !time(q.first_at) ||
      time(q.first_at) >= at
    )
      return null;
    return { row: r, ko, expires: until(r), at, price: q.last[1 + sides.indexOf(rule.side)] };
  }
  function select(data, now = Date.now(), liveRows = []) {
    const live = new Set(
      [...rows(data.live?.matches), ...rows(liveRows)].map((m) => m?.fixture_key).filter(Boolean),
    );
    const latest = new Map(rows(data.latest?.recommendations).map((r) => [r.fixture_key, r]));
    const fixtures = new Map();
    for (const r of rows(data.joint?.matches)) {
      if (!r?.fixture_key || live.has(r.fixture_key)) continue;
      if (
        [...rows(data.live?.matches), ...rows(liveRows)].some(
          (m) =>
            m &&
            !m.fixture_key &&
            m.home === r.home &&
            m.away === r.away &&
            m.competition === r.fixture_key.split("|")[0],
        )
      )
        continue;
      // A contradictory duplicate should not leave the stronger-looking entry in the list.
      if (fixtures.has(r.fixture_key)) {
        fixtures.set(r.fixture_key, null);
        continue;
      }
      const item = pick(r, now);
      fixtures.set(r.fixture_key, item);
      if (!item) continue;
      const raw = latest.get(r.fixture_key);
      if (raw) {
        const [field, left, right] =
          r.market === "totals"
            ? ["total_line", "over", "under"]
            : ["handicap_line", "handicap_home", "handicap_away"];
        const current = rows(raw.history)
          .filter((h) => time(h?.ts) >= item.at && Number.isFinite(h[field]))
          .sort((a, b) => time(b.ts) - time(a.ts))[0];
        const changed =
          current &&
          ((current.line_type === "alternate" && r.quote.line_type !== "alternate") ||
            (current.bookmaker && current.bookmaker !== r.quote.bookmaker) ||
            current[field] !== r.rule.line ||
            current[left] !== r.quote.last[1] ||
            current[right] !== r.quote.last[2]);
        if (
          raw.settled ||
          raw.result?.settled ||
          time(raw.kickoff) !== item.ko ||
          changed ||
          raw.market !== r.market ||
          raw.side !== r.rule.side ||
          raw.line !== r.rule.line
        )
          fixtures.set(r.fixture_key, null);
      }
    }
    return [...fixtures.values()]
      .filter(Boolean)
      .sort((a, b) => a.ko - b.ko || a.row.fixture_key.localeCompare(b.row.fixture_key));
  }
  const api = { select, until };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.FinalFootball = api;
})(globalThis);
