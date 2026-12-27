const { test } = require("node:test");
const assert = require("node:assert/strict");
const { select } = require("../docs/strong.js");
const now = Date.parse("2026-12-27T09:10:00Z");
const at = (n) => new Date(now + n * 60000).toISOString();
function confirmed(key = "epl|a|b|2026-12-27", lead = 120) {
  const rule = { market: "totals", side: "over", line: 2.5, pick: "大球（2.5）", confidence: "strong" };
  return {
    fixture_key: key,
    home: "A",
    away: "B",
    kickoff: at(lead),
    market: "totals",
    status: "recommend",
    pick: rule.pick,
    rule,
    ai: { ...rule },
    extra_status: "voted",
    expires_at: at(75),
    quote: {
      bookmaker: "espn:100",
      first: [2.5, 0.88, 0.94],
      last: [2.5, 0.85, 0.97],
      first_at: at(-55),
      last_at: at(-15),
    },
  };
}
const feed = (...matches) => ({ joint: { matches }, latest: { recommendations: [] }, live: { matches: [] } });
test("only the final football verdict is eligible; no raw-only, daily or watch votes", () => {
  const r = confirmed();
  const d = feed();
  d.latest.recommendations.push({ ...r, confidence: "strong" });
  d.daily = { days: [{ first_strong: r }] };
  assert.deepEqual(select(d, now), []);
  for (const change of [
    { status: "pass" },
    { status: "watch" },
    { extra_status: "timeout" },
    { extra_status: "pass" },
    { ai: { ...r.ai, confidence: "watch" } },
    { rule: { ...r.rule, confidence: "watch" } },
    { sport: "basketball" },
    { fixture_key: "nba|a|b|2026-12-27" },
  ])
    assert.deepEqual(select(feed({ ...r, ...change }), now), []);
  assert.equal(select(feed(r), now)[0].price, 0.85);
});
test("inconsistent markets, line, incomplete quote, duplicate results and a revised quote are excluded", () => {
  const r = confirmed();
  for (const change of [
    { ai: { ...r.ai, line: 3 } },
    { ai: { ...r.ai, market: "handicap" } },
    { ai: { ...r.ai, side: "under" } },
    { quote: { ...r.quote, last: [3, 0.85, 0.97] } },
    { quote: { ...r.quote, last: [2.5, null, 0.97] } },
    { quote: { ...r.quote, first_at: r.quote.last_at } },
  ])
    assert.equal(select(feed({ ...r, ...change }), now).length, 0);
  assert.equal(select(feed(r, r), now).length, 0);
  const d = feed(r);
  d.latest.recommendations = [
    {
      ...r,
      ...r.rule,
      history: [{ ts: at(-3), bookmaker: "espn:100", total_line: 2.5, over: 0.85, under: 0.97 }],
    },
  ];
  assert.equal(select(d, now).length, 1);
  d.latest.recommendations[0].history[0].total_line = 3;
  assert.equal(select(d, now).length, 0);
});
test("expiry, active games, settled fixtures and the six-hour window apply regardless of grade", () => {
  const r = confirmed();
  for (const change of [
    { kickoff: at(0) },
    { kickoff: at(361) },
    { expires_at: at(-1) },
    { result: { settled: true } },
    { quote: { ...r.quote, first_at: at(-100), last_at: at(-90) } },
  ])
    assert.equal(select(feed({ ...r, ...change }), now).length, 0);
  assert.equal(select(feed(r), now + 75 * 60000).length, 0);
  const d = feed(r);
  assert.equal(select(d, now, [r]).length, 0);
  d.live.matches = [r];
  assert.equal(select(d, now).length, 0);
});
test("same list sorted by kickoff and the selected side receives the correct water", () => {
  const r = confirmed();
  const rule = { market: "handicap", side: "away", line: -1.5, confidence: "strong", pick: "客队（受让 1.5）" };
  const h = {
    ...confirmed("sco|x|y", 45),
    pick: rule.pick,
    market: "handicap",
    rule,
    ai: { ...rule },
    quote: { ...r.quote, last: [-1.5, 0.87, 1.04] },
  };
  const list = select(feed(r, h), now);
  assert.deepEqual(
    list.map((m) => m.price),
    [1.04, 0.85],
  );
});

test("a different market in the raw feed does not veto an explicitly verified market", () => {
  const r=confirmed(); const d=feed(r);
  d.latest.recommendations=[{...r, market:'handicap', side:'home', line:-1, history:[{ts:at(-3),bookmaker:'espn:100',handicap_line:-1,handicap_home:.85,handicap_away:.94}]}];
  assert.equal(select(d,now).length,1);
  d.latest.recommendations[0].history[0].total_line=3;
  assert.equal(select(d,now).length,0);
});
