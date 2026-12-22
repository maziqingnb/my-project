const { choose } = require("../docs/daily.js");
const assert = require("node:assert/strict"),
  test = require("node:test");
const noon = Date.parse("2026-12-22T04:00:00Z"),
  h = 3600000;
const match = (id, score, lead = 3, age = 0.5) => ({
  fixture_key: id,
  home: id,
  away: "Visitor",
  sport: "football",
  competition: "epl",
  kickoff: new Date(noon + lead * h).toISOString().slice(0, -1),
  totals: {
    market: "totals",
    side: "over",
    pick: "大球（3）",
    confidence: "watch",
    score,
    history: [{ ts: new Date(noon - age * h).toISOString(), over: 0.9, under: 0.93 }],
  },
});
const data = (...matches) => ({
  team_analysis: { teams: [{ matches }, { matches: matches.slice().reverse() }] },
});
const official = (m) => ({ ...m, ...m.totals, confidence: "strong", line: 3 });
test("a late Beijing night match can outrank a weaker one without changing its rating", () => {
  const a = match("early", 60),
    b = match("night", 67.6, 16);
  const d = data(a, b),
    before = JSON.stringify(d);
  const r = choose(d, noon);
  assert.equal(r.count, 2);
  assert.equal(r.leader.home, "night");
  assert.equal(r.leader.strong, false);
  assert.equal(r.leader.confidence, "watch");
  assert.equal(JSON.stringify(d), before);
});
test("strong beats score; stale data and a contrary verdict cannot be called strong", () => {
  let a = match("a", 65),
    b = match("b", 69);
  const d = data(a, b);
  d.latest = { recommendations: [official(a)] };
  assert.equal(choose(d, noon).leader.strong, true);
  d.joint = {
    matches: [
      { ...a, market: "totals", rule: a.totals, status: "pass", expires_at: new Date(noon + h).toISOString() },
    ],
  };
  assert(!choose(d, noon).leader.strong);
  delete d.joint;
  assert(!choose(d, noon + h).leader.strong);
});
test("nothing stays after kickoff, settlement, active score or missing two-sided prices", () => {
  const a = match("play", 67, 1);
  const bad = match("bad", 65);
  bad.totals.history[0].under = null;
  const d = data(bad, a, match("late", 68, 25), match("old", 66, 2, 24), {
    ...a,
    sport: "basketball",
    fixture_key: "nba",
  });
  assert.equal(choose(d, noon).count, 1);
  d.live = { matches: [a] };
  assert.equal(choose(d, noon).leader, null);
  delete d.live;
  d.latest = { recommendations: [{ ...official(a), result: { settled: true } }] };
  assert.equal(choose(d, noon).leader, null);
  delete d.latest;
  assert.equal(choose(data(a), noon + h).leader, null);
});
test("a fresh quote with an explicit joint agreement is correctly matched and expires on time", () => {
  const a = match("a", 74);
  const d = data(a);
  d.latest = { recommendations: [official(a)] };
  d.joint = {
    matches: [
      {
        ...a,
        market: "totals",
        rule: {...a.totals, line: 3},
        pick: a.totals.pick,
        status: "recommend",
        expires_at: new Date(noon + 60000).toISOString(),
      },
    ],
  };
  const r = choose(d, noon);
  assert.equal(r.next, noon + 60000);
  assert.equal(r.leader.agreed, true);
  assert.equal(r.leader.strong, true);
  const other = structuredClone(d);
  other.joint.matches[0].rule.line = 3.25;
  assert.equal(choose(other, noon).leader.agreed, false);
  assert.equal(choose(other, noon).leader.strong, false);
  delete other.joint.matches[0].rule.line;
  assert.equal(choose(other, noon).leader.strong, false);
  assert.equal(choose(d, noon + 60000).leader.strong, false);
});
test("a future or missing price and a pass rating never supply a pick", () => {
  const a = match("a", 67);
  a.totals.confidence = "pass";
  const b = match("b", 71, 8, -1);
  assert.equal(choose(data(a, b), noon).leader, null);
  assert.equal(choose({}, noon).leader, null);
});
