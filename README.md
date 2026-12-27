# 足球水位分析系统

基于 **临场水位变动 + 历史战绩 + 过往比赛盘口** 的足球分析工具，自动同步赛程 / 阵容 / 赔率，
对 **五大联赛 + 欧冠/欧联/亚冠/国家队友谊赛 + 葡超/俄超/土超/巴甲/阿甲/MLS 等世界知名联赛 + NBA**
的 **亚盘（让球）** 和 **大小球**（NBA 为让分/总分）给出方向推荐，并**将杯赛数据与联赛数据分开计算**。
推荐只在**开赛前 6 小时**内上架、**开赛前 2 小时**内算「临场强推」。

> ⚠️ 本工具仅用于数据分析与学习，不构成任何投注建议。足球存在偶然性，**没有任何模型能保证盈利**，请理性对待、量力而行。

## 功能

| 功能 | 说明 |
|------|------|
| 赛程同步 | 自动拉取未来 7 天全部已配置联赛 + 杯赛赛程 |
| 联赛发现 | `python src/main.py leagues` 一键查出球探网任意联赛/杯赛 ID，方便植入新联赛 |
| 阵容抓取 | 临近开赛时抓取首发阵容与阵型 |
| 赔率监测 | 定时抓取亚盘 / 大小球赔率，积累**水位历史**（初盘 → 临场） |
| 皇冠盘抓取 | 内置 `CrownScraper` 适配器，可切换皇冠盘数据源，支持中文队名映射 |
| 微信推送 | 分析完成后自动推到**企业微信群机器人 / Server酱** |
| 推荐引擎 | 结合临场水位变动 + 历史战绩，输出亚盘 / 大小球方向与信心等级 |
| 同场去重 | 同一场比赛若同时有亚盘与大小球候选，只保留**推荐系数（概率）最高**的一条 |
| 赛果结算 | 自动匹配最终比分，判定「中 / 没中 / 走盘 / 半赢 / 半输」 |
| 命中率统计 | 看板展示整体 / 分盘口 / 分联赛的**累计命中率** |
| 杯赛 / 联赛分离 | 欧冠按杯赛口径、五大联赛按联赛口径**独立统计**近况与交手 |
| 看板 | GitHub Pages 展示推荐结果、推荐系数、赛果中没中与命中率 |

## 架构

```
win007/7m/ESPN（赛程/赔率/全季赛果）  the-odds-api（NBA 赔率）
        │                       │
        └──────┬────────────────┘
               ▼
      GitHub Actions 定时任务（每小时第 17 分钟）
               │  同步(并发) -> 存 SQLite -> 分析 -> 导出 JSON
               ▼
        data/app.db（SQLite） + data/（JSON，入库）  docs/reports/（推荐结果）
               │
               ▼
        GitHub Pages / Cloudflare Pages 看板（docs/index.html）
```

## 目录结构

```
├── config/config.yaml        # 联赛配置、盘口权重、阈值、数据源选择
├── src/
│   ├── adapters/             # 数据源适配器（the-odds-api / crown / API-Football / mock）
│   ├── sync/                 # 赛程、赔率、阵容同步
│   ├── analysis/             # 特征 + 推荐引擎
│   ├── output/               # 渲染 JSON / Markdown 报告
│   ├── notify/               # 微信推送（企业微信机器人 / Server酱）
│   ├── storage.py            # JSON 文件存储
│   ├── models.py             # 统一数据模型
│   └── main.py               # 命令行入口
├── samples/crown_sample.html # 皇冠盘样例页（离线验证抓取解析用）
├── docs/                     # GitHub Pages 看板
├── data/                     # 数据（由 Actions 提交回仓库）
└── .github/workflows/        # 定时任务 + CI
```

## 快速开始（本地）

完整分析环境使用 Python 3.12。

```bash
pip install -r requirements.txt

# 1) 演示模式：无需任何 key，用内置样例数据跑通全流程
python src/main.py analyze --demo
# 输出 data/reports/report.md 和 docs/reports/latest.json

# 2) 真实数据（免 key，默认球探网 win007）
python src/main.py sync --all
python src/main.py analyze
```

> 默认数据源是球探网（`sources.odds: win007`、`sources.fixtures: win007`），**无需任何 API key**。
> 也可切回 the-odds-api / API-Football（需 key，见下）。

## 获取 API Key（都是注册即用、有免费档）

1. **the-odds-api**（赔率/水位）https://the-odds-api.com
   - 免费档 500 次/月，提供 `spreads`（亚盘）和 `totals`（大小球）盘口。
