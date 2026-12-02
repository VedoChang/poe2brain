# Windows 零编译 3 分钟保姆级安装指南

> 适用环境：Windows 10 / Windows 11 (64-bit) · **无需安装 Visual Studio、MinGW 或任何 C 编译器**。

`poe2brain` 专门针对 Windows 玩家做了零编译适配：初始化无头 Path of Building 2 引擎时，会自动检测你电脑里已安装的桌面版 PoB2，或者自动拉取合规的 MIT 开源 x64 `lua51.dll` 运行时，全程纯命令行 3 分钟跑通。

> **国内直连免代理一键装（推荐）：** 直接在 PowerShell 运行仓库自带的国内镜像脚本（自动配置南京大学 Python 镜像 + 阿里云 PyPI 镜像 + GitHub 镜像兜底，无 Git 也能装）：
> ```powershell
> powershell -ExecutionPolicy ByPass -File .\scripts\install_cn.ps1
> ```
> 或在线一行拉取并安装（走国内镜像站直连，先存临时文件再以 UTF-8 执行，避免旧版 PowerShell 吞引号报错；详见 **[国内免代理一键装 &amp; Cherry Studio / Trae 零 JSON 接入指南](CN_FREE_SETUP.md)**）：
> ```powershell
> $p="$env:TEMP\install_cn.ps1"; irm 'https://cn.poe2brain.clifan.com/install_cn.ps1' -OutFile $p; powershell -NoProfile -ExecutionPolicy Bypass -File $p
> ```
> 装完直接跑 `uv run poe2 setup-mcp --client cherry --profile core --copy`（或 `--client trae` / `cursor`）即可零 JSON 接入；排错用 `uv run poe2 doctor --network`，后续升级新功能或 1.0 正式版直接跑 `uv run poe2 update --cn`（跑完在客户端关开一次 MCP 开关即可），卸载用 `uv run poe2 uninstall`。

> **懒人最快方式（不懂命令行也能用）：** 如果你已经装了 **Cursor / Claude Code / Codex / Antigravity / Trae**，直接把下面这句话发给它，让 AI 全自动帮你执行下面所有步骤：
>
> > *「帮我把 `https://github.com/lifan-builds/poe2brain` 克隆到 `C:\dev\poe2brain`，按 `docs/zh/QUICKSTART_WINDOWS.md` 装好 `uv`、执行 `uv sync` 和 `uv run poe2 bootstrap pob2`，最后跑 `uv run poe2 version --json` 确认成功并帮我配好 MCP。」*

---

## 1. 安装 Git 与 `uv`

