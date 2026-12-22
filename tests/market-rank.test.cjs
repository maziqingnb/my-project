const test = require("node:test"),
  assert = require("node:assert/strict");
const { choose } = require("../docs/daily.js");
const now = Date.parse("2026-12-22T04:00:00Z"),
  hour = 3600000;
function match(id, score, lead = 3, age = 0.5) {
  return {
    fixture_key: id,
    home: id,
    away: "Visitor",
    competition: "epl",
    competition_name: "联赛",
    sport: "football",
    kickoff: new Date(now + lead * hour).toISOString().slice(0, -1),
    totals: {
      market: "totals",
      side: "over",
      pick: "大球（3）",
      confidence: "watch",
      score,
      reasons: ["盘口不变"],
      history: [{ ts: new Date(now - age * hour).toISOString(), over: 0.9, under: 0.93 }],
    },
  };
}
function modelFor(m, quality, roi = 0.08) {
  const q = m.totals.history[0];
  return {
    fixture_key: m.fixture_key,
    quote_ts: q.ts,
    quote: { total_line: 3, over: q.over, under: q.under },
    forecast: { home: 0.5, draw: 0.25, away: 0.25 },
    totals: {
      line: 3,
      over: { win: 0.4, push: 0.2, lose: 0.4, price: q.over, expected_return: roi },
      under: { win: 0.4, push: 0.2, lose: 0.4, price: q.under, expected_return: -0.06 },
    },
    audit: {
      version: "1.14.0",
      validated: quality,
      validation_matches: 30,
      validation_brier: 0.3,
      baseline_brier: quality ? 0.32 : 0.27,
    },
  };
}
const feeds = (...matches) => ({
  latest: { recommendations: [] },
  team_analysis: { teams: [{ matches }] },
  joint: { matches: [] },
});
test("a late Beijing fixture stays eligible for the previous local date and scores never upgrade candidates", () => {
  const d = feeds(match("early", 60), match("overnight", 67, 16));
  const r = choose(d, now);
  assert.equal(r.count, 2);
  assert.equal(r.leader.home, "overnight");
  assert.equal(r.leader.strong, false);
  assert.equal(r.leader.confidence, "watch");
  assert.equal(d.team_analysis.teams[0].matches[1].totals.confidence, "watch");
});
test("original strong picks have priority over model-sorted candidates", () => {
  const a = match("watch", 79),
    b = match("strong", 61);
  b.totals.confidence = "strong";
  b.totals.score = 70;
  const d = feeds(a, b);
  d.latest.recommendations = [{ ...b, ...b.totals }];
  assert.equal(choose(d, now).leader.home, "strong");
  assert.equal(choose(d, now).leader.strong, true);
});
test("validated model edge improves daily rank but never changes grade", () => {
  const a = match("qualified", 62),
    b = match("higher score", 68);
  const d = feeds(a, b);
  d.market_model = { records: [modelFor(a, true, 0.08), modelFor(b, false, 0.3)] };
  const r = choose(d, now);
  assert.equal(r.leader.home, "qualified");
  assert.equal(r.leader.confidence, "watch");
  assert.equal(r.leader.model.validated, true);
  assert.equal(
    choose({ ...d, market_model: { records: [modelFor(a, false, 0.8), modelFor(b, false, 0.7)] } }, now).leader
      .home,
    "higher score",
  );
});
test("probability attaches only to an exactly matching odds timestamp, side and line", () => {
  const a = match("pick", 62),
    d = feeds(a);
  let mod = modelFor(a, true);
  d.market_model = { records: [mod] };
  assert(choose(d, now).leader.model);
  mod.quote.total_line = 3.25;
  assert.equal(choose(d, now).leader.model, null);
  mod = modelFor(a, true);
  mod.quote.over = 0.92;
  d.market_model.records = [mod];
  assert.equal(choose(d, now).leader.model, null);
  d.market_model.records = [modelFor(a, true)];
  d.market_model.records[0].quote_ts = new Date(now - 90e3).toISOString();
  assert.equal(choose(d, now).leader.model, null);
});
test("joint veto prevents a model uplift; settled, active and expired markets disappear", () => {
  const a = match("candidate", 68),
    d = feeds(a);
  d.market_model = { records: [modelFor(a, true)] };
  d.joint.matches = [
    {
      fixture_key: "candidate",
      kickoff: a.kickoff,
      expires_at: new Date(now + hour).toISOString(),
      market: "totals",
      rule: { side: "over", line: 3, pick: "大球（3）" },
      status: "pass",
    },
  ];
  assert.equal(choose(d, now).leader.strong, false);
  d.live = { matches: [a] };
  assert.equal(choose(d, now).leader, null);
  delete d.live;
  d.latest.recommendations = [{ fixture_key: "candidate", result: { settled: true } }];
  assert.equal(choose(d, now).leader, null);
});