2. **API-Football**（赛程/结果/阵容）https://www.api-sports.io
   - 免费档 100 次/天，提供赛程、结果、首发。

设置环境变量（本地）：

```bash
export THE_ODDS_API_KEY="你的key"
export API_FOOTBALL_KEY="你的key"
```

## 部署到 GitHub

1. 新建仓库，把本目录推上去（或直接 `gh repo create`）。
2. 在仓库 **Settings → Secrets and variables → Actions** 添加：
   - `THE_ODDS_API_KEY`
   - `API_FOOTBALL_KEY`
3. 推送后，`.github/workflows/analyze.yml` 计划在北京时间每小时第 17 分钟自动同步、完整分析并提交数据；
   没配 key 时会自动回退到演示数据，保证流程可用。
4. 在 **Settings → Pages** 里把 Source 设为 `main` 分支的 `/docs` 目录，即可访问看板。

## 看板部署与自定义域名

看板是纯静态的（`docs/index.html` + `docs/reports/*.json`），两种免费托管都支持 CDN + 自定义域名：

### 方式 A：GitHub Pages（最省事，已在用）

1. Settings → Pages → Source 设为 `main` 分支 `/docs` 目录（已在用）。
2. 在 Pages 的 **Custom domain** 填你买的域名（如 `odds.example.com`），按提示在域名商处加 DNS：CNAME 指向 `<用户名>.github.io`（子域名）或 A 记录指向 GitHub 的 4 个 IP（裸域）。
3. GitHub 自动签发 HTTPS，勾选 Enforce HTTPS。

### 方式 B：Cloudflare Pages（CDN 更快，推荐）

1. 注册 Cloudflare → Pages → 新建项目 → 连接本 GitHub 仓库。
2. 构建命令**留空**，构建输出目录填 `docs`。
3. 项目已带 `docs/_headers`（缓存规则），Pages 自动读取，CDN 按规则缓存报告 JSON。
4. 在「自定义域」填入你的域名，Cloudflare 自动配 DNS + HTTPS。

> 域名需自行购买（约 ¥50/年）。前端用「版本化缓存键」（秒级窗口）+ `_headers` 控制缓存：
> `live.json` 5s / `latest.json` 15s / 其余 300s，既让 CDN 共享缓存、又不失新鲜。
> GitHub Pages 会忽略 `_headers`（由 GitHub 自己的 10 分钟缓存兜底），换到 Cloudflare Pages 才生效。

## 实时比分和刷新频率

推荐看板、篮球和赛程页在前台时，浏览器每秒检查比分和开赛倒计时。足球使用 ESPN 已覆盖的联赛，篮球使用 NBA。足球赛事列表每 30 秒检查一次，已有赛程从开赛前 15 秒开始检查相应联赛。发现进行中比赛后，每个活跃联赛每秒最多一次请求，前一请求未结束时跳过。后台标签页暂停，返回前台后立即重查。

页面分别标出报告生成时间和获取比分的时间。比赛时钟取自比分源，源站缓存、采集和网络都可能带来延迟。请求失败时保留最近的比分并标出延迟，遇到限流时退避。波兰联赛、亚冠二级等未覆盖赛事仍依赖 `reports/live.json`，超过五分钟的快照不显示。网页只读取公开比分，不传递用户凭据。

前台每秒检查当前页面所需的 `latest.json`、`joint.json` 和 `live.json` 是否变化，赛程列表、历史与复盘仍按需缓存。GitHub Actions 负责生成和结算报告，页面刷新不会触发额外的 AI 调用。公开站点的浏览器比分不写入历史账本。

本地仍可运行 `python src/live_daemon.py --interval 1`，在 `http://127.0.0.1:8080` 查看本地看板。`--analyze-interval` 调整快速分析间隔，`--push` 可选，部署延迟取决于 GitHub Pages。

## 推荐逻辑（透明、可调）

**信号**（每场比较初盘 vs 临场快照）：

- 亚盘：盘口升/降（让球数变化）+ 主队水位降水/升水
- 大小球：盘口升/降 + 大球水位降水/升水

**历史**（近 5 场，**联赛/杯赛分开口径**）：

- 近期状态（胜率、得失球）、历史交手、主客场
- **过往比赛盘口**（新增）：历史交手里主/客队各自「打穿盘口」的次数（亚盘）
  与「大/小」次数（大小球），用于判断当前盘口相对历史是否偏深/偏浅。

**打分**：各信号按权重加权（见 `config/config.yaml` 的 `analysis.weights`），
合成 0–100 分，分数越远离 50 方向越明确：

| 分数 | 信心 |
|------|------|
| ≥ 70 | 强推 |
| ≥ 55 | 可关注 |
| < 55 | 观望（不输出） |

