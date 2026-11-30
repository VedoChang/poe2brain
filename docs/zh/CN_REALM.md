# 国服角色、物品过滤器与物价

首次交互使用 CLI 时选择 **cn（国服）** 或 **international（国际服）**，可以随时运行 `uv run poe2 init cn` 或 `uv run poe2 init international` 切换。下载镜像与游戏区服分别设置。CLI 与 MCP 共用区服选择，各区服分别保存角色槽。

## 把自己的国服角色导入 PoB2

1. 在 WeGame 的《流放之路：降临》专区打开「数据 → 角色」，选择角色，用「一键分享」复制分享链接（含 `#/share/…`）。[WeGame 游戏助手](https://www.wegame.com.cn/helper/poe2/)
2. 在项目目录直接将 WeGame 分享链接传给 `poe2 pob import-character`（或 `poe2 pob load` / `poe2 pob audit`），即可免登录、免中转载入装备、双武器组天赋、珠宝、技能与主线任务奖励；也支持传入 [PoE2DB 转换](https://poe2db.tw/cn/account) 后的角色页（`/cn/qq_build?name=…`）或桌面 PoB2 导出的 PoB Code。已有桌面 PoB2 存档可用 `uv run poe2 pob import-local --list` 查找。

```sh
uv run poe2 init cn
uv run poe2 pob import-character "https://www.wegame.com.cn/helper/poe2/#/share/<你的分享码>" --lang zh --json
uv run poe2 pob stats --lang zh
uv run poe2 pob audit --lang zh --json
```

公开角色分享接口不返回游戏内持续精魂光环的右键开关状态，导入时默认开启全部镶嵌技能。若未保留精魂显示为负数，可对照 `audit` 输出中的 `spirit_reservations` 明细确认游戏内关闭了哪一个备用持续增益。只有槽位或备注的规划器 `.build` 文件缺少实际装备，无法计算实装面板。

读档结果的 `skill_groups` 列出各组可计算的技能。若玩家常用技能和默认算伤技能不同，在 `poe2_pob_load` 中传入对应的 `skill_group`，或运行 `poe2 pob load "<原角色页或原码>" --skill-group <组号> --lang zh`。随后审计同一个槽。

国际服和国服都可以用中文读档。在 MCP 调用中传 `lang="zh"`，结果的 `names_zh` 提供本次读档用到的中英文实体名。词表使用本赛季编年史的中英文实体链接、腾讯和国际服交易属性 ID，以及固定版本的 Exiled Exchange 2 数据。未知实体保留原名。[词表生成与更新](../../scripts/sync_build_names_zh.py) · [上游许可](../../data/ee2/LICENSE.Exiled-Exchange-2)

## 从现有过滤器开始

优先沿用你当前满意的 `.filter` 和配套音效。第一次使用可从 **NeverSink 的 PoE2 半严格版**开始。另存为自己的文件，再针对要保留的底材、想听的音效或隐藏规则逐项修改。国服中文名可用于解释规则；文件中的 `BaseType`、`Class` 保留底稿使用的内部名称。[NeverSink PoE2](https://github.com/NeverSinkDev/NeverSink-Filter-for-PoE2) · [国服过滤器作者的格式说明](https://github.com/panyanyu/Poe2FilterEditor)

```sh
uv run poe2 filter restyle semi_strict --base-only --out my-guofu.filter
uv run poe2 filter validate my-guofu.filter --json
```

用已有文件时，将 `semi_strict` 换成原 `.filter` 的路径，另取输出文件名。底稿本身可能来自国际服；保留原分级只表示保留作者的判断，不代表取得了国服价格。

在 WeGame「助手设置 → 游戏辅助」关闭「物品掉落过滤」，再从**国服客户端**的设置打开过滤器目录。把自己的 `.filter` 放到该目录顶层，按原相对路径放好自定义音效，在游戏里选择并重载副本。WeGame 会还原其管理的 `WeGameFilters` 目录；使用个人副本可以保留改动。命令行校验后，还需要在实际国服客户端确认载入和声音。[《流放之路：降临》官方过滤器助手说明（17173 转载）](https://news.17173.com/content/09122025/104535435.shtml)

## 国服物价能接到什么程度

| 来源 | 可用范围 | 产品接入建议 |
| --- | --- | --- |
| 腾讯官方市集 | 玩家可登录网页查找国服挂单。本次匿名访问被带到登录页；未找到公开授权给第三方应用读取国服挂单的接口文档。GGG 的角色 API 也未列出腾讯区服。 | 从工具打开官方市集，由玩家查看报价、复制装备。直接查询国服稀有装备挂单和账号角色，需要确认腾讯提供的接口和使用范围。[腾讯市集](https://poe.game.qq.com/trade2) · [GGG 开发文档](https://www.pathofexile.com/developer/docs/reference#characters) |
| POE 通货经济数据库 | 社区 API 的 `GET /api/summary?version=2` 提供国服 PoE2 交易所物品的中英文名、买卖价、单位、异常标记和北京时间。汇总缓存一小时。2026-11-27 匿名读取成功，返回 20 类、559 条，其中 151 条标有异常。 | 适合先验证国服通货过滤分级；保留赛季、采样时间和计价单位。异常、缺失或过期的数据应保留底稿分级。站方声明仅限个人非商业使用，托管网站展示、缓存或分发前需确认授权。该数据源不提供单件稀有装备的可买挂单。[API 文档](https://poecurrency.top/api.html) · [站方使用说明](https://poecurrency.top/) |

目前 poe2brain 的内置实时市集、经济数据和 poe.ninja 榜单来自国际服。国服玩家可以在本地解析中文装备、比较 PoB2 配装、编辑过滤器；价格建议应显示来源、赛季与时间。

想按预算比较多件装备时，先在腾讯市集确认每件的标价，再把 PoB2 可读取的装备文本（英文底材与词缀）、部位、挂单标识和折合崇高的价格放入 JSON 数组，运行 `poe2 trade plan --slot main --offers offers.json --budget 25 --budget 100 --json`。规划器在本地 PoB2 中试穿整套装备，每个预算分别给出选择。国服使用玩家提供的报价。[报价文件示例](../../.agents/skills/poe2brain/references/trade-economy.md#multi-slot-budget-plans)

如需托管国服行情，先向数据提供方确认可用字段、刷新频率、缓存期限与公开展示权。若要直接对接腾讯，可通过 WeGame 开发者联络渠道请求转介《流放之路：降临》团队，分别询问玩家主动分享的角色数据和只读市集数据授权。[数据提供方](https://poecurrency.top/) · [WeGame 开发者联系方式](https://developer.wegame.com/developer/static/faq_cn.html)
