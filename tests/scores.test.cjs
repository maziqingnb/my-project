const test = require("node:test");
const assert = require("node:assert/strict");
const { create, parseEvent } = require("../docs/scores.js");
const start = Date.parse("2026-12-18T17:31:00Z");
const kickoff = "2026-12-18T17:00:00Z";
const game = (state = "in", score = 1) => ({
  id: 9,
  date: kickoff,
  fullStatus: { type: { state, name: "STATUS_IN_PROGRESS" }, displayClock: "31'" },
  competitors: [
    { displayName: "Fenerbahce", homeAway: "away", score: "0" },
    { displayName: "Kasimpasa", homeAway: "home", score: String(score) },
  ],
});
const input = {
  football: true,
  basketball: false,
  schedule: [{ competition: "superlig", home: "卡斯帕萨", away: "费内巴切", kickoff, fixture_key: "tr" }],
};
const response = (events) => ({
  ok: true,
  json: async () => ({ sports: [{ slug: "soccer", leagues: [{ slug: "tur.1", events }] }] }),
});
const flush = () => new Promise((resolve) => setImmediate(resolve));
function setup(get) {
  let clock = start,
    count = 0;
  const feed = create({
    now: () => clock,
    notify: () => {},
    fetcher: async (url, o) => {
      assert.equal(o.credentials, "omit");
      return url.includes("league=") ? get(++count) : response([]);
    },
  });
  return {
    feed,
    count: () => count,
    async tick(sec, data = input) {
      clock = start + sec * 1000;
      feed.update(data);
      await flush();
      return feed.read();
    },
  };
}
test("goal, correction, HT, final score and expiry", async () => {
  const ht = game();
  ht.fullStatus.type.name = "STATUS_HALFTIME";
  const source = setup((i) => response([[game()], [game("in", 2)], [ht], [game("post", 1)]][i - 1] || []));
  const first = await source.tick(0);
  assert.equal(first.rows[0].fixture_key, "tr");
  assert.equal(first.rows[0].away_goals, 0);
  assert.equal((await source.tick(1)).rows[0].home_goals, 2);
  const next = await source.tick(2);
  assert.equal(next.rows[0].phase, "中场休息");
  assert.equal(next.rows[0].home_goals, 1);
  const last = await source.tick(3);
  assert.equal(last.rows[0].state, "post");
  assert.equal(last.active, false);
  assert.equal((await source.tick(124)).rows.length, 0);
});
test("no overlapping requests, paused request cannot replace fresh score", async () => {
  let resolve;
  const source = setup((i) => (i === 1 ? new Promise((r) => (resolve = r)) : response([game("in", 2)])));
  await source.tick(0);
  await source.tick(1);
  assert.equal(source.count(), 1);
  source.feed.pause();
  await source.tick(2);
  resolve(response([game("in", 0)]));
  await flush();
  assert.equal(source.feed.read().rows[0].home_goals, 2);
});
test("rate limit retains the previous score, indicates delay, and retries after cooldown", async () => {
  const source = setup((i) => (i === 2 ? { ok: false, status: 429 } : response([game()])));
  await source.tick(0);
  let delayed = await source.tick(1);
  assert.equal(delayed.trouble, true);
  assert.equal(delayed.rows[0].old, true);
  assert.equal(delayed.rows[0].home_goals, 1);
  await source.tick(10);
  assert.equal(source.count(), 2);
  assert.equal((await source.tick(62)).trouble, false);
});
test("stale snapshot excluded and missing scores not converted to zero", async () => {
  const s = setup(() => response([]));
  const row = { ...input.schedule[0], home_goals: 1, away_goals: 1 };
  const current = { ...input, snapshot: { generated_at: new Date(start).toISOString(), matches: [row] } };
  assert.equal((await s.tick(0, current)).rows.length, 1);
  assert.equal((await s.tick(301, current)).rows.length, 0);
  assert.equal(parseEvent(game("in", null), "superlig", []).home_goals, null);
});
test("discovery follows active leagues even when schedule snapshot removed the game", async () => {
  let now = start;
  const urls = [];
  const f = create({
    now: () => now,
    notify: () => {},
    fetcher: async (url) => {
      urls.push(url);
      return response([game()]);
    },
  });
  const both = { football: true, basketball: false };
  f.update(both);
  await flush();
  assert.equal(f.read().rows.length, 1);
  for (let i = 0; i < 3; i++) {
    now += 1000;
    f.update(both);
    await flush();
  }
  assert.equal(urls.filter((u) => u.includes("league=tur.1")).length, 3);
  assert.equal(f.read().rows.length, 1);
});