**同场二选一**：同一场比赛若亚盘、大小球都出了推荐，只保留分数（推荐系数）更高的那个，
保证每场比赛最多一条推荐。

**赛果结算与命中率**：每次分析会把推荐与最终比分比对（亚盘用让球线、大小球用总进球线，
1/4 盘口按亚洲盘拆两条腿结算），判定「中 / 没中 / 走盘 / 半赢 / 半输」。
看板只展示并统计**强推**（「可关注 / 观望」不进推荐面板、不参与命中率统计；「临场」仅作展示标签）。
命中率口径：**命中 = 中 + 半赢，已结算 = 中 + 半赢 + 半输 + 没中（走盘不计入）**。
历史推荐沉淀在 `data/reports/history.json`，赛果陆续到位后自动补结算、累计命中率。

**推荐时机（6h / 2h 两档）**：默认只保留**开赛前 6 小时内 + 已开赛（进行中）**的场次（更早的
场次不进看板/账本，由 `analysis.publish_hours: 6` 控制；进行中比赛继续留在看板直至结算），
**开赛前 2 小时**内标记「临场」标签（`analysis.prematch_hours: 2`）。完整分析计划每小时第 17 分钟运行，临场提醒任务计划每 30 分钟运行。

**每日复盘（结合当时盘口）**：`python src/main.py review --notify` 会把没中/半输的推荐
逐场复盘——还原**推荐当时的盘口（初盘→临场的盘口+水位）**，并结合最终比分给出
「相对盘口差几球、升盘陷阱、水位信号背离」等错误分析，见 `data/reports/review.md`。

## 皇冠 / 球探网抓取（已内置适配器）

皇冠盘没有公开稳定的官方零售站，通常经比分网、皇冠代理页或数据商 API 获取。内置两个抓取适配器，都实现 `OddsClient` 接口：

| 数据源 | 适配器 | 说明 | 启用 |
|--------|--------|------|------|
| 皇冠代理页 / 比分网 HTML | `crown_scraper.py` | 普通 HTML 表格 | `sources.odds: crown` |
| 球探网移动版 m.ewin007.com | `win007.py` | **已实测可用**，抓 `Schedule.htm`（服务端渲染） | `sources.odds: win007` |

**球探网（已实测）**：`https://m.ewin007.com/Schedule.htm?date=YYYY-MM-DD` 内嵌两个 JS 变量，
`scheduleDataStr` 每场含 `主水 / 让球盘口 / 客水 / 大小球盘口`。win007 联赛 ID：

| 联赛/杯赛 | win007_id |
|-----------|-----------|
| 英超 | 36 |
| 西甲 | 31 |
| 德甲 | 8 |
| 意甲 | 34 |
| 法甲 | 11 |
| 欧冠 | 103 |
| 欧联杯 | 113 |
| 亚冠精英 | 192 |
| 亚冠二级 | 350 |
| 国家队友谊赛 | 1366 |
| 葡超 | 23 |
| 俄超 | 10 |
| 土超 | 30 |
| 巴西甲 | 4 |
| 阿甲 | 2 |
| 美职联(MLS) | 21 |
| 希腊超 | 32 |
| 丹麦超 | 7 |
| 瑞典超 | 26 |
| 波兰超 | 6 |

> 想再加任意联赛/杯赛？直接跑 `python src/main.py leagues`（可带关键字，如
> `python src/main.py leagues 欧联`），把输出的 ID 填进 `config/config.yaml` 新增一条即可，
> 分析层零改动（数据源统一走适配器）。**杯赛/国际赛请在其比赛日查**，因为 `sclassDataStr` 只列当天有比赛的联赛。

**启用步骤：**

1. `config/config.yaml` 设 `sources.odds: win007`（地址已默认填好）。
2. 用 `team_name_map` 把球探网**中文队名**映射到 API-Football 英文队名，否则近况/交手按队名匹配不上。
   （当前只放了 6 个示例，实际要按你关注的联赛补齐 ~100 支球队。）
3. 若让球方向反了，改 `scrapers.win007.handicap_sign`（默认 `-1`，含义见注释）。

**已实现（免 key 全链路）**：

- 赔率：`Schedule.htm` 拿亚盘即时水位 + `Analy/Analysis/{id}.htm` 拿**大小球水位和初盘**，
  每场产出「初盘 vs 临场」两个快照，亚盘 + 大小球的水位变动都能算。
- 赛程/结果：`Schedule.htm?date=` 按过去日期拉完场比分（用于近况/交手）。

**已知限制（如实说明）：**

