/* Direct read-only scores. Times are receipt times, never inferred event times. */
(function (root) {
  "use strict";
  const leagues = {
    epl: "eng.1",
    laliga: "esp.1",
    seriea: "ita.1",
    bundesliga: "ger.1",
    ligue1: "fra.1",
    ucl: "uefa.champions",
    europa_league: "uefa.europa",
    afc_cl: "afc.champions",
    intl_friendly: "fifa.friendly",
    primeira: "por.1",
    rpl: "rus.1",
    superlig: "tur.1",
    brasileirao: "bra.1",
    argentina: "arg.1",
    mls: "usa.1",
    greeksl: "gre.1",
    denmark: "den.1",
    sweden: "swe.1",
    championship: "eng.2",
    eredivisie: "ned.1",
    belgium: "bel.1",
    scotland: "sco.1",
    bundesliga2: "ger.2",
    ligue2: "fra.2",
    laliga2: "esp.2",
    nba: "nba",
  };
  const bySlug = new Map(Object.entries(leagues).map(([key, slug]) => [slug, key]));
  const discovery = "https://site.web.api.espn.com/apis/v2/scoreboard/header?sport=soccer";
  const nbaURL = "https://site.web.api.espn.com/apis/v2/scoreboard/header?sport=basketball&league=nba";
  const seconds = 1000,
    minute = 60000;
  const time = (s) => (typeof s === "string" ? Date.parse(/Z$|[+-]\d\d:\d\d$/.test(s) ? s : s + "Z") || 0 : 0);
  const array = (v) => (Array.isArray(v) ? v : []);
  const aliases = {
    internazionale: "intermilan",
    asroma: "roma",
    vfbstuttgart: "stuttgart",
    afcbournemouth: "bournemouth",
    brightonhovealbion: "brighton",
    athleticclub: "athleticbilbao",
    fcaugsburg: "augsburg",
    fccologne: "fckoln",
    hamburgsv: "hamburgersv",
    scfreiburg: "freiburg",
    "1fcunionberlin": "unionberlin",
    staderennais: "rennes",
    amedsfk: "阿美德",
    goztepe: "哥兹塔比",
    kasimpasa: "卡斯帕萨",
    fenerbahce: "费内巴切",
    galatasaray: "加拉塔萨雷",
  };
  function canon(s) {
    const key = String(s || "")
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .toLowerCase()
      .replace(/ı/g, "i")
      .replace(/[^a-z0-9\u3400-\u9fff]/g, "");
    return aliases[key] || key;
  }
  function same(a, b) {
    return (
      a.competition === b.competition &&
      canon(a.home) === canon(b.home) &&
      canon(a.away) === canon(b.away) &&
      Math.abs(time(a.kickoff) - time(b.kickoff)) <= 90 * minute
    );
  }
  function asScore(n) {
    return /^\d{1,3}$/.test(String(n)) ? Number(n) : null;
  }
  function periodLabel(status, ball) {
    const name = status.type?.name,
      clock = String(status.displayClock || "");
    if (name === "STATUS_HALFTIME") return "中场休息";
    if (name === "STATUS_END_PERIOD") return "节间休息";
    if (name === "STATUS_DELAYED") return "延迟";
    if (name === "STATUS_SUSPENDED") return "暂停";
    if (!ball) return clock || status.type?.shortDetail || "进行中";
    const period = Number(status.period);
    const label = period > 4 ? `加时 ${period - 4}` : period ? `第 ${period} 节` : "进行中";
    return [label, clock].filter(Boolean).join(" · ");
  }
  function parseEvent(event, competition, fixtures) {
    const game = event?.competitions?.[0] || event;
    const status = game?.status?.type ? game.status : event?.fullStatus || event?.status;
    const state = status?.type?.state;
    if (!["in", "post", "pre"].includes(state) || !event.id || !time(event.date)) return null;
    const sides = array(game.competitors);
    const home = sides.find((x) => x.homeAway === "home"),
      away = sides.find((x) => x.homeAway === "away");
    const name = (s) => s?.team?.displayName || s?.displayName || s?.team?.name || s?.name;
    if (!name(home) || !name(away)) return null;
    const row = {
      id: competition + ":" + event.id,
      competition,
      home: name(home),
      away: name(away),
      kickoff: event.date,
      home_goals: asScore(home.score),
      away_goals: asScore(away.score),
      state,
      phase: state === "post" ? "已完场" : periodLabel(status, competition === "nba"),
    };
    const ref = fixtures.find((m) => same(m, row));
    if (ref) Object.assign(row, { home: ref.home, away: ref.away, fixture_key: ref.fixture_key });
    return row;
  }
  function create({ fetcher, now = Date.now, notify }) {
    const states = new Map(),
      tracked = new Map(),
      entries = new Map();
    let current = {},
      fixtures = [],
      snapshot = [],
      snapshotTime = 0,
      enabled = false;
    const allowed = (k) => (k === "nba" ? current.basketball : current.football);
    function stateOf(key) {
      if (!states.has(key)) states.set(key, { ok: 0, start: 0, retry: 0, failures: 0, busy: null });
      return states.get(key);
    }
    function ingest(key, events, stamp, fromHeader = false) {
      const state = stateOf(key);
      const seen = new Set();
      let active = false,
        soon = false;
      for (const e of events) {
        const row = parseEvent(e, key, fixtures);
        if (!row) continue;
        const kickoff = time(row.kickoff);
        if (row.state === "pre") {
          if (kickoff - stamp < 30000 && kickoff >= stamp - 5 * minute) soon = true;
          continue;
        }
        if (row.state === "in" && stamp - kickoff > 6 * 60 * minute) continue;
        const prior = entries.get(row.id);
        if (row.state === "in") {
          active = true;
          seen.add(row.id);
        }
        if (fromHeader && (prior || (state.ok && stamp - state.ok < 12000))) continue;
        if (row.state === "post" && !prior && !snapshot.some((m) => same(m, row))) continue;
        if (prior?.state === "post") continue;
        if (row.home_goals === null || row.away_goals === null) continue;
        entries.set(row.id, {
          ...row,
          seen: stamp,
          changed:
            prior && (prior.home_goals !== row.home_goals || prior.away_goals !== row.away_goals)
              ? stamp
              : prior?.changed || 0,
        });
      }
      if (active || soon) tracked.set(key, stamp + 45000);
      if (!fromHeader) {
        state.active = active || soon;
        if (!active && !soon) tracked.delete(key);
        for (const [id, row] of entries)
          if (row.competition === key && row.state === "in" && !seen.has(id) && stamp - row.seen > 30000)
            entries.delete(id);
      }
    }
    function poll(key, period, force) {
      const s = stateOf(key),
        start = now();
      if (s.busy || s.retry > start || (!force && s.start && start - s.start < period - 32)) return;
      s.start = start;
      const controller = new AbortController();
      s.busy = controller;
      const timeout = setTimeout(() => controller.abort(), 6500);
      const url =
        key === "discover" ? discovery : key === "nba" ? nbaURL : discovery + "&league=" + leagues[key];
      (async () => {
        try {
          const r = await fetcher(url, {
            credentials: "omit",
            referrerPolicy: "no-referrer",
            cache: "no-store",
            signal: controller.signal,
          });
          if (!r.ok) {
            if (r.status === 429) s.retry = now() + 60000;
            throw Error("unavailable");
          }
          const doc = await r.json();
          if (s.busy !== controller) return;
          const stamp = now();
          if (key === "discover") {
            const sport = array(doc?.sports).find((x) => x.slug === "soccer");
            if (!Array.isArray(sport?.leagues)) throw Error("invalid scoreboard");
            for (const l of sport.leagues) {
              const k = bySlug.get(l.slug);
              if (k && k !== "nba" && Array.isArray(l.events)) ingest(k, l.events, stamp, true);
            }
          } else {
            const league = array(doc?.sports)
              .flatMap((sport) => array(sport?.leagues))
              .find((l) => l.slug === leagues[key]);
            if (!Array.isArray(league?.events)) throw Error("invalid league");
            ingest(key, league.events, stamp);
          }
          s.ok = stamp;
          s.failures = 0;
          s.retry = 0;
        } catch {
          if (s.busy !== controller) return;
          s.failures++;
          s.retry = Math.max(s.retry, now() + Math.min(30000, 1000 * 2 ** Math.min(5, s.failures)));
        } finally {
          clearTimeout(timeout);
          if (s.busy === controller) {
            s.busy = null;
            if (enabled) notify();
          }
        }
      })();
    }
    function pause() {
      enabled = false;
      for (const s of states.values())
        if (s.busy) {
          s.busy.abort();
          s.busy = null;
          s.start = 0;
        }
    }
    function update(input, force = false) {
      current = input;
      enabled = true;
      const stamp = now();
      snapshotTime = time(input.snapshot?.generated_at);
      snapshot = array(input.snapshot?.matches);
      fixtures = [...array(input.picks), ...array(input.schedule), ...snapshot];
      if (!input.football && !input.basketball) {
        pause();
        return;
      }
      for (const [id, row] of entries)
        if (stamp - row.seen > (row.state === "post" ? 2 * minute : 5 * minute)) entries.delete(id);
      if (input.football) poll("discover", 30000, force);
      const keys = new Set([...tracked].filter(([, until]) => until > stamp).map(([k]) => k));
      for (const m of fixtures) {
        const ko = time(m.kickoff),
          key = m.competition;
        if (
          Object.hasOwn(leagues, key) &&
          ko &&
          ko <= stamp + 15000 &&
          ko >= stamp - (key === "nba" ? 240 : 170) * minute
        )
          keys.add(key);
      }
      for (const row of entries.values()) if (row.state === "in") keys.add(row.competition);
      if (input.basketball) keys.add("nba");
      for (const key of keys) {
        if (!allowed(key)) continue;
        const s = stateOf(key);
        const near = fixtures.some(
          (m) => m.competition === key && Math.abs(time(m.kickoff) - stamp) < 3 * minute,
        );
        const fast =
          (s.active && stamp - s.start < 60000) ||
          tracked.get(key) > stamp ||
          near ||
          snapshot.some((m) => m.competition === key && stamp - snapshotTime < 2 * minute);
        poll(key, fast ? seconds : 15000, force);
      }
    }
    function read() {
      const stamp = now(),
        rows = [],
        stats = [];
      for (const [key, s] of states)
        if (allowed(key) && (key === "discover" || key === "nba" || stamp - s.start < 60000)) stats.push(s);
      for (const row of entries.values()) {
        if (!allowed(row.competition)) continue;
        const s = stateOf(row.competition);
        const old = stamp - row.seen > 12000 || s.failures > 0;
        rows.push({ ...row, source: "ESPN", old: row.state === "in" && old });
      }
      for (const m of snapshot) {
        if (!allowed(m.competition) || !snapshotTime || stamp - snapshotTime > 5 * minute) continue;
        if (rows.some((x) => same(m, x))) continue;
        if (stateOf(m.competition).ok > snapshotTime && stamp - snapshotTime > 2 * minute) continue;
        rows.push({
          ...m,
          id: m.fixture_key || [m.competition, m.home, m.away].join(":"),
          source: "看板快照",
          state: "in",
          seen: snapshotTime,
          old: stamp - snapshotTime > 15000,
          phase: "比分快照",
        });
      }
      return {
        rows: rows.sort(
          (a, b) =>
            (a.state === "post") - (b.state === "post") ||
            time(a.kickoff) - time(b.kickoff) ||
            String(a.id).localeCompare(String(b.id)),
        ),
        checked: Math.max(0, ...stats.map((s) => s.ok)),
        trouble: stats.some((s) => s.failures > 0),
        active: rows.some((row) => row.state === "in" && row.source === "ESPN" && !row.old),
      };
    }
    return { read, update, pause };
  }
  const api = { create, parseEvent, same };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.ScoreStream = api;
})(globalThis);
