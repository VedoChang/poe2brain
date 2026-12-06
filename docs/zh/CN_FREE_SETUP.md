# Windows 国内安装与 AI 客户端接入

> **纯游戏玩家先看这两句：**
> 1. `poe2brain` 是装在电脑里、给 AI 客户端（如 Cherry Studio / Trae）调用的插件，**不是独立带窗口的软件**；安装脚本会**自动下载免界面的 PoB2 算伤引擎**，不需要你自己提前装好 PoB2。
> 2. 下面所有灰底命令都是在 **Windows 开始菜单搜 `PowerShell` 打开的黑/蓝底窗口**里粘贴回车，**不要**贴进 AI 的聊天输入框里。

按步骤在 PowerShell 安装工具，再接入 Cherry Studio 或 Trae。国内站也提供[从安装到第一次提问的分步指南](https://cn.poe2brain.clifan.com/windows.html)。

---

## 一、Windows 一行命令免代理安装（自动走 GitCode / 阿里 / 南京大学镜像）

从开始菜单打开 Windows **PowerShell**，复制下面这行粘贴回车（先存临时文件再以 UTF-8 执行，彻底避开旧版中文 PowerShell 吞引号报错）：

```powershell
$p="$env:TEMP\install_cn.ps1"; irm 'https://cn.poe2brain.clifan.com/install_cn.ps1' -OutFile $p; powershell -NoProfile -ExecutionPolicy Bypass -File $p
```

### 如果已手动下载仓库到本地
```powershell
cd C:\dev\poe2brain
powershell -ExecutionPolicy ByPass -File .\scripts\install_cn.ps1
```
新安装优先走国内 **GitCode 镜像**拉取仓库，失败自动兜底 `ghfast` 与 ZIP 包。已有安装会继续使用原目录。

脚本会自动完成以下 5 件事：
1. 写入国内镜像配置（**南京大学** `python-build-standalone` 镜像 + **阿里云** PyPI 镜像，失败自动切清华源）。
2. 自动安装 `uv`（优先通过国内 PyPI / 镜像下载，不死磕 `astral.sh`）。
3. 克隆或 ZIP 下载 `poe2brain` 到 `C:\dev\poe2brain`。
4. 执行 `uv sync` 并运行 `uv run poe2 bootstrap pob2 --cn`（自动优先复用本机已装的桌面版 PoB2，未装时自动走国内镜像拉取 MIT 运行时）。
5. 自动运行 `uv run poe2 doctor` 确认一切就绪。

> **排错自检：** 如果安装或使用中遇到网络或路径问题，运行：
> ```powershell
> uv run poe2 doctor --network
> ```
> 会直接定位问题并给出可复制的修复命令。

---

## 二、选择 AI 客户端

在项目目录运行 `uv run poe2 status`。看到 `PoB2 runtime` 和 `Gamedata DB` 均为 `ready`，即可从下方选一个客户端。配置成功后由客户端启动 `poe2brain-mcp`。

poe2brain 免费，PoB2 在本机计算。聊天调用的模型 API 按服务商和账号额度计费。看到“余额不足”时，先查当前模型服务商的 API 额度。`--profile core` 会减少发给模型的工具描述。

### 路线 A · Cherry Studio

1. 下载安装免费开源客户端 **[Cherry Studio](https://www.cherry-ai.com/)**，在模型设置里填入你的 DeepSeek / 硅基流动 / 阿里云百炼 / 火山方舟 API Key。
   - **关于 Cherry Studio 的 3 个默认模型槽位：** 「默认助手模型」选你最强的推理/对话模型（如 DeepSeek-V3 / Claude / Gemini，直接决定配装分析质量）；「话题命名模型」和「快速模型」选便宜快速的轻量模型即可，不影响 PoB2 工具调用。
2. 在 `poe2brain` 目录运行一行命令（自动解析 `uv.exe` 绝对路径并复制到系统剪贴板，彻底避免 Windows 找不到 `uv` 报错）：
   ```powershell
   uv run poe2 setup-mcp --client cherry --profile core --copy
   ```
3. 打开 **Cherry Studio → 设置 → MCP 服务器 → 添加服务器 → 从 JSON 导入**，按 `Ctrl+V` 粘贴并保存打开开关。
4. **最关键一步（防止 AI 瞎编不调工具）：** 回到 Cherry Studio 聊天界面，**点亮输入框下方的「MCP 工具 / 小锤子」图标并勾选 `poe2brain`**，再开始提问！

### 路线 B · Trae 国内版 / DeepSeek Harness (DSH) / WorkBuddy

1. 安装并打开 **Trae 国内版**，在 `poe2brain` 目录运行一行命令自动写入 Trae MCP 配置：
   ```powershell
   uv run poe2 setup-mcp --client trae --profile core
   ```
   重启 Trae 即可直接用中文问它配装、算做装和调过滤器。
2. **DeepSeek Harness (DSH) / WorkBuddy：** 两者均支持本地 STDIO MCP。先在 PowerShell 跑完上面的 `install_cn.ps1`（确保 `uv run poe2 status` 两个都是 `ready`），再运行 `uv run poe2 setup-mcp --client cherry --profile core --copy` 复制标准 JSON，在客户端的 MCP / 连接器设置中粘贴启用并重启客户端即可。

### 接通后先做 1 句自检（确认 AI 真的连上了工具）

在已接通的客户端里先发这句：

> 「调用 `poe2_status` 检查当前版本和工具是否接通，再查一下精魂怎么预留。」

如果界面出现了 **工具调用卡片 / `poe2_status` 返回结果**，说明已 100% 接通；如果 AI 直接纯文字瞎答（比如声称“没有古灵”），说明聊天框里的 MCP 开关还没勾选。

> **提示“系统中没有名为 `poe2brain` 的 MCP 工具”？** `poe2brain` 是 **MCP 服务器名称**，真正注册给 AI 调用的工具名都以 `poe2_` 开头（如 `poe2_status`、`poe2_pob_load`、`poe2_explain_mechanic`）。如果客户端里已显示「已连接」却报这个错，直接让 AI 调用 `poe2_status`（不要让它按 `poe2brain` 这个名字找单个工具），并在聊天框下方的 MCP 列表里确认 `poe2brain` 已勾选。

> **桌面版 PoB2 装在 D/E 盘自定义目录？** 运行 `uv run poe2 bootstrap pob2 --pob2-app-dir "D:\你的路径\Path of Building Community (PoE2)"` 即可记住路径，供初始化与 `import-local` 自动复用（也支持环境变量 `POE2BRAIN_POB2_APP_DIR` / `POE2BRAIN_POB2_BUILDS_DIR`）。

### 其他客户端一键写入（Cursor / Claude Code / Codex）

```powershell
# Cursor（推荐旗舰模型用全量 61 工具，省略 --profile 即可）
uv run poe2 setup-mcp --client cursor

# Claude Code / Codex
uv run poe2 setup-mcp --client claude
uv run poe2 setup-mcp --client codex

# 一次性全部配置（可加 --dry-run 先预览不写文件）
uv run poe2 setup-mcp --client all --profile core --dry-run
```

---

## 查角色或市集时遇到 Cloudflare 验证

打开工具返回的网址，在浏览器里完成验证。查角色时，把原网页上的 PoB 导出码贴回对话或网页工作台。查装备时，把选中装备的复制文本和标价一起贴回对话。查通货时，贴两种通货的兑换比例和数量。

## 三、功能与 1.0 正式版一键更新 & 干净卸载

有新功能发布或《流放之路：降临》1.0 等大版本上线时，AI 助手调用 `poe2_status` 会自动提醒更新（可通过 `POE2BRAIN_NO_UPDATE_CHECK=1` 关闭检查）。

### 一行命令平滑升级（Git 安装与 ZIP 安装通用）
```powershell
uv run poe2 update --cn
```
自动完成代码同步（Git 优先走 GitCode 镜像；ZIP 安装自动下载最新压缩包覆盖代码并保留 `.venv`）、国内源 `uv sync` 以及按新版锁定提交自动刷新无头 PoB2 引擎（重新执行上面的 `install_cn.ps1` 安装命令同样会自动就地升级）。**更新跑完后，在 Cherry Studio / Trae / Cursor 里把 `poe2brain` MCP 开关重新关开一次（或重启客户端）即可加载新版。**

### 彻底卸载（纯绿色，不写 Windows 注册表）
```powershell
uv run poe2 uninstall
```
自动清理各 AI 客户端里的 `poe2brain` MCP 配置以及 `%USERPROFILE%\.cache\poe2brain` 缓存目录，最后按提示删掉 `C:\dev\poe2brain` 文件夹即 100% 清理干净。