- 阵容需分析页另一部分数据，未接入（`fetch_lineup` 返回 None）；
- 队名中英混杂，需 `team_name_map` 映射；未映射时水位/盘口信号不受影响，仅近况/交手匹配不全；
- 欧冠的 win007 联赛 ID 待确认（欧冠比赛日抓一次即可，见下方排查命令）。

**离线试跑**：

```bash
WIN007_URL=samples/win007_sample.html python src/main.py sync --odds    # 球探网离线样例
```

**找欧冠 ID**（欧冠比赛日执行，把输出的 ID 填到 `config.yaml` 的 `ucl.win007_id`）：

```bash
python -c "
import requests, re
from datetime import datetime
html = requests.get(f'https://m.ewin007.com/Schedule.htm?date={datetime.now().strftime(\"%Y-%m-%d\")}', headers={'User-Agent':'Mozilla/5.0'}).text
sc = re.search(r'var sclassDataStr = \"(.*?)\";', html, re.S)
for seg in sc.group(1).split('!'):
    p = seg.split('^')
    if p and any(k in p[0] for k in ['欧冠','冠军','欧洲']):
        print(p[0], 'id=', p[1])
"

> ⚠️ 抓取类数据源需自行处理反爬、频率限制与站点改版维护，且可能违反目标站点服务条款；
> 更稳定合规的做法是接付费皇冠数据 API（接口同样套 `OddsClient`，分析层零改动）。

## 微信推送

> 微信**不开放"凭微信号给个人发消息"的接口**，所以不能直接按微信号推送。
> 要通过下面任一渠道拿到一个 key/地址，才能推到你自己的微信。

| 渠道 | 环境变量 | 获取方式 |
|------|----------|----------|
| **Server酱**（推荐，个人微信最快） | `SERVERCHAN_KEY` | 用微信扫码登录 https://sct.ftqq.com → 取 SendKey |
| 企业微信群机器人 | `WECOM_WEBHOOK` | 建群 → 添加群机器人 → 复制 webhook 地址 |

**Server酱 三步收到微信：**

1. 微信扫码登录 https://sct.ftqq.com，绑定你的微信；
2. 复制页面上的 `SendKey`（形如 `SCTxxxxxxxxxxxxx`）；
3. 把 key 设进环境变量 / GitHub Secrets：

```bash
export SERVERCHAN_KEY="SCTxxxxxxxxxxxxx"
python src/main.py analyze --demo
python src/main.py notify      # 报告就发到你微信了
```

GitHub Actions 已自动在分析后执行 `notify`，只需在仓库 Secrets 添加
`SERVERCHAN_KEY`（或 `WECOM_WEBHOOK`，二选一即可）。未配置时自动跳过，不影响流程。

看板还内置了**水位走势 sparkline**：每条推荐右侧会画出初盘→临场的水位变化线（亚盘画主/客队水位、大小球画大/小球水位）。

## NBA（篮球）

已接入 NBA，复用同一套「水位变动 + 过往盘口 + 让分/总分」分析框架，但**数据源与结算口径独立**：

| 部分 | 数据源 | 说明 |
|------|--------|------|
| 让分/总分赔率 | the-odds-api（`basketball_nba` 的 spreads/totals） | 需 `THE_ODDS_API_KEY` |
| 赛程/结果 | 球探网篮球 `bdata.7m.com.cn/basketball_match_data/3/big/match_list.js` | 免 key，整季每节比分 |
| 队名对齐 | `team_name_map` 里 30 队（球探网繁体 → the-odds-api 英文） | 已内置 |

要点：

- 篮球让分/总分盘口**没有 0.25/0.75 亚洲盘**，多为 0.5/整数，结算走「中/没中/走盘」（整数让分打平即走盘）；
  现有结算器按盘口数值自然处理，无需拆腿。
- NBA 赛程由赔率侧（the-odds-api）给出，球探网篮球只补**结果**（近况/交手/结算用）。
- 未配 `THE_ODDS_API_KEY` 时，NBA 只同步结果、不出赔率推荐（不报错、自动跳过）。

## 免责声明

本项目仅供学习与技术研究，不保证数据的实时性与准确性，不构成任何投注或投资建议。
博彩有风险，请遵守当地法律法规，理性参与。

### 综合推荐（原推荐 × AI 复核）

足球推荐页展示独立的「综合推荐」板块，数据来自 `docs/reports/joint.json`，由现有
`Analyze Matches` 流程的完整分析生成（每小时一次，或手动运行）。临场和比分工作流
不会把综合结论改成单边推荐；超过 90 分钟的最新水位快照不再显示为推荐。
两方都强推同一市场、方向和线位，且同一机构有完整的初始/最新双边水位，才会合成推荐；
无共识则观望，信号较弱只关注。不改原推荐、历史结算、命中率或微信提醒。
本仓库的第三路复核通过 New API（`api.ddaigpt.cn`）请求 `gpt-6.2-sol`，不替换原有模型。
`maziqingnb/my-project` 的 Actions Secret `OPENAI_API_KEY` 专用于这个网关，不要填写官方平台密钥。
本地或其他仓库只识别 `DDAIGPT_API_KEY`。不跟随重定向，不把令牌、请求头或原始响应写入报告。
每轮最多 15 场，每批最多 3 场；优先复核规则和已有模型均达标的同一市场与线位，并独立判断方向，没有候选时不调用。连接超时为 10 秒，读取超时上限为 180 秒。
网络超时、限流、部分上游故障最多重试两次；不重复发送已成功的批次。令牌、余额等错误直接停止，不自动重试。连续异常时限制整轮等待预算，避免长期阻塞其他任务。
未复核场次仅展示其他模型的分析，不升级为综合推荐。失败详情只记录预定义分类与计数，绝不展示原始服务器错误。
`joint.json` 中的 `reviewer` 区分已复核、主动观望、无候选及错误；模型名为所请求的网关模型标识。

### 小时任务补跑

`Analyze Matches` 保持每小时第 17 分钟的计划。比分、临场提醒或自检工作流在本仓库 main 分支定时成功结束时也可触发检查。正常调度有 8 分钟宽限期；检查在共享的数据提交锁中读取最新 `joint.json`，本时段已生成或距离上份报告不足 50 分钟则跳过同步、模型调用和通知。手动运行不受该限制。若 GitHub 同时延迟多个定时任务，报告仍可能晚于计划时间。看板显示实际生成时间。

### 每日强推榜

首页从未来 24 小时有双边报价、评级至少为可关注的足球赛事中选出第 1 名。时间按北京时间展示；跨午夜的夜场正常参与。球队报告按比赛去重，排除已开赛、已结算及报价超过 24 小时的比赛。开赛、快照过期或新数据到达时，页面重新选取。

优先级依次是达标强推、同向综合复核、报价时效、原始评分。只有在赛前 6 小时内，原推荐为强推、水位在 90 分钟内且没有相应复核否决时才标为达标强推。没有达标项时按原评级列出每日候选；无候选则提示等待数据。榜单不写回历史或修改通知分级。运行 `node --test tests/daily.test.cjs` 检查边界行为。

每次非演示的完整分析或临场分析结束时，使用 Node.js 运行同一个日榜选择器，在 `docs/reports/daily.json` 最多保留 30 个北京时间自然日的记录。每日首次入选和首场达标强推分别冻结，保存当次评分、水位及复核说明。对阵开赛后可从「历史复盘 → 历史记录」回看；不回填赛后判断，也不改原始通知和成绩统计。日榜测试：`node --test tests/daily*.cjs`。

### Penaltyblog 盘口对照

依赖固定为 `penaltyblog==1.14.0`，随现有分析环境安装。根据开赛前已知的同联赛赛果拟合 Dixon–Coles 进球模型，模型侧输出写入 `docs/reports/market_model.json`，不需要额外的赔率账号。页面只匹配时间、盘口和双边水位一致的估算。赢/走/输为投注份额上的结算占比（四分之一盘按两条线各半计算）；样本外 Brier 对比衡量留出赛果的胜平负概率质量，不代表盘口命中率或盈利。模型未优于联赛基准时不参与排序；无论模型结果如何，不修改强推评级或历史、通知。

### 足球分析工具历史对照

四个库的版本固定在 `requirements.txt` 中。完整分析会更新 `docs/reports/plugin_report.json`，可在「历史复盘 → 数据统计」查看。SoccerData 从 Football-Data 的赛季 CSV 读取五大联赛和葡超的历史赛果与欧赔；Shin 计算去水后的胜平负概率；Sports Betting 按比赛日期划分训练和验证数据，对比校准前后的 Brier 分数（越低越好）。只使用运行日前已完赛的比赛。历史对照不改变强推评级，数据源不可用时保留上一次报告。Penaltyblog 继续提供亚洲盘口对照。

### 新增联赛

已接入英冠、荷甲、比甲、苏超、德乙、法乙和西乙。ESPN 提供赛程、赛果和盘口，赔率仅在同一机构、同一条线的两侧报价齐全时进入分析。历史变化来自实际抓取的快照；只公布赛程的比赛可在球队分析中查询，等开盘后再进入推荐。原有赛前窗口和评分门槛保持不变。