1. 如果还没有安装 Git，从 [git-scm.com](https://git-scm.com/download/win) 下载并默认下一步安装即可。
2. 打开 **PowerShell**（按 `Win + X` → 选择「终端 / PowerShell」），安装 `uv`：

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

安装完成后**重新打开一个新的 PowerShell 窗口**，验证 `uv --version` 有输出即可。

---

## 2. 克隆仓库并安装依赖

选择一个**不含空格或特殊符号**的目录（推荐 `C:\dev\` 或 `D:\poe2\`）：

```powershell
mkdir C:\dev -Force
cd C:\dev
git clone https://github.com/lifan-builds/poe2brain.git
cd poe2brain
uv sync
```

> **提示：** `uv sync` 会自动在项目内下载 Python 3.12+ 独立虚拟环境，不会污染你系统里原有的 Python。

---

## 3. 一键初始化无头 PoB2 引擎（零编译器）

```powershell
uv run poe2 bootstrap pob2
```

这一步会自动完成两件事（缓存目录位于 `%USERPROFILE%\.cache\poe2brain\pob2`）：
1. 拉取 MIT 开源 `PathOfBuildingCommunity/PathOfBuilding-PoE2` 计算源码（`TreeData/0_5`）。
2. 自动配置 x64 LuaJIT 运行时：
   - 如果你已经安装了桌面版 **Path of Building (PoE2)**，会优先直接复用它的原生库；
   - 否则自动下载轻量 MIT x64 `lua51.dll` 运行时（无需任何编译步骤）。

验证就绪状态：

```powershell
uv run poe2 version --json
```

看到 `"pob2_runtime_ready": true` 和 `"gamedata_db_ready": true` 即表示全部安装成功（也可以直接运行 `uv run poe2 status` 查看人类可读摘要）！

---

## 4. 三种方式导入你自己的角色（零 `POESESSID`）

### 方式 A（最简单，开荒第 1 天立即可用）：同步本地桌面版 PoB2 存档

只要你在电脑版 **Path of Building (PoE2)** 里保存过 BD（默认保存在 `文档\Path of Building (PoE2)\Builds\`），直接运行：

```powershell
# 列出本地所有已保存的 .xml 存档（按最近修改时间排序）
uv run poe2 pob import-local --list

# 直接把最新修改的那个 BD 导入到 main 槽位
uv run poe2 pob import-local --slot main

# 或者按文件名关键词导入
uv run poe2 pob import-local "冰射追猎" --slot main
```

### 方式 B（国服角色免中转直连）：直接粘贴 WeGame 分享链接

在 WeGame 一键分享角色拿到 `wegame.com.cn/helper/poe2/#/share/...` 链接后直接导入（自动还原装备、天赋、珠宝、符文与精魂预留，不再依赖第三方中转站）：

```powershell
uv run poe2 pob import-character "https://www.wegame.com.cn/helper/poe2/#/share/..." --slot main
```

### 方式 C：导入 `poe.ninja` 链接或 PoB2 分享码

```powershell
uv run poe2 ninja character "https://poe.ninja/poe2/builds/..." --load-pob --slot main
uv run poe2 pob load "eN..." --slot main
```

> **关于官方 GGG OAuth 2.1（国际服）：** GGG 目前暂停了新的 OAuth 客户端审批（需等 PoE2 1.0），默认 `poe2 auth login` 会提示 `invalid_client`；请优先用方式 A / B / C，或设置你自己获批的 `POE2BRAIN_OAUTH_CLIENT_ID`。

---

## 5. 常见问题排查（FAQ）

### Q0：卡在第三步报错 `Failed to spawn: poe2` 怎么办？
99% 是下面三个原因之一，按顺序检查即可解决：

1. **当前 PowerShell 目录不在 `poe2brain` 文件夹里**（比如新开了一个终端窗口，或者下载 ZIP 解压后多套了一层 `poe2brain-main\poe2brain-main`）：
   先确认当前目录里能看到 `pyproject.toml` 文件：
   ```powershell
   cd C:\dev\poe2brain
   dir pyproject.toml
   ```
   如果提示找不到 `pyproject.toml`，说明还在外层目录，再 `cd` 进有 `pyproject.toml` 的那一层。
2. **上一步 `uv sync` 没有完整跑完**（例如国内网络超时中断，导致 `.venv\Scripts\poe2.exe` 没生成）：
   先配好代理（见下方 Q2），再重新执行：
   ```powershell
   uv sync
   uv run poe2 bootstrap pob2
   ```
3. **不想切目录，直接显式指定路径运行**：
   ```powershell
   uv --directory C:\dev\poe2brain run poe2 bootstrap pob2
   ```

### Q1：PowerShell 输出中文乱码或报编码错怎么办？
`poe2brain` 已内置 UTF-8 自动重配置；如果旧版 Windows 终端仍显示乱码，先执行：

```powershell
chcp 65001
$env:PYTHONUTF8 = "1"
```

### Q2：国内网络下载 GitHub 慢或超时怎么办？
如果你本地开了代理工具（例如端口 `7890`），在当前 PowerShell 窗口设置代理后再执行 `git clone` / `poe2 bootstrap pob2`：

```powershell
$env:HTTP_PROXY = "http://127.0.0.1:7890"
$env:HTTPS_PROXY = "http://127.0.0.1:7890"
```

### Q3：我的 PoB2 装在 D 盘 / E 盘自定义目录，怎么让 `poe2brain` 识别到？
`poe2brain` 会自动检查 Windows 注册表安装路径和常见盘符目录。如果你装在自定义子目录，运行一次下面命令（自动记住路径，同时供 `bootstrap pob2` 与 `import-local` 使用）：

```powershell
uv run poe2 bootstrap pob2 --pob2-app-dir "D:\你的路径\Path of Building Community (PoE2)"
```

如果只想临时指定存档目录，或者通过环境变量永久覆盖，也可以用：

```powershell
# 临时指定 Builds 目录
uv run poe2 pob import-local --dir "D:\Games\PoB2\Builds" --list

# 环境变量覆盖（桌面版 PoB2 目录 / Builds 存档目录 / 缓存运行目录）
$env:POE2BRAIN_POB2_APP_DIR = "D:\你的路径\Path of Building Community (PoE2)"
$env:POE2BRAIN_POB2_BUILDS_DIR = "D:\你的路径\Path of Building (PoE2)\Builds"
```

### Q4：看到 `PoB2 runtime : missing` 是缺了什么大文件吗？
不是要你上传文件，只是本地还没执行无头 PoB2 引擎的一次性初始化（会自动复用你电脑里的桌面版 PoB2，或从镜像自动下载约 60 MB 的开源计算引擎）。在 `poe2brain` 目录运行：

```powershell
uv run poe2 bootstrap pob2 --cn
```

### Q5：会被 GGG 封号吗？
**不会。** `poe2brain` 严格只做局外计算、剪贴板文本分析和官方公开 API 查询：绝不读 `POESESSID`、绝不读游戏内存、绝不自动点交易或自动发密语。

### Q6：运行 `uv run poe2 update --cn` 提示 `git pull --ff-only failed` 怎么办？
通常是本地目录里有未提交的改动（或 Windows 换行符导致的临时修改）。在 `poe2brain` 目录里先暂存或还原本地改动再更新即可：

```powershell
git stash
uv run poe2 update --cn
```

如果你没有自己改过源码，也可以直接执行 `git checkout -- . ; uv run poe2 update --cn`。

---

下一步：把 `poe2brain` 接到你的 AI 助手（Claude Code / Cursor / Cherry Studio / Antigravity），见 **[AI 助手接入与中文提示词指南](AGENT_SETUP.md)**。
