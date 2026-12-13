"""本地常驻实时守护进程 —— 实现「每秒更新」的实时比分 + 推荐。

为什么需要它：GitHub Actions 的定时任务最细只能 5 分钟，物理上做不到每秒更新；
GitHub Pages 也只是静态站，每次提交才刷新一次。真正「每秒更新」只能靠一台常开机器上的
常驻进程。本守护进程就干这件事，跑在你自己的 Windows 电脑上：

- 每秒（可配）用 ESPN 免费公开接口（免 key、秒级更新）轮询进行中比分，改动即写盘；
- 比分一变或每隔 N 秒重算推荐 + 实时结算（重跑 analyze 的「快速」路径，秒级完成）；
- 可选 `--push`：数据有变化时自动 git commit + push，把最新结果推到线上 GitHub Pages
  （线上仍受 Pages 部署延迟，做不到每秒，但本地看板是真·每秒）；
- 默认在本机起一个 HTTP 服务，把 docs/ 看板起在 http://127.0.0.1:8080 ，
  看板会自动每 2 秒拉一次 live.json，实现真正的每秒刷新。

用法：
  python src/live_daemon.py                     # 每秒轮询 + 本地服务 :8080
  python src/live_daemon.py --interval 1        # 真·每秒轮询（默认 2 秒）
  python src/live_daemon.py --analyze-interval 5  # 推荐/结算每 5 秒重算
  python src/live_daemon.py --push              # 变化时自动提交推送（更新线上 Pages）
  python src/live_daemon.py --no-serve          # 不起本地服务，只写文件
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from src import config as C
from src.main import make_clients, _client_of, do_analyze
from src.adapters.espn import EspnClient
from src.adapters.basketball_7m import Basketball7mClient
from src.storage import write_json


def _match_dict(f) -> dict:
    return {
        "fixture_key": f.key,
        "competition": f.competition,
        "home": f.home,
        "away": f.away,
        "kickoff": f.kickoff,
        "status": f.status,
        "home_goals": f.home_goals,
        "away_goals": f.away_goals,
    }


def poll_espn_live(cfg: dict, espn: EspnClient, max_workers: int = 8) -> list[dict]:
    """ESPN 实时比分：并发轮询全部足球联赛（秒级，免 key）。"""
    football = [c for c in cfg["competitions"]
                if getattr(c, "sport", "football") == "football"]

    def one(comp):
        try:
            return comp, espn.fetch_live(comp)
        except Exception:
            return comp, []

    out: list[dict] = []
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        for comp, live in ex.map(one, football):
            out.extend(_match_dict(f) for f in live)
    return out


def poll_slow_live(cfg: dict, fixtures_of, espn: EspnClient) -> list[dict]:
    """ESPN 覆盖不到的足球联赛（亚冠二级/波甲）走 win007 客户端 + NBA 走球探网篮球
    （免 key）。这些源更新较慢，按慢节奏轮询。win007 本机常被限流，失败静默跳过。"""
    out: list[dict] = []
    for comp in cfg["competitions"]:
        try:
            if getattr(comp, "sport", "football") == "basketball":
                # 篮球客户端有缓存，常驻进程里每次新建实例才能拿到最新比分
                sources = cfg.get("sources") or {}
                client = Basketball7mClient(sources.get("basketball_url", ""),
                                            cfg.get("team_name_map") or {})
                live = client.fetch_live(comp)
            else:
                if comp.key in espn.live_leagues:
                    continue                # ESPN 已覆盖，避免重复轮询
                live = fixtures_of(comp).fetch_live(comp)
            out.extend(_match_dict(f) for f in live)
        except Exception:
            continue
    return out


def _write_live(matches: list[dict]) -> dict:
    doc = {"generated_at": datetime.now(timezone.utc).isoformat(), "matches": matches}
    write_json(C.DATA_DIR / "live.json", doc)
    write_json(C.DOCS_REPORTS_DIR / "live.json", doc)
    return doc


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=str(C.ROOT), capture_output=True, text=True)


def git_push_once() -> bool:
    """把 data/ 与 docs/reports/ 的最新变化提交并推送到 origin/main。有冲突以本地新数据为准。"""
    if _git("diff", "--cached", "--quiet").returncode == 0 and \
       _git("diff", "--quiet", "data/", "docs/reports/").returncode == 0:
        return False
    _git("add", "data/", "docs/reports/")
    if _git("diff", "--cached", "--quiet").returncode == 0:
        return False
    _git("commit", "-m", "data: live daemon refresh [skip ci]")
    for _ in range(5):
        _git("fetch", "origin", "main")
        if _git("rebase", "-X", "theirs", "origin/main").returncode == 0 and \
           _git("push", "origin", "main").returncode == 0:
            return True
        _git("rebase", "--abort")
        time.sleep(6)
    return False


def _serve(port: int) -> None:
    handler = partial(SimpleHTTPRequestHandler, directory=str(C.ROOT / "docs"))
    httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
    print(f"[服务] 看板已起在 http://127.0.0.1:{port} （浏览器打开即可，自动每 2 秒刷新）")
    httpd.serve_forever()


def main() -> None:
    ap = argparse.ArgumentParser(description="本地常驻实时守护进程（每秒更新）")
    ap.add_argument("--interval", type=float, default=2.0, help="实时比分轮询间隔秒数（默认 2，可设 1 真·每秒）")
    ap.add_argument("--analyze-interval", type=float, default=20.0, help="推荐/结算重算间隔秒数（默认 20；比分一变会立即重算）")
    ap.add_argument("--settle-interval", type=float, default=60.0, help="拉取刚完场赛果并结算的间隔秒数（默认 60）")
    ap.add_argument("--slow-interval", type=float, default=30.0, help="NBA/非 ESPN 联赛比分轮询间隔秒数（默认 30）")
    ap.add_argument("--full-interval", type=float, default=300.0, help="重算每日复盘/主动分析的间隔秒数（默认 300）")
    ap.add_argument("--push-interval", type=float, default=30.0, help="--push 时两次提交的最小间隔秒数（默认 30）")
    ap.add_argument("--push", action="store_true", help="数据变化时自动 git commit + push 到线上 Pages")
    ap.add_argument("--no-serve", action="store_true", help="不起本地 HTTP 服务")
    ap.add_argument("--port", type=int, default=8080, help="本地服务端口（默认 8080）")
    args = ap.parse_args()

    cfg = C.load_config()
    espn = EspnClient()
    clients = make_clients(cfg, False)
    fixtures_of = _client_of(clients, "fixtures")

    if not args.no_serve:
        threading.Thread(target=_serve, args=(args.port,), daemon=True).start()

    print(f"[守护] 实时比分每 {args.interval}s 轮询、推荐/结算每 {args.analyze_interval}s 重算；Ctrl+C 退出")
    slow_cache: list[dict] = []
    last_slow = last_settle = last_full = last_push = last_analyze = 0.0
    last_live: list[dict] | None = None

    while True:
        t0 = time.time()
        now = t0
        changed = False

        # 1) 实时比分（ESPN 秒级）
        try:
            fast = poll_espn_live(cfg, espn)
        except Exception as exc:
            print(f"[实时] ESPN 轮询失败：{exc}")
            fast = []
        # 2) 慢源（NBA / 非 ESPN 联赛）按慢节奏补进
        if now - last_slow >= args.slow_interval:
            try:
                slow_cache = poll_slow_live(cfg, fixtures_of, espn)
            except Exception as exc:
                print(f"[实时·慢源] 跳过：{exc}")
            last_slow = now

        matches = fast + slow_cache
        if last_live != matches:
            changed = True
            last_live = matches
            try:
                _write_live(matches)
            except Exception as exc:
                print(f"[写盘] live.json 失败：{exc}")

        # 3) 推荐 + 结算：比分一变立即重算；否则按 analyze-interval 兜底
        if changed or now - last_analyze >= args.analyze_interval:
            try:
                do_analyze(cfg, fast=True)
            except Exception as exc:
                print(f"[分析] 快速重算失败：{exc}")
            last_analyze = now

        # 4) 定期拉刚完场赛果并入结算（ESPN 完场后从 live 消失，需主动补结果）
        if now - last_settle >= args.settle_interval:
            try:
                from src.sync import schedules
                schedules.sync_recent_results(cfg, fixtures_of, days_back=1, espn=espn)
                do_analyze(cfg, fast=True)
            except Exception as exc:
                print(f"[结算] 失败：{exc}")
            last_settle = now

        # 5) 定期重算每日复盘 + 主动分析（重，慢节奏）
        if now - last_full >= args.full_interval:
            try:
                do_analyze(cfg, fast=False)
            except Exception as exc:
                print(f"[复盘] 失败：{exc}")
            last_full = now

        # 6) 可选：自动提交推送（更新线上 Pages）
        if args.push and changed and now - last_push >= args.push_interval:
            try:
                if git_push_once():
                    print(f"[推送] 已提交并推送（{datetime.now(timezone.utc).isoformat()}）")
            except Exception as exc:
                print(f"[推送] 失败：{exc}")
            last_push = now

        elapsed = time.time() - t0
        time.sleep(max(args.interval - elapsed, 0.05))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[守护] 已停止")
