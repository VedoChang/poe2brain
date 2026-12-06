<div align="center">

<img src="docs/assets/hero-banner.svg" alt="poe2brain — 流亡黯道 2 (0.5.5) AI 智慧引擎" width="100%" />

<br/>

[![CI (Windows + macOS)](https://img.shields.io/github/actions/workflow/status/lifan-builds/poe2brain/ci.yml?branch=main&style=flat-square&label=CI%20Windows%20%2B%20macOS)](https://github.com/lifan-builds/poe2brain/actions/workflows/ci.yml)
[![準確率基準](https://img.shields.io/badge/PoE2Bench%200.5.5-27.3%25%20%E2%86%92%20100%25-22c55e?style=flat-square)](#準確率實測接入-poe2brain-前後對比)
[![版本](https://img.shields.io/badge/流亡黯道2-0.5.5-d4a24c?style=flat-square)](https://github.com/lifan-builds/poe2brain)
[![工具數](https://img.shields.io/badge/MCP%20%2B%20CLI-61%20個完整工具-38bdf8?style=flat-square)](#完整工具與指令速查)
[![平台](https://img.shields.io/badge/支援系統-Windows%20%7C%20macOS%20%7C%20Linux-64748b?style=flat-square)](#windows--macos-3-分鐘上手)
[![免費開源](https://img.shields.io/badge/授權-GPL--3.0--only%20完全免費開源-e11d48?style=flat-square)](LICENSE)

<h3>
  為 Claude Code、Cursor、Antigravity、Codex、Cherry Studio 裝上<br/>
  真正的《流亡黯道 2》(<code>0.5.5</code>) 本機 PoB2 與市集大腦 —— 拒絕 AI 幻覺，絕不碰 <code>POESESSID</code>。
</h3>

<p>
  <a href="README.md">English</a> ·
  <a href="README_ZH.md">简体中文</a> ·
  <a href="README_ZH-Hant-TW.md"><strong>繁體中文</strong></a> ·
  <a href="docs/zh/QUICKSTART_WINDOWS.md">Windows 安裝教學（簡體）</a> ·
  <a href="docs/zh/AGENT_SETUP.md">AI 用戶端接入與提示詞（簡體）</a> ·
  <a href="docs/zh/PLAYBOOKS.md">六大實戰工作流（簡體）</a>
</p>

</div>

> **關於本文件：** 這是 [`README_ZH.md`](README_ZH.md) 的繁體中文（台灣）版本，遊戲名詞（崇高石、神聖石、換界石、昇華職業、精魂、盛怒等）以 [PoE2DB 繁中站](https://poe2db.tw/tw) 的用詞為準。文中連結的 `docs/zh/*.md` 仍為簡體中文。

> **靈感致謝：** 特別感謝 UP 主 **[流放降臨-某雷](https://space.bilibili.com/2132384)** 與他的《流亡黯道》一代開源專案 [`exilemoulei/pob4agents`](https://github.com/exilemoulei/pob4agents)，把「PoE 接 AI 助手」這條路走了出來！`poe2brain` 是受其啟發、專為 **《流亡黯道 2》（`Patch 0.5.5`）** 從零獨立撰寫的姊妹引擎；玩一代的朋友請務必去支持 [`pob4agents`](https://github.com/exilemoulei/pob4agents)！

---

## 為什麼做 `poe2brain`？（別再讓 AI 拿流亡黯道 1 的規則亂答）

直接拿通用大型語言模型問《流亡黯道 2》的配裝、做裝或市集撿漏，十之八九會翻車：AI 會用一代的舊規則告訴你「75% 格擋上限」「用重鑄石洗詞綴」「用工藝台」「用 0.4 就已移除的同質化兆示」，甚至把 PoB 裡勾滿藥劑、滿感電的虛高面板當成真實傷害。

**`poe2brain`** 是一套 **完全免費開源、跨平台（Windows 免編譯）** 的 PoE2 專屬智慧引擎：同一個核心同時提供 **指令列 (`poe2`)** 與 **MCP Server (`poe2brain-mcp`，61 個 1:1 工具)**，把本機背景真跑的 **Path of Building 2**、Patch `0.5.5` 離線真值資料庫、即時市集依 PoB2 權重找提升、做裝期望值求解器與防崩潰過濾器工坊，直接交給你的 AI 助手。

| 玩家 / AI 常見痛點 | 直接問一般 AI / 手動查表 | 用 `poe2brain` (`Patch 0.5.5`) |
| :--- | :--- | :--- |
| **拿一代規則套二代** | 亂編 75% 格擋、工藝台、已移除的通貨 | **離線 SQLite + FTS5 真值庫**：769 則官方彈窗、54 條防幻覺鐵則、23 個昇華職業，**支援繁中、簡中、英文直接搜尋** |
| **抄到「PoB 戰神」水貨 BD** | 只看勾滿藥劑、滿感電的虛假面板 | **本機背景真跑 PoB2**：一鍵**去水審計 (`pob audit`)**（含條件輔助與虛高攻速預警）＋ 前 5 項配裝瓶頸 |
| **想找冷門高傷高速的黑馬 BD** | 榜首全是天價鏡像裝或滿街的 Meta | **每日自動去水更新的即時 BD 索引**（GitHub Actions 滾動發布＋本機 SQLite 快取）：一句 `--preset sleeper`，1 秒算出真實 DPS × 移速 × 稀有度黑馬榜 |
| **市集挑裝全靠眼睛憑感覺** | 看不出哪把底材補滿品質與符文後提升最大 | 依你目前的 **PoB2 真實邊際權重** 搜市集，自動模擬補滿 **20% 品質＋符文**，再依真實 DPS/EHP 性價比排序 |
| **做裝靠感覺容易血本無歸** | 不懂 0.5.5 階級通貨的等級下限與詞池互斥 | **精確條件詞池 MDP＋蒙地卡羅 (`p50`/`p80`/`p95`)**，直接算出「自己做 vs 市集買」哪個划算 |
| **過濾器漏底材或進遊戲直接報錯** | `MapTier` / `Expert` 基底寫錯導致崩潰，或漏掉 82 物等、超凡工藝底材 | **7 類崩潰自我校驗編譯器＋NeverSink 自動修復**：即時物價分層、綁定 PoB2 抓 82 物等與超凡底材、中英文語音播報 |
| **擔心被停權 / Windows 裝不起來** | 要摳 `POESESSID` Cookie，或在 Windows 折騰 C 編譯器 | **零 `POESESSID`、零讀取記憶體、零自動交易**（支援本機 PoB2 匯入與官方 GGG OAuth 2.1）；**Windows 免編譯、開箱即用** |

---

## 準確率實測：接入 `poe2brain` 前後對比

我們建立了開源且可重現的 **22 題 / 75 項核驗** 離線基準測試 **[`PoE2Bench-0.5.5`](benchmarks/README.md)**，涵蓋全部六大模組（0.5.5 核心機制、中英文昇華職業與剪貼簿解析、做裝條件詞池精算、換界石與 50 字元倉庫正規表示式、無頭 PoB2 去水／合法 6 連換輔助／HC 審計／符文配平／假設沙盒、過濾器崩潰校驗）。兩組測試使用**完全相同的旗艦模型（`gpt-6.2-astra`）**、皆關閉連網搜尋，並向無工具基線組完整提供解碼後的明文 PoB2 `.xml`、`.filter` 與剪貼簿樣本檔：

| 評測指標（同模型 `gpt-6.2-astra`，零連網搜尋） | 未接入 `poe2brain` | 接入 `poe2brain` | 提升幅度 |
| :--- | :---: | :---: | :---: |
| **整題完全通過率（Exact Pass）** | 6 / 22 (`27.3%`) | **22 / 22 (`100.0%`)** | **+72.7 pp（提升 `3.7×`）** |
| **分項事實準確率（Sub-Checks）** | 38 / 75 (`50.7%`) | **75 / 75 (`100.0%`)** | **+49.3 pp** |
| **一代 / 舊版本幻覺率** | 4 / 22 (`18.2%`) | **0 / 22 (`0.0%`)** | **幻覺歸零** |

### 典型實測題目對比（未接入 vs 接入 `poe2brain`）

| 題號 | 真實玩家問題（Patch `0.5.5`） | 未接入 `poe2brain` | 接入 `poe2brain` |
| :--- | :--- | :--- | :--- |
| **Q02** | 被動格擋基礎上限、`Glancing Blows`（側身之擊）效果，以及敏捷裝的偏斜（Deflection）減傷比例與上限？ | ❌ 幻覺出一代 `75%` 格擋上限與舊規則 | ✅ **`50%` 格擋上限**、**閃避不幸 / 偏斜幸運**、偏斜 **`40%` 減傷 / `95%` 上限** |
| **Q09** | `82` 物等稀有 `Warmonger Bow`（狂戰者之弓）裸點高階崇高石 vs 完美崇高石，洗出 T1 `% 物理傷害`（權重 25）的精確機率與期望次數？ | ❌ 無法計算 0.5.5 詞池總權重，只能給符號公式 | ✅ **精確詞池精算：** 高階 `40,482`（`0.0618%`，`1,619.3` 次）vs 完美 `24,782`（`0.1009%`，`991.3` 次，`1.634×`） |
| **Q10** | `0/2/4/6` 詞綴換界石的復活次數、碑牌放哪、0.5 三位輿圖大師是誰，以及 0.5.5 `Sacred Blooms` 會生成什麼？ | ❌ 把 0 詞綴復活誤說成 `6` 次，且答不出三位輿圖大師與 Sacred Blooms | ✅ **`5/4/2/0` 次復活**、碑牌直插輿圖裝置、**`Jado / Hilda / Doryani`**（同時啟用 1 位）、生成 **Viridian Wildwood / 靈體** |
| **Q12** | 為 CI 能量護盾 BD 編譯一條 `<=50` 字元的 PoE2 倉庫排除正規表示式（避開全部 6 條致命詞綴） | ❌ 把 `!` 寫進引號內（`"!m player r\|..."`），遊戲內無效 | ✅ **`!"buil\|ever\|of l\|pene\|weak\|player r"`**（**36 字元**，6/6 致命詞綴 `0` 漏報、`0` 誤傷） |
| **Q17** | 針對已插滿 5/5 輔助的亞馬遜冰霜射擊 BD，在**去水攻堅配置**下找出最弱輔助，並給出合法 6 連最佳替換＋驗證智慧需求 | ❌ 無法算出最弱輔助、合法替換 DPS 或重算後的智慧需求 | ✅ 自動將最弱的 #4 **`Stoicism II`（堅忍 II）** 換成 **`Hit and Run`（打帶跑）**（`121,674 → 170,344`，**`+40.0%`**）；#2 `Elemental Focus`（元素專注，`+23.98%`，滿足屬性需求） |
| **Q19** | 跑離線符文／靈魂核心配平：保留鎖孔鑲嵌物（Socket-bound），計算補混沌抗性所需靈魂核心數量與真實換符文後的淨 DPS/EHP 變化 | ❌ 套用過時的 `+7%` 特卡蒂數值（浪費 7 顆而非 3 顆），算不出真實換裝淨變化 | ✅ 自動鎖住 **`Kolr's Hunt`（克洛爾的狩獵）**（`11/12` 可覆蓋孔），**3 顆 `Soul Core of Tacati`（特卡蒂靈魂核心）**（混沌抗性 `21% → 60%`），實測淨變化 **`-43,108 DPS / +2,017 EHP`**，離線成本 `null` |
| **Q22** | `what-if` 僅關閉 `multiplierRage=0` 的精確掉傷比例＋嚴格離線四倍倉分揀（`--no-live-trade`） | ❌ 心算硬除 `1.30`（算成 `-23.1%`，因漏算盛怒效果而誤差近 9.5 個百分點） | ✅ 精確算出 **`237,993 → 160,418 (-32.6%)`**；離線分揀：`82` 級白色法杖 `3P/3S` 空詞綴，低 Roll 戒指歸入 `salvage_or_vendor` |

> 完整 22 題明細、分模組通過率、原始對話存檔（[`benchmarks/results/codex_0_5_5.json`](benchmarks/results/codex_0_5_5.json)）與一鍵重現指令詳見 **[`benchmarks/README.md`](benchmarks/README.md)**：
> ```bash
> uv run python benchmarks/run_benchmark.py score benchmarks/results/codex_0_5_5.json
> ```
>
> **多模型智慧體實戰執行基準（`PoE-Bench`）：** 除單輪問答外，我們還開源了獨立的 Terminal-Bench 風格多步驟執行評測 **[`lifan-builds/poe-bench`](https://github.com/lifan-builds/poe-bench)**（[線上排行榜](https://poe2brain.clifan.com/bench/)），包含 **22 個 100% 離線確定性任務**（橫跨 **Gemini 4、Claude 5.5、GPT-6** 三大家族，累計 `506` 次實測）。未接入 `poe2brain` 時，三大家族旗艦皆為 **`0/30（0.0%）`**；接入後全部可達 **`100%`**（實測工具增益 **`+83–100 pp`**）。

---

## 實測效果一覽

### 1. 一句話挖出「冷門＋高真實傷害＋高移速」黑馬 BD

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

### 2. 像跟老玩家聊天一樣直接問 AI（接入 MCP 後直接複製使用）

- **找黑馬 BD：** *「幫我找目前賽季冷門、不要時空之物（Temporalis）、真實去水 DPS 高且移速快的 3 套黑馬 BD，並找出它們前期最省錢的時光機過渡快照。」*
- **幫自己的角色做健檢：** *「匯入我本機 PoB2 裡最新儲存的 BD，跑一次去水審計告訴我最大瓶頸是什麼，再在 50 崇高石以內依 PoB2 權重搜市集，找出買得到的最大武器提升。」*
- **四倍倉一鍵分揀：** *「我把剛剛刷圖撿到的一堆裝備 `Ctrl+C` 貼給你，以 5 崇高石為界，幫我分成立刻秒賣、半成品值得做、賭鑑定揭秘、直接分解四堆。」*
- **做裝前先算帳：** *「我想做一把 82 級法杖，要 T1 法術傷害＋法術技能等級，幫我算期望成本與 p80 臉黑成本，比較直接在市集買和自己做哪個划算。」*
- **防翻車刷圖＋智慧語音過濾器：** *「依我目前槽位的 BD，產生一條 50 字元以內的防翻車換界石正規表示式，再從 NeverSink 嚴格版衍生一套暗黑金色、抓 82 物等與超凡底材、附中文大貨語音播報的嚴格過濾器。」*

> 更多對話範本請見：[docs/zh/AGENT_SETUP.md](docs/zh/AGENT_SETUP.md)（簡體）

---

## 核心架構（六大模組）

```mermaid
flowchart TB
    A["玩家 & AI 助手<br/>Claude Code · Cursor · Antigravity · Codex · Cherry Studio"]
    A -->|JSON 指令列| CLI["poe2 (CLI)"]
    A -->|MCP 協定| MCP["poe2brain-mcp (61 個 1:1 工具)"]
    CLI --> CORE["Python 3.12+ 強型別核心引擎"]
    MCP --> CORE

    CORE --> P1["1. 0.5.5 真值知識庫<br/>中英文檢索 · 23 個昇華職業<br/>50 字元換界石正規表示式"]
    CORE --> P2["2. 無頭 PoB2 引擎<br/>去水審計 · 詞綴溯源<br/>輔助掃榜 · 範圍珠寶 · 假設沙盒"]
    CORE --> P3["3. 即時經濟 & 市集撿漏<br/>崇高石本位 · PoB2 算真實提升<br/>金幣複利套利 · 四倍倉分揀"]
    CORE --> P4["4. 精確做裝求解器<br/>條件詞池 · 蒙地卡羅成本<br/>防砸詞保護 · 賺錢做裝榜"]
    CORE --> P5["5. poe.ninja 抄作業<br/>每日滾動去水索引 · 意圖預設<br/>!反向排除 · 時光機過渡點"]
    CORE --> P6["6. 0.5.5 智慧過濾器工坊<br/>即時物價 · PoB2/82物等/超凡底材<br/>中英文語音播報 · 7 類報錯校驗"]
```

---

## Windows / macOS 3 分鐘上手

> **不會用指令列？最省事的方法（推薦）：** 直接把下面這句話貼給你的 AI 程式設計／桌面用戶端（**Claude Code / Cursor / Codex / Antigravity**），讓 AI 全自動幫你裝好：
>
> > *「請幫我 clone `https://github.com/lifan-builds/poe2brain`，照裡面的 `docs/zh/QUICKSTART_WINDOWS.md` 幫我裝好 `uv`、執行 `uv sync`、`uv run poe2 bootstrap pob2`，驗證 `uv run poe2 version --json` 通過後，幫我接好 MCP。」*
>
> 完整 Windows 保姆級避坑文件（含 **`Failed to spawn: poe2` 排查**、PowerShell 中文亂碼、本機 PoB2 自動偵測）：[docs/zh/QUICKSTART_WINDOWS.md](docs/zh/QUICKSTART_WINDOWS.md)（簡體）

### 第 1 步：安裝 `uv`（極速 Python 環境管理器）

- **Windows (PowerShell):**
  ```powershell
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  ```
- **macOS / Linux:**
  ```bash
  curl -LsSf https://astral.sh/uv/install.sh | sh
  ```

### 第 2 步：下載並初始化 `poe2brain`

```bash
git clone https://github.com/lifan-builds/poe2brain.git
cd poe2brain
uv sync

# 初始化無頭 PoB2 引擎
# • Windows：不需要安裝 Visual Studio / C 編譯器！自動重用本機 PoB2 或下載 MIT x64 lua51.dll
# • macOS / Linux：自動編譯 LuaJIT 2.1 + luautf8
uv run poe2 init international   # 國際服請選 international；中國服（騰訊）才選 cn
uv run poe2 bootstrap pob2

# 將預設輸出語言設為繁體中文（CLI 與 MCP 共用，也可用 --lang zh-TW 單次指定）
uv run poe2 lang zh-TW

# 檢查一切就緒
uv run poe2 version --json
```

### 第 3 步：匯入你的角色（開荒第 1 天即可用，絕不碰 `POESESSID`）

- **方式 A：免登入讀取本機 PoB2 存檔（最推薦，開箱即用）**
  ```bash
  uv run poe2 pob import-local --list
  uv run poe2 pob import-local --slot main
  ```
- **方式 B：直接匯入 `poe.ninja` / `poe2db` / `maxroll` / `pobb.in` 連結或 `eN...` 分享碼**
  ```bash
  uv run poe2 ninja character "https://poe.ninja/poe2/builds/..." --load-pob --slot main
  uv run poe2 pob load "eN..." --slot main
  ```
- **方式 C（國際服，等待 GGG 1.0 審核）：官方 GGG OAuth 2.1 PKCE 登入**
  GGG 目前暫停了新的 OAuth 用戶端審核（需等 PoE2 1.0），預設 `client_id` 會被拒絕（`invalid_client`）。請優先使用方式 A / 方式 B；若你已有 GGG 核准的自有 `client_id`，可透過 `POE2BRAIN_OAUTH_CLIENT_ID` 啟用：
  ```bash
  POE2BRAIN_OAUTH_CLIENT_ID="你已核准的client_id" uv run poe2 auth login
  uv run poe2 pob import-character --list
  uv run poe2 pob import-character "你的角色名稱" --slot main
  ```

---

## 繁體中文（台灣）支援

`poe2brain` 的物品、詞綴與名稱引擎原生支援 `en`、`zh-CN`、`zh-TW` 三種語系，繁體中文名稱以 PoE2DB 繁中站 (`poe2db.tw/tw`) 為準，並已逐筆比對修正。

```bash
# 切換預設輸出語言（en / zh-CN / zh-TW）
uv run poe2 lang zh-TW

# 名稱互譯：簡體 / 英文 → 繁體
uv run poe2 translate "鹰隼雕像" --to en,zh-TW
uv run poe2 translate "Divine Orb" --from en --to zh-TW   # → 神聖石
```

- **繁體中文 `Ctrl+C` 物品文字：** 可直接貼給 AI 或餵給 `poe2 trade parse/check/triage`，標頭（`稀有度`、`物品等級`、`需求`…）與詞綴（例如 `+35%冰冷抗性`、`命定: …`、`範圍內核心天賦也會賦予 …`）會自動轉成標準英文詞綴，再進行解析與估價。
- **名稱涵蓋：** 昇華職業、職業、被動天賦、技能與輔助寶石、傳奇、基底、增幅物、通貨（含 `崇高石`、`神聖石`、`混沌石`…）皆有繁中對照；詞綴範本近 4,900 條，其中 PoE2DB 繁中站有列出的都已逐條比對（既有的 968 條零差異，另補入 1,235 條）。
- **資料更新：** 遊戲改版後，可執行下列指令，以 PoE2DB 繁中站補齊缺漏、逐筆比對譯名與詞綴範本，並以 `--check-gaps` 檢視各類別覆蓋率：
  ```bash
  uv run --with opencc-python-reimplemented python scripts/sync_zh_tw.py
  uv run --with opencc-python-reimplemented python scripts/audit_zh_tw_poe2db.py --out zh_tw_audit.json
  uv run python scripts/sync_zh_tw_mods.py --apply
  uv run python scripts/sync_build_names_zh.py --check-gaps
  ```
- **目前限制：** 即時市集與 `poe.ninja` 榜單使用國際服公開唯讀介面；本機 PoB2 算傷、去水審計、做裝精算與過濾器則不受影響。

---

## 接入主流 AI 助手

專案已內建主流 AI 用戶端設定，詳細圖文步驟請見 **[docs/zh/AGENT_SETUP.md](docs/zh/AGENT_SETUP.md)**（簡體）：

- **Claude Code / Cursor：** 直接在專案目錄開啟（自動辨識 [.mcp.json](.mcp.json)），或透過 Claude Code 原生外掛市集清單 [.claude-plugin/marketplace.json](.claude-plugin/marketplace.json) / [.claude-plugin/plugin.json](.claude-plugin/plugin.json) 安裝，也可全域貼上下方設定。
- **Antigravity：** 內建外掛清單 [plugin.json](plugin.json) 與技能說明 [.agents/skills/poe2brain/SKILL.md](.agents/skills/poe2brain/SKILL.md)。
- **背景自動更新（預設開啟）：** 透過套件管理器（`uvx` / `uv tool` / `pipx` / 可寫入的 `pip`）或壓縮檔安裝時，CLI 與 MCP 每 12 小時會在背景靜默檢查，並以獨立子行程自動取得新版本（開發者的 `git` 倉庫與 Homebrew 安裝會自動略過）。如需關閉背景自動更新，可設定環境變數 `DISABLE_AUTOUPDATER=1` 或 `POE2BRAIN_NO_AUTO_UPDATE=1`（完全關閉檢查請設 `POE2BRAIN_NO_UPDATE_CHECK=1`）。更新完成後重新啟動，或在用戶端重開一次 MCP 開關即可生效。
- **Cherry Studio / Cline / 通用 MCP 用戶端：**

```json
{
  "mcpServers": {
    "poe2brain": {
      "command": "uv",
      "args": ["--directory", "C:/你的路徑/poe2brain", "run", "poe2brain-mcp"]
    }
  }
}
```

---

## 常用玩法速查

> 六大模組的深入實戰手冊請見：[docs/zh/PLAYBOOKS.md](docs/zh/PLAYBOOKS.md)（簡體）

```bash
# 1. 用中文查昇華職業 / 機制 / 寶石（徹底告別一代幻覺）
uv run poe2 wiki ascendancy "風暴編織者"
uv run poe2 wiki mechanic "能量護盾"
uv run poe2 wiki gem "冰霜射擊"

# 2. 一鍵挖冷門高傷高速黑馬 BD，或用 ! 排除不想看的昇華職業 / 傳奇
uv run poe2 ninja search --preset sleeper --limit 5
uv run poe2 ninja search --ascendancy "!Gemling Legionnaire,!Deadeye" --unique "!Temporalis"

# 3. 去水審計（含瓶頸診斷）＋ 10D 預算 Top 3 升級處方網頁工坊 / 分享卡
uv run poe2 pob audit --slot main
uv run poe2 web --port 8765 --lang zh-TW --open
uv run poe2 audit-card example:amazon --budget 10d --lang zh-TW --out my_10d_card.html
uv run poe2 pob calc-breakdown EnergyShield --slot main
uv run poe2 pob supports --slot main --max-tier 2 --no-lineage
uv run poe2 pob radius-jewels --jewel "Controlled Metamorphosis" --slot main

# 4. 市集 50 崇高石內依 PoB2 權重搜提升（自動模擬補滿 20% 品質＋高階符文再算真實傷害）
uv run poe2 trade upgrades --equip-slot "Weapon 1" --max-exalted 50 --slot main

# 國際服即時一口價掛單：在同一批手套與鞋子裡，比較 25 與 100 崇高石預算的配裝
uv run poe2 trade plan --slot main --equip-slot Gloves --equip-slot Boots --budget 25 --budget 100 --json
# 也可傳入自選裝備與你自己的報價檔
uv run poe2 trade plan --slot main --offers offers.json --budget 25 --budget 100 --objective defence --json

# 5. 藏身處套利掃描（統一 --budget，支援 500 崇高石或 5d 神聖石）& 賺錢做裝榜
uv run poe2 econ arbitrage --budget 5d --gold 50000
uv run poe2 craft profit --budget mid

# 6. 產生換界石正規表示式，從 NeverSink 的半嚴格版衍生個人過濾器
uv run poe2 wiki regex --slot main
uv run poe2 filter restyle semi_strict --base-only --out my_build.filter
# 已有過濾器可傳入本機 .filter 路徑。以下範例在副本上調整配色
uv run poe2 filter restyle my_build.filter --base-only --look "暗黑金色" --out my_gold.filter
```

---

## 完整工具與指令速查

<details>
<summary><strong>點擊展開：全部 61 個 MCP 工具與 CLI 指令一覽</strong></summary>

| 模組 | 代表 MCP 工具 | 對應 CLI 指令 | 核心用途 |
| :--- | :--- | :--- | :--- |
| **選擇伺服器與語言** | `poe2_init` | `poe2 init cn\|international`、`poe2 lang en\|zh-CN\|zh-TW` | 首次互動式選擇伺服器並持久化 `en`/`zh-CN`/`zh-TW` 輸出語言，CLI 與 MCP 共用 |
| **狀態** | `poe2_status` | `poe2 version --json` | 檢查補丁 (`0.5.5`)、資料庫、無頭 PoB2 就緒度與版本更新提醒（升級請執行 `uv run poe2 update`，完成後在用戶端重開一次 MCP 開關） |
| **知識庫 (11)** | `poe2_search_knowledge`, `poe2_explain_mechanic`, `poe2_inspect_gem/base/unique/augment/ascendancy`, `poe2_meta_ladder`, `poe2_regex`, `poe2_tablet_plan`, `poe2_relic_plan` | `poe2 wiki search/mechanic/companion/gem/base/unique/augment/ascendancy/meta/regex/tablet/relic` | 中英文真值檢索、23 個昇華職業、全服 Meta、通用裝備／商店／換界石／碑牌／聖物／珠寶／寶石搜尋正規表示式（≤250 字元，支援詞綴階級與數值門檻）、聖物 2D 精確拼盤 |
| **無頭 PoB2 (23)** | `poe2_pob_load/export/stats/audit/ablate/compare/hc_audit/eval_item/stat_weights/suggest_nodes/optimize_runes/calc_breakdown/supports/radius_jewels/what_if/verify/import_local/import_character/fix_gaps/spirit/tree/undo/redo` | `poe2 pob load/export/stats/audit/ablate/compare/hc-audit/eval-item/weights/nodes/runes/calc-breakdown/supports/radius-jewels/what-if/verify/import-local/import-character/fix-gaps/spirit/tree/undo/redo/daemon` | 多槽位 LRU 熱常駐 PoB2 計算、30 步復原／重做、去水體檢、全量／逐詞綴／兩兩協同消融、方向斷言驗證 (`verify`)、單部位符文篩選、抗性／屬性零成本補齊、精魂 0/1 背包、天賦輪盤／剪枝／多目標斯坦納樹與動態雙武器點數審計 |
| **經濟搬磚 (5)** | `poe2_currency_price`, `poe2_market_scan`, `poe2_boss_ev`, `poe2_farming_strategy`, `poe2_scan_arbitrage` | `poe2 econ price/scan/bosses/farming/arbitrage` | 以崇高石為本位的即時物價、賽季初／終局輿圖搬磚與大師策略、門票收益比、精確金幣稅感知套利與複利階梯 |
| **市集估價 (6)** | `poe2_parse_item`, `poe2_price_check`, `poe2_triage_dump`, `poe2_trade_link`, `poe2_find_upgrades`, `poe2_plan_upgrades` | `poe2 trade parse/check/triage/link/upgrades/plan` | 中英文 `Ctrl+C` 解析、即時估價與異常壓價偵測、四倍倉分揀、全情境市集連結自動產生（支援 AND/COUNT/WEIGHT/NOT 與三點傷害等預設）、PoB2 真實提升撿漏、多檔預算整套配裝。[自選報價檔範例](.agents/skills/poe2brain/references/trade-economy.md#multi-slot-budget-plans) |
| **做裝求解 (6)** | `poe2_craft_odds`, `poe2_craft_plan`, `poe2_craft_omens`, `poe2_scan_craft_profit`, `poe2_craft_next`, `poe2_craft_sweetspot` | `poe2 craft odds/plan/omens/profit/next/sweetspot` | 精確 Bellman 做裝求解（支援 `--auto-target-slot`）、兆示覆蓋表、半成品下一步與停損、最佳物等甜蜜點、高利潤榜 |
| **poe.ninja (3)** | `poe2_ninja_snapshots`, `poe2_ninja_search`, `poe2_ninja_character` | `poe2 ninja snapshots/search/character` | 全服快照、`--preset` 黑馬／開荒／速刷檢索、`!反向過濾`、時光機低預算過渡點偵測 |
| **過濾器工坊 (5)** | `poe2_filter_presets`, `poe2_filter_generate`, `poe2_filter_restyle`, `poe2_filter_validate`, `poe2_filter_heal` | `poe2 filter presets/restyle/generate/validate/heal` | 即時物價分層、PoB2／82 物等／超凡底材、中英文語音播報、NeverSink 自動修復、7 類報錯校驗（含可選色盲／夜間模式） |

</details>

---

## 伺服器支援 & 1.0 更新計畫

| 功能模組 | 國際服 | 中國服（騰訊） | 說明 |
| :--- | :---: | :---: | :--- |
| **本機 PoB2 算傷 / 去水審計 / 切換武器檢查 / 符文選配** | ✅ | ✅ | 純本機離線計算，直接讀取電腦裡的 PoB2 存檔 |
| **0.5.5 中英文機制真值庫 & 換界石／聖物／碑牌正規表示式** | ✅ | ✅ | 內建繁中、簡中檢索，≤50 字元搜尋正規表示式可直接貼進倉庫 |
| **繁中 / 簡中剪貼簿解析** | ✅ | ✅ | 可直接 `Ctrl+C` 複製繁體中文或簡體中文客戶端的裝備來解析與詞綴評估 |
| **0.5.5 物品過濾器** | ✅ | 本機檔案 | 以現用過濾器或 NeverSink 為底稿，另存並校驗；在遊戲的過濾器資料夾選擇副本，檢查載入結果與音效 |
| **精確做裝詞池機率 & 防砸詞規劃 (`craft odds/plan`)** | ✅ | ✅ | 離線計算機率與步驟；成本顯示為版本參考價，實際價格請玩家在各自服務的市集核對 |
| **即時市集依 PoB2 搜提升 & `poe.ninja` 榜單** | ✅ | ⏳ 評估中 | 目前只接入國際服公開唯讀介面；中國服的即時物價待評估零 Cookie 的合規介面 |

- **1.0 正式版跟進計畫：** 離線資料庫建置管線與無頭 PoB2 引擎皆為自動化更新架構；1.0 解包資料與 PoB2 天賦樹釋出後會第一時間同步升級。
- **近期路線圖：** 多點天賦樹路徑自動最佳化（目前支援單點／短路徑推薦與可控蛻變／妄想症選孔）、依賽季即時物價自動重新整理過濾器分級。

---

## 合規邊界與開源聲明

- **嚴格遵守 GGG 服務條款（絕不觸碰停權紅線）：** 本專案僅以**局外離線計算、剪貼簿解析與公開 API 顧問**的方式運作。絕不讀取或儲存 `POESESSID` / 登入 Cookie，絕不讀取遊戲記憶體或螢幕截圖 OCR，絕不向遊戲用戶端注入任何鍵鼠點擊或自動密語交易，所有公開市集請求皆經過動態限流器 (`GGGRateLimiter`)。
- **完全免費開源 (`GPL-3.0-only` + 第 7 條署名條款)：** 程式碼依據 [LICENSE](LICENSE) 與 [ATTRIBUTION.md](ATTRIBUTION.md) 開源；歡迎與其他 `GPL-3.0` 開源專案重用或整合，衍生版本須維持 `GPL-3.0` 開源、不得使用 `poe2brain` 名稱，並於 README / 致謝文件（獨立分支另須於 `--version` / 關於輸出）中保留署名：
  > Based on poe2brain by lifan-builds (https://github.com/lifan-builds/poe2brain)
- **合規上游致謝：** `data/` 離線查表資料與無頭計算核心皆源自寬鬆 MIT 開源專案（`PathOfBuildingCommunity/PathOfBuilding-PoE2`、`Exiled-Exchange-2`、`ackness/pobr`、`repoe-fork/poe2`、`NeverSink-Filter-for-PoE2`），並完整保留原 MIT 授權聲明。繁體中文名稱資料另參考 PoE2DB 繁中站。
- 歡迎透過 [CONTRIBUTING.md](CONTRIBUTING.md) 提交 PR（首次提交需簽署一次性 [CLA](CLA.md)）；商業／非 GPL 授權請聯絡 `lifan-builds` 開 Issue 洽詢。
