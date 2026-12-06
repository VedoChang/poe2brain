<div align="center">

<img src="docs/assets/hero-banner.svg" alt="poe2brain — 流放之路 2 (0.5.5) AI 智能引擎" width="100%" />

<br/>

[![CI (Windows + macOS)](https://img.shields.io/github/actions/workflow/status/lifan-builds/poe2brain/ci.yml?branch=main&style=flat-square&label=CI%20Windows%20%2B%20macOS)](https://github.com/lifan-builds/poe2brain/actions/workflows/ci.yml)
[![准确率基准](https://img.shields.io/badge/PoE2Bench%200.5.5-27.3%25%20%E2%86%92%20100%25-22c55e?style=flat-square)](#准确率实测接入-poe2brain-前后对比)
[![版本](https://img.shields.io/badge/流放之路2-0.5.5%20禁忌秘仪-d4a24c?style=flat-square)](https://github.com/lifan-builds/poe2brain)
[![工具数](https://img.shields.io/badge/MCP%20%2B%20CLI-61%20个全功能工具-38bdf8?style=flat-square)](#完整工具与命令速查)
[![平台](https://img.shields.io/badge/支持系统-Windows%20%7C%20macOS%20%7C%20Linux-64748b?style=flat-square)](#windows--macos-3-分钟上手)
[![免费开源](https://img.shields.io/badge/协议-GPL--3.0--only%20完全免费开源-e11d48?style=flat-square)](LICENSE)

<h3>
  给 Claude Code、Cursor、Antigravity、Codex、Cherry Studio 装上<br/>
  真正的《流放之路 2》(<code>0.5.5</code>) 本地 PoB2 与市集大脑 —— 拒绝 AI 幻觉，绝不碰 <code>POESESSID</code>。
</h3>

<p>
  <a href="README.md">English</a> ·
  <a href="README_ZH.md"><strong>简体中文</strong></a> ·
  <a href="README_ZH-Hant-TW.md">繁體中文（台灣）</a> ·
  <a href="docs/zh/CN_FREE_SETUP.md"><strong>国内免代理一键装 &amp; 零 JSON 接入</strong></a> ·
  <a href="https://cn.poe2brain.clifan.com/windows.html"><strong>Windows 中文安装教程（国内站）</strong></a> ·
  <a href="docs/zh/AGENT_SETUP.md"><strong>AI 客户端接入 &amp; 提示词</strong></a> ·
  <a href="docs/zh/PLAYBOOKS.md"><strong>六大实战工作流手册</strong></a>
</p>

</div>

> **灵感致谢：** 特别感谢 UP 主 **[流放降临-某雷](https://space.bilibili.com/2132384)** 与他的流放 1 开源项目 [`exilemoulei/pob4agents`](https://github.com/exilemoulei/pob4agents) 把「PoE 接 AI 助手」这条路趟了出来！`poe2brain` 是受其启发、专为 **《流放之路 2》（`Patch 0.5.5`）** 从零独立编写的姊妹引擎；玩一代的兄弟强烈推荐去支持雷哥的 [`pob4agents`](https://github.com/exilemoulei/pob4agents)！

---

## 为什么做 `poe2brain`？（告别 AI 拿流放 1 规则胡说八道）

直接拿通用大模型问《流放之路 2》配装、做装或市集捡漏，90% 会翻车：AI 会用流放 1 的老黄历告诉你「75% 格挡上限」「改造石洗词缀」「用工艺台」「用 0.4 就删掉的同质化预兆」，甚至把 PoB 战神勾选的虚高面板当成真实伤害。

**`poe2brain`** 是一套 **完全免费开源、跨平台（Windows 零编译）** 的 PoE2 专属智能引擎：同一套核心同时提供 **命令行 (`poe2`)** 与 **MCP Server (`poe2brain-mcp`，61 个 1:1 工具)**，把本地后台真跑的 **Path of Building 2**、Patch `0.5.5` 离线真值数据库、实时市集按 PoB2 权重找提升、做装期望求解器和防崩过滤器工坊直接交给你的 AI 助手。

| 玩家 / AI 常见痛点 | 直接问普通 AI / 手工查表 | 用 `poe2brain` (`Patch 0.5.5`) |
| :--- | :--- | :--- |
| **拿流放 1 规则套流放 2** | 瞎编 75% 格挡、工艺台、已删除通货 | **离线 SQLite + FTS5 真值库**：769 条官方弹窗、54 条防幻觉铁律、23 升华，**支持中文直接搜** |
| **抄到「PoB 战神」水货 BD** | 只看勾满药剂/满感电的虚假面板 | **本地后台真跑 PoB2**：一键**去水审计 (`pob audit`)**（含怒火锤炼/召唤契约等条件辅助与虚高攻速预警）+ 前 5 项配装瓶颈 |
| **想找冷门高伤高速黑马 BD** | 榜一全是天价镜子装或烂大街 Meta | **每日自动去水更新的实时 BD 索引**（GitHub Actions 滚动发布 + 本地 SQLite 缓存）：一句 `--preset sleeper` 1 秒算出真实 DPS × 移速 × 稀有度黑马榜 |
| **市集挑装备全靠眼看拍脑袋** | 看不出哪把底子打满品质符文后提升最大 | 按你当前 **PoB2 真实边际权重** 搜市集，自动模拟补满 **20% 品质 + 符文** 再按真实 DPS/EHP 性价比排序 |
| **做装靠感觉容易血本无归** | 不懂 0.5.5 阶梯通货等级下限与词池互斥 | **精确条件词池 MDP + 蒙特卡洛 (`p50`/`p80`/`p95`)**，直接算出「自己做 vs 市集买」谁更赚 |
| **过滤器漏底材或进游戏直接报错** | `MapTier` / `Expert` 基底写错崩溃，或漏掉 82 物等/超凡工艺底材 | **7 类崩溃自校验编译器 + NeverSink 自动修复**：实时物价分层、绑定 PoB2 抓 82 物等/超凡底材、中英文语音播报 |
| **担心封号 / Windows 装不上** | 要抠 `POESESSID` Cookie，或在 Windows 折腾 C 编译器 | **零 `POESESSID`、零读内存、零自动交易**（支持本地 PoB2 导入与官方 GGG OAuth 2.1）；**Windows 零编译开箱即用** |

---

## 准确率实测：接入 `poe2brain` 前后对比

我们构建了开源可复现的 **22 题 / 75 项核验** 离线基准测试 **[`PoE2Bench-0.5.5`](benchmarks/README.md)**，覆盖全部六大模块（0.5.5 核心机制、中英文升华与国服剪贴板、做装条件词池精算、异界与 50 字符引路石正则、无头 PoB2 去水/合法 6 连换辅助/HC 审计/符文配平/假设沙盒、过滤器崩溃校验）。两组测试使用**完全相同的旗舰模型（`gpt-6.2-astra`）**、均关闭联网搜索，并向无工具基线组完整提供解码后的明文 PoB2 `.xml`、`.filter` 与剪贴板样本文件：

| 评测指标（同模型 `gpt-6.2-astra`，零联网搜索） | 未接入 `poe2brain` | 接入 `poe2brain` | 提升幅度 |
| :--- | :---: | :---: | :---: |
| **整题完全通过率（Exact Pass）** | 6 / 22 (`27.3%`) | **22 / 22 (`100.0%`)** | **+72.7 pp（提升 `3.7×`）** |
| **分项事实准确率（Sub-Checks）** | 38 / 75 (`50.7%`) | **75 / 75 (`100.0%`)** | **+49.3 pp** |
| **流放 1 / 旧版本幻觉率** | 4 / 22 (`18.2%`) | **0 / 22 (`0.0%`)** | **幻觉清零** |

### 典型实测题目对比（未接入 vs 接入 `poe2brain`）

| 题号 | 真实玩家问题（Patch `0.5.5`） | 未接入 `poe2brain` | 接入 `poe2brain` |
| :--- | :--- | :--- | :--- |
| **Q02** | 被动格挡基础上限、`Glancing Blows`（扫荡打击）效果，以及敏捷装偏斜（Deflection）减伤比例与上限？ | ❌ 幻觉出流放 1 的 `75%` 格挡上限与旧规则 | ✅ **`50%` 格挡上限**、**闪避不幸 / 偏斜幸运**、偏斜 **`40%` 减伤 / `95%` 上限** |
| **Q09** | `82` 物等稀有 `Warmonger Bow` 裸点高阶崇高 vs 完美崇高出 T1 `% 物理伤害`（权重 25）的精确概率与期望次数？ | ❌ 无法计算 0.5.5 词池总权重，只能给符号公式 | ✅ **精确词池精算：**高阶 `40,482`（`0.0618%`，`1,619.3` 次）vs 完美 `24,782`（`0.1009%`，`991.3` 次，`1.634×`） |
| **Q10** | `0/2/4/6` 词缀引路石复活次数、碑牌放哪、0.5 三位异界大师叫什么，以及 0.5.5 `Sacred Blooms` 生成什么？ | ❌ 把 0 词缀复活误说成 `6` 次，且答不出三位异界大师与 Sacred Blooms | ✅ **`5/4/2/0` 次复活**、碑牌直插地图仪、**`Jado / Hilda / Doryani`**（同启 1 位）、生成**翠绿荒林 / 灵体** |
| **Q12** | 为 CI 能量护盾 BD 编译一条 `<=50` 字符的 PoE2 仓库排除正则（避开全部 6 条致命词缀） | ❌ 把 `!` 写进引号内（`"!m player r\|..."`），游戏内失效 | ✅ **`!"buil\|ever\|of l\|pene\|weak\|player r"`**（**36 字符**，6/6 致命词缀 `0` 漏报、`0` 误伤） |
| **Q17** | 针对已插满 5/5 辅助的亚马逊冰箭 BD，在**去水攻坚配置**下找出最弱辅助并给出合法 6 连最优替换 + 验证智力需求 | ❌ 无法算出最弱辅助、合法替换 DPS 或重算后的智力需求 | ✅ 自动替换最弱 #4 **`Stoicism II`** → **`Hit and Run`**（`121,674 → 170,344`，**`+40.0%`**）；#2 `Elemental Focus`（`+23.98%`，满足属性需求） |
| **Q19** | 跑离线符文/魂核配平：保留锁孔镶嵌物（Socket-bound），计算补混沌抗所需魂核数与真实换符文后的净 DPS/EHP 变化 | ❌ 套用过时的 `+7%` 塔卡蒂数值（浪费 7 颗而非 3 颗），算不出真实换装净变化 | ✅ 自动锁住 **`Kolr's Hunt`**（`11/12` 可覆盖孔），**3 颗 `Soul Core of Tacati`**（`21% → 60%` 混抗），实测净变化 **`-43,108 DPS / +2,017 EHP`**，离线成本 `null` |
| **Q22** | `what-if` 仅关掉 `multiplierRage=0` 的精确掉伤比例 + 严格离线四倍仓分拣（`--no-live-trade`） | ❌ 心算硬除 `1.30`（算成 `-23.1%`，因漏算狂战/怒气效果误差近 9.5 个百分点） | ✅ 精确算出 **`237,993 → 160,418 (-32.6%)`**；离线分拣：`82` 级白法杖 `3P/3S` 空词缀，低Roll 戒指归入 `salvage_or_vendor` |

> 完整 22 题明细、分模块通过率、原始对话存档（[`benchmarks/results/codex_0_5_5.json`](benchmarks/results/codex_0_5_5.json)）与一键复现命令详见 **[`benchmarks/README.md`](benchmarks/README.md)**：
> ```bash
> uv run python benchmarks/run_benchmark.py score benchmarks/results/codex_0_5_5.json
> ```
>
> **多模型智能体实战执行基准（`PoE-Bench`）：** 除单轮问答外，我们还开源了独立的 Terminal-Bench 风格多步执行评测 **[`lifan-builds/poe-bench`](https://github.com/lifan-builds/poe-bench)**（[在线排行榜](https://poe2brain.clifan.com/bench/)），包含 **22 个 100% 离线确定性任务**（横跨 **Gemini 4、Claude 5.5、GPT-6** 三大家族、累计 `506` 次实测）。未接入 `poe2brain` 时三大家族旗舰均 **`0/30（0.0%）`**，接入后全部可达成 **`100%`**（实测工具增益 **`+83–100 pp`**）。

---

## 实测效果一览

### 1. 一句话挖出「冷门 + 高真实伤害 + 高移速」黑马 BD

```bash
uv run poe2 ninja search --preset sleeper --limit 5
```

```text
     poe.ninja Builds — Forbidden Rites (matched 59/345 | preset=sleeper | sort=sleeper)
┏━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━┳━━━━━┳━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━┳━━━━━━━━┳━━━━━━━┓
┃ Character        ┃ Ascendancy         ┃  Lv ┃ Main Skill        ┃        DPS ┃    EHP ┃  Move ┃
┡━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━╇━━━━━╇━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━╇━━━━━━━━╇━━━━━━━┩
│ popyj            │ Pathfinder         │ 100 │ Ice Shot          │ 15,150,400 │ 29,631 │ 1.99x │
│ 一阿克一         │ Pathfinder         │  99 │ Ice Shot          │ 15,093,062 │ 23,467 │ 2.04x │
│ Noxious_Fu...    │ Acolyte of Chayula │ 100 │ Poisonburst Arrow │  5,652,710 │ 36,369 │ 1.71x │
│ EightChall...    │ Shaman             │ 100 │ Spark             │  7,113,825 │ 24,586 │ 1.98x │
│ 风枪锐眼         │ Pathfinder         │ 100 │ Ice Shot          │  3,979,867 │ 21,084 │ 2.17x │
└──────────────────┴────────────────────┴─────┴───────────────────┴────────────┴────────┴───────┘
```

### 2. 像和老玩家聊天一样直接问 AI（接入 MCP 后直接复制使用）

- **找黑马 BD：** *「帮我找当前赛季冷门、不要永恒时刻（Temporalis）、真实去水 DPS 高且移速快的 3 套黑马 BD，并找出它们前期最省钱的时光机过渡快照。」*
- **给自己的号体检：** *「导入我本地 PoB2 里最新保存的 BD，跑一次去水审计告诉我最大瓶颈是什么，再在 50 崇高以内按 PoB2 权重搜市集能买到的最大武器提升。」*
- **四倍仓一键分拣：** *「我把刚才刷图打的一堆装备 `Ctrl+C` 贴给你，按 5 崇高为界帮我分成立即秒卖、半成品值得做、赌鉴定揭秘、直接分解四堆。」*
- **做装前先算账：** *「我想做一把 82 级法杖要 T1 法伤 + 法术技能等级，帮我算期望成本和 p80 脸黑成本，对比市集直接买划算还是自己做划算。」*
- **防翻车刷图 + 智能语音过滤器：** *「根据我当前槽位 BD 生成一条 50 字符以内的防翻车异界引路石正则，再从 NeverSink 严格版派生一套暗黑金色、抓 82 物等/超凡底材、带中文大货语音播报的严格过滤器。」*

> 更多中文对话模板请见：[docs/zh/AGENT_SETUP.md](docs/zh/AGENT_SETUP.md)

---

## 核心架构（六大模块）

```mermaid
flowchart TB
    A["玩家 & AI 助手<br/>Claude Code · Cursor · Antigravity · Codex · Cherry Studio"]
    A -->|JSON 命令行| CLI["poe2 (CLI)"]
    A -->|MCP 协议| MCP["poe2brain-mcp (61 个 1:1 工具)"]
    CLI --> CORE["Python 3.12+ 强类型核心引擎"]
    MCP --> CORE

    CORE --> P1["1. 0.5.5 真值知识库<br/>中英文检索 · 23 升华<br/>50 字符引路石正则"]
    CORE --> P2["2. 无头 PoB2 引擎<br/>去水审计 · 词缀溯源<br/>辅助扫榜 · 范围珠宝 · 假设沙盒"]
    CORE --> P3["3. 实时经济 & 市集捡漏<br/>崇高本位 · PoB2 算真提升<br/>金币复利套利 · 四倍仓分拣"]
    CORE --> P4["4. 精确做装求解器<br/>条件词池 · 蒙特卡洛成本<br/>防砸词保护 · 赚钱做装榜"]
    CORE --> P5["5. poe.ninja 抄作业<br/>每日滚动去水索引 · 意图预设<br/>!反向排除 · 时光机过渡点"]
    CORE --> P6["6. 0.5.5 智能过滤器工坊<br/>实时物价 · PoB2/82物等/超凡底材<br/>中英文语音播报 · 7 类报错校验"]
```

---

## Windows / macOS 3 分钟上手

> **国内直连卡顿 / 没有付费 Claude？** 见 **[国内免代理一键装 &amp; Cherry Studio / Trae + DeepSeek 零 JSON 接入指南](docs/zh/CN_FREE_SETUP.md)**：自带阿里云/南京大学镜像脚本 `scripts/install_cn.ps1`、`poe2 setup-mcp --profile core`（精简 22 工具适配国产模型）、`poe2 doctor` 自检、`poe2 update --cn`（1.0 一键更新）与 `poe2 uninstall` 一键卸载。
>
> **不会命令行？最省心的方法（推荐）：** 直接把下面这句话发给你的 AI 编程/桌面客户端（**Claude Code / Cursor / Codex / Antigravity / Trae**），让 AI 全自动帮你装好：
>
> > *「请帮我克隆 `https://github.com/lifan-builds/poe2brain`，按照里面的 `docs/zh/QUICKSTART_WINDOWS.md` 帮我装好 `uv`、执行 `uv sync`、`uv run poe2 bootstrap pob2`，验证 `uv run poe2 version --json` 通过后帮我接好 MCP。」*
>
> 完整 Windows 保姆级避坑文档（含 **`Failed to spawn: poe2` 排查**、PowerShell 中文乱码、本地 PoB2 自动识别）：[docs/zh/QUICKSTART_WINDOWS.md](docs/zh/QUICKSTART_WINDOWS.md)
>
> **国内直连镜像：**
> - **本地安装：** [Windows 国内安装指南](docs/zh/CN_FREE_SETUP.md)。脚本优先通过 ghfast 镜像下载 GitHub 主仓。
> - **免安装轻量网页版：** [cn.poe2brain.clifan.com](https://cn.poe2brain.clifan.com/)（腾讯云 EdgeOne 节点）｜海外主站 [poe2brain.clifan.com](https://poe2brain.clifan.com/)；完整无头 PoB2、本地存档与 MCP 接入推荐使用下方本地安装。

### 第 1 步：安装 `uv`（极速 Python 环境管理器）

- **Windows (PowerShell):**
  ```powershell
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  ```
- **macOS / Linux:**
  ```bash
  curl -LsSf https://astral.sh/uv/install.sh | sh
  ```

### 第 2 步：下载并初始化 `poe2brain`

```bash
git clone https://github.com/lifan-builds/poe2brain.git
cd poe2brain
uv sync

# 初始化无头 PoB2 引擎
# • Windows：无需安装 Visual Studio / C 编译器！自动复用本地 PoB2 或拉取 MIT x64 lua51.dll
# • macOS / Linux：自动编译 LuaJIT 2.1 + luautf8
uv run poe2 init  # 选择 cn（国服）或 international（国际服）
uv run poe2 bootstrap pob2

# 检查一切就绪
uv run poe2 version --json
```

### 第 3 步：导入你的角色（开荒第 1 天即用，绝不碰 `POESESSID`）

- **方式 A：零登录读取本地 PoB2 存档（最推荐，开箱即用）**
  ```bash
  uv run poe2 pob import-local --list
  uv run poe2 pob import-local --slot main
  ```
- **国服角色：** 在 WeGame 一键分享角色后，直接运行 `uv run poe2 pob import-character "https://www.wegame.com.cn/helper/poe2/#/share/…" --slot main` 免中转导入（也兼容 PoE2DB 角色页或 PoB 码）。[国服导入步骤](docs/zh/CN_REALM.md)
- **方式 B：直接导入 `poe.ninja` / `poe2db` / `maxroll` / `pobb.in` 链接或 `eN...` 分享码**
  ```bash
  uv run poe2 ninja character "https://poe.ninja/poe2/builds/..." --load-pob --slot main
  uv run poe2 pob load "eN..." --slot main
  ```
- **方式 C（国际服，等待 GGG 1.0 审批）：官方 GGG OAuth 2.1 PKCE 登录**
  GGG 目前暂停了新的 OAuth 客户端审批（需等 PoE2 1.0），默认 `client_id` 会被拒（`invalid_client`）。请优先用方式 A / 方式 B / 国服 WeGame 分享链接；如果你已有 GGG 批准的自有 `client_id`，可通过 `POE2BRAIN_OAUTH_CLIENT_ID` 启用：
  ```bash
  POE2BRAIN_OAUTH_CLIENT_ID="你的已获批client_id" uv run poe2 auth login
  uv run poe2 pob import-character --list
  uv run poe2 pob import-character "你的角色名" --slot main
  ```

---

## 接入主流 AI 助手

仓库已自带主流 AI 客户端配置，详细图文步骤见 **[docs/zh/AGENT_SETUP.md](docs/zh/AGENT_SETUP.md)**：

- **Claude Code / Cursor：** 直接在项目目录打开（自动识别 [.mcp.json](.mcp.json)），或通过 Claude Code 原生插件市场清单 [.claude-plugin/marketplace.json](.claude-plugin/marketplace.json) / [.claude-plugin/plugin.json](.claude-plugin/plugin.json) 安装，也可全局粘贴下方配置。
- **Antigravity：** 内置插件清单 [plugin.json](plugin.json) 与技能说明 [.agents/skills/poe2brain/SKILL.md](.agents/skills/poe2brain/SKILL.md)。
- **后台自动更新（默认开启，零延迟）：** 通过包管理器（`uvx` / `uv tool` / `pipx` / 可写 `pip`）或压缩包安装的用户，CLI 与 MCP 每 12 小时后台静默检测并在独立子进程中自动拉取新版本（国服 `poe2 init cn` 自动走阿里云镜像，开发者的 `git` 仓库与 Homebrew 安装自动跳过），升级后首次启动自动同步已安装的 Skill/插件文件；如需关闭后台自动更新可设置环境变量 `DISABLE_AUTOUPDATER=1` 或 `POE2BRAIN_NO_AUTO_UPDATE=1`（完全关闭检测设 `POE2BRAIN_NO_UPDATE_CHECK=1`）。后台更新完成后重启或重开客户端 MCP 开关即可生效。
- **Cherry Studio / Cline / 通用 MCP 客户端：**

```json
{
  "mcpServers": {
    "poe2brain": {
      "command": "uv",
      "args": ["--directory", "C:/你的路径/poe2brain", "run", "poe2brain-mcp"]
    }
  }
}
```

---

## 常用玩法速查

> 六大模块的深入实战手册见：[docs/zh/PLAYBOOKS.md](docs/zh/PLAYBOOKS.md)

```bash
# 1. 中文查升华 / 机制 / 宝石（彻底告别 PoE1 幻觉）
uv run poe2 wiki ascendancy "风暴编织者"
uv run poe2 wiki mechanic "能量护盾"
uv run poe2 wiki gem "拉基亚塔的流光"

# 2. 一键挖冷门高伤高速黑马 BD，或用 ! 排除不想看的升华/传奇
uv run poe2 ninja search --preset sleeper --limit 5
uv run poe2 ninja search --ascendancy "!Gemling Legionnaire,!Deadeye" --unique "!Temporalis"

# 3. 去水审计（含瓶颈诊断）+ 10D 预算 Top 3 升级处方网页工坊 / 分享卡
uv run poe2 pob audit --slot main
uv run poe2 web --port 8765 --lang zh --open
uv run poe2 audit-card example:amazon --budget 10d --lang zh --out my_10d_card.html
uv run poe2 pob calc-breakdown EnergyShield --slot main
uv run poe2 pob supports --slot main --max-tier 2 --no-lineage
uv run poe2 pob radius-jewels --jewel "Controlled Metamorphosis" --slot main

# 4. 市集 50E 内按 PoB2 权重搜提升（自动模拟补满 20% 品质 + 高级符文再算真伤）
uv run poe2 trade upgrades --equip-slot "Weapon 1" --max-exalted 50 --slot main

# 国际服抽样手套和鞋子的即时买断挂单，在同一批装备里比较 25 和 100 崇高的配装
uv run poe2 trade plan --slot main --equip-slot Gloves --equip-slot Boots --budget 25 --budget 100 --json
# 国服或国际服均可传入自选装备与本服价格
uv run poe2 trade plan --slot main --offers offers.json --budget 25 --budget 100 --objective defence --json

# 5. 藏身处套利扫描（统一 --budget 支持 500 崇高或 5d 神圣）& 赚钱做装榜
uv run poe2 econ arbitrage --budget 5d --gold 50000
uv run poe2 craft profit --budget mid

# 6. 生成引路石正则，从 NeverSink 的半严格版派生个人过滤器
uv run poe2 wiki regex --slot main
uv run poe2 filter restyle semi_strict --base-only --out my_build.filter
# 已有过滤器可传本地 .filter 路径。以下示例在副本上调整配色
uv run poe2 filter restyle my_build.filter --base-only --look "暗黑金色" --out my_gold.filter
```

---

## 完整工具与命令速查

<details>
<summary><strong>点击展开：全部 61 个 MCP 工具与 CLI 命令一览</strong></summary>

| 模块 | 代表 MCP 工具 | 对应 CLI 命令 | 核心用途 |
| :--- | :--- | :--- | :--- |
| **选择区服与语言** | `poe2_init` | `poe2 init cn\|international`、`poe2 lang en\|zh-CN\|zh-TW` | 首次交互选择区服并持久化 `en`/`zh-CN`/`zh-TW` 输出语言，CLI 与 MCP 共用 |
| **状态** | `poe2_status` | `poe2 version --json` | 检查补丁 (`0.5.5`)、数据库、无头 PoB2 就绪度与版本更新提醒（升级执行 `uv run poe2 update --cn`，完成后在客户端重开一次 MCP 开关） |
| **知识库 (11)** | `poe2_search_knowledge`, `poe2_explain_mechanic`, `poe2_inspect_gem/base/unique/augment/ascendancy`, `poe2_meta_ladder`, `poe2_regex`, `poe2_tablet_plan`, `poe2_relic_plan` | `poe2 wiki search/mechanic/companion/gem/base/unique/augment/ascendancy/meta/regex/tablet/relic` | 中英文真值检索、23 升华、全服 Meta、通用装备/商店/引路石/碑牌/圣物/珠宝/宝石搜索正则（≤250 字符，支持词缀阶数与数值阈值）、丝克玛圣物 2D 精确拼盘 |
| **无头 PoB2 (23)** | `poe2_pob_load/export/stats/audit/ablate/compare/hc_audit/eval_item/stat_weights/suggest_nodes/optimize_runes/calc_breakdown/supports/radius_jewels/what_if/verify/import_local/import_character/fix_gaps/spirit/tree/undo/redo` | `poe2 pob load/export/stats/audit/ablate/compare/hc-audit/eval-item/weights/nodes/runes/calc-breakdown/supports/radius-jewels/what-if/verify/import-local/import-character/fix-gaps/spirit/tree/undo/redo/daemon` | 多槽位 LRU 热守护 PoB2 计算、30 步撤销/重做、去水体检、全量/逐词缀/两两协同消融、方向断言验证 (`verify`)、单部位符文筛选、抗性/属性零成本补齐、精魂 0/1 背包、天赋轮盘/剪枝/多目标斯坦纳树与动态双武器点数审计 |
| **经济搬砖 (5)** | `poe2_currency_price`, `poe2_market_scan`, `poe2_boss_ev`, `poe2_farming_strategy`, `poe2_scan_arbitrage` | `poe2 econ price/scan/bosses/farming/arbitrage` | 崇高本位实时物价、赛季初/终局异界搬砖与大师策略、门票收益比、精确金币税感知套利与复利阶梯 |
| **市集估价 (6)** | `poe2_parse_item`, `poe2_price_check`, `poe2_triage_dump`, `poe2_trade_link`, `poe2_find_upgrades`, `poe2_plan_upgrades` | `poe2 trade parse/check/triage/link/upgrades/plan` | 中英文 `Ctrl+C` 解析、实时估价与异常压价检测、四倍仓分拣、全场景市集链接自动生成（支持 AND/COUNT/WEIGHT/NOT 与三点伤等预设）、PoB2 真实提升捡漏、多档预算整套配装。[自选报价文件示例](.agents/skills/poe2brain/references/trade-economy.md#multi-slot-budget-plans) |
| **做装求解 (6)** | `poe2_craft_odds`, `poe2_craft_plan`, `poe2_craft_omens`, `poe2_scan_craft_profit`, `poe2_craft_next`, `poe2_craft_sweetspot` | `poe2 craft odds/plan/omens/profit/next/sweetspot` | 精确 Bellman 做装求解（支持 `--auto-target-slot`）、预兆覆盖表、半成品下一步与止损、最佳物等甜点、高利润榜 |
| **poe.ninja (3)** | `poe2_ninja_snapshots`, `poe2_ninja_search`, `poe2_ninja_character` | `poe2 ninja snapshots/search/character` | 全服快照、`--preset` 黑马/开荒/速刷检索、`!反向过滤`、时光机低预算过渡点探测 |
| **过滤器工坊 (5)** | `poe2_filter_presets`, `poe2_filter_generate`, `poe2_filter_restyle`, `poe2_filter_validate`, `poe2_filter_heal` | `poe2 filter presets/restyle/generate/validate/heal` | 实时物价分层、PoB2/82物等/超凡底材、中英文语音播报、NeverSink 自动修复、7 类报错校验（含可选色盲/夜间模式） |

</details>

---

## 国服（腾讯服）vs 国际服 & 1.0 更新计划

[国服角色导入与过滤器使用指南](docs/zh/CN_REALM.md)涵盖 WeGame 一键分享转 PoB Code、在国服客户端加载过滤器副本，以及国服物价的数据来源。

| 功能模块 | 国际服 | 国服（腾讯服） | 说明 |
| :--- | :---: | :---: | :--- |
| **本地 PoB2 算伤 / 去水审计 / 切武器检查 / 符文选配** | ✅ | ✅ | 纯本地离线计算，直接读电脑里的 PoB2 存档 |
| **0.5.5 中英文机制真值库 & 引路石/圣物/碑牌正则** | ✅ | ✅ | 内置中文检索，≤50 字符搜索正则直接粘进仓库 |
| **国服中文剪贴板解析（含带空格 `稀 有 度:`）** | ✅ | ✅ | 支持直接 `Ctrl+C` 复制国服装备做解析与词缀评估 |
| **0.5.5 物品过滤器** | ✅ | 本地文件 | 以现用过滤器或 NeverSink 为底稿，另存并校验；在国服客户端的过滤器目录选择副本，检查加载结果与音效 |
| **精确做装词池概率 & 防砸词规划 (`craft odds/plan`)** | ✅ | ✅ | 离线计算概率与步骤。国服成本显示版本参考价，实际价格由玩家在国服市集核对 |
| **实时市集按 PoB2 搜提升 & `poe.ninja` 榜单** | ✅ | ⏳ 评估中 | 目前接入国际服公开只读接口；国服实时物价后续视零 Cookie 合规接口可行性持续跟进 |

- **1.0 正式版跟进计划：** 离线数据库构建管线与无头 PoB2 引擎均为自动化更新结构；1.0 解包数据与 PoB2 天赋树发布后会第一时间同步升级。
- **近期路线图：** 多点天赋树路径自动优化（目前支持单点/短路径推荐与可控蜕变/妄想症选孔）、按赛季实时物价自动刷新过滤器分级。

---

## 合规边界与开源声明

- **严格遵守 GGG 服务条款（绝不触碰封号红线）：** 本项目仅作为**局外离线计算、剪贴板解析与公开 API 顾问**运行。绝不读取或存储 `POESESSID` / 登录 Cookie，绝不读取游戏内存或截屏 OCR，绝不向游戏客户端注入任何键鼠点击或自动密语交易，所有公开市集请求均经过动态限流器 (`GGGRateLimiter`)。
- **完全免费开源 (`GPL-3.0-only` + 第 7 条署名条款)：** 代码依据 [LICENSE](LICENSE) 与 [ATTRIBUTION.md](ATTRIBUTION.md) 开源；欢迎与其他 `GPL-3.0` 开源项目复用或集成，衍生版本须保持 `GPL-3.0` 开源、不得使用 `poe2brain` 名称，并在 README / 致谢文档（独立分支还需在 `--version` / 关于输出）中保留署名：
  > Based on poe2brain by lifan-builds (https://github.com/lifan-builds/poe2brain)
- **合规上游致谢：** `data/` 离线查表数据与无头计算内核均源自宽松 MIT 开源项目（`PathOfBuildingCommunity/PathOfBuilding-PoE2`、`Exiled-Exchange-2`、`ackness/pobr`、`repoe-fork/poe2`、`NeverSink-Filter-for-PoE2`），并完整保留原 MIT 许可声明。
- 欢迎通过 [CONTRIBUTING.md](CONTRIBUTING.md) 提交 PR（首次提交签署一次性 [CLA](CLA.md)）；商业/非 GPL 授权请联系 `lifan-builds` 开 Issue 咨询。
