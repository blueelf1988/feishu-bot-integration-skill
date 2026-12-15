---
name: feishu-bot-integration
description: 把飞书企业自建应用机器人完整接入自有工具/系统，覆盖建应用、开能力、配权限（含高权限全集与风险）、事件订阅、卡片回调、机器人菜单、发版、建群/入群、服务端多应用网关、LLM 自由问答与 API Key 管理（管理员默认 Key + 用户自助绑 Key）、后台设置页、智能提醒报告（合并简报卡 / 限频 / 指标口径）、测试矩阵与排障。当用户说"把飞书机器人接进来""配小C/小H 机器人""飞书告警推送""推送太频繁了""告警合并成一张卡""给我做每日简报""机器人收不到消息""机器人进外部群""让机器人能自由问答""出一份飞书 Bot 配置 SOP""给营销工具加飞书提醒"时使用。
---

# 飞书机器人接入（通用 SOP）

目标：让一个飞书自建应用机器人具备**推消息（群/单聊）+ 收消息（@/私聊）+ 卡片按钮交互 + LLM 自由问答**，并把这套身份复用到第二个、第三个工具（一套网关挂多个应用）。

只有两件事必须人工：**实名认证扫码**、**把机器人加进已有群**。其余全自动。

## 0. 先选路径

| 需求 | 用什么 | 自动化程度 |
|---|---|---|
| 只往单个群推纯文本 | 群自定义机器人 Webhook | 几乎全自动（URL 需复制一次） |
| 推卡片、带按钮、@ 人、私聊对话、多群复用 | 企业自建应用机器人 | 除认证与进群外全自动 |

有对话或卡片需求，直接走应用机器人，别在 Webhook 上绕。**自定义机器人不是应用**——它在开发者后台没有记录，只在「群设置 → 群机器人」里可见，也没有 App ID。

## 1. 建应用与开能力

1. 打开 https://open.feishu.cn/app → 创建企业自建应用（个人版可选「个人」主体）。
2. 「添加应用能力」→ 机器人 → 添加。
3. 记下 `App ID`；到「凭证与基础信息」点眼睛图标读出 `App Secret`（默认遮罩）。

## 2. 开权限

「权限管理」→「开通权限」→ 搜索 scope → 勾选 → 下一步（数据范围选"与应用可用范围一致"）→ 确定。

最小集：`im:message`、`im:message:send_as_bot`、`im:chat:read`、`im:message.group_at_msg.include_bot:readonly`（**群里 @ 机器人能被收到，靠的就是它**）。

按需加：`im:chat:create`（自动建群）、`contact:user.base:readonly` + `contact:user.id:readonly`（查 open_id、建群拉人、按人绑 Key）、`im:resource`（发图）、`im:chat:readonly`（读群成员）。

**不要顺手开 `im:message.group_msg`（读群内全部消息）**：它能把整个群聊变成你的数据源，属于高权限。只有"监控群内所有发言"这类需求才需要；只是 @ 应答，用 `group_at_msg` 就够了。

> 实测坑：把 `group_msg` 关掉后，如果 `group_at_msg` 没开，群里 @ 机器人会**彻底收不到事件**（事件列表里会出现"请开通以下任一权限"的告警）。两者是互斥的替代关系，关一个必须开另一个。

**高权限全集与风险对照见 [references/permissions.md](references/permissions.md)**——加权限前先看那一页的"风险"列，尤其是 `im:message.group_msg`、`contact:contact:readonly`、`im:chat:moderate`。

## 3. 配事件订阅（收消息）

「事件与回调」→ 事件配置 → 订阅方式 → **将事件发送至开发者服务器** → 请求地址填 `https://<域名>/feishu/event` → 保存。

保存瞬间飞书会 POST 一个 `url_verification`，服务端必须原样返回 `{"challenge": "<值>"}`，否则保存报错。

然后「添加事件」→ 搜 `im.message.receive_v1` → 添加 → 提示框里点「确认开通权限」。

事件配置保存后要**发一次版本**才生效（页面会写"版本发布后生效"）。

## 4. 配卡片回调（按钮，可选）

同页切「回调配置」→ 订阅方式同样填 `https://<域名>/feishu/event` → 保存 → 添加回调 → 勾「卡片回传交互」（`card.action.trigger`）→ 添加。

回调要**同步返回**结果（toast / 卡片更新），超 3 秒判失败。请求结构见 [references/gateway-api.md](references/gateway-api.md)。

## 5. 机器人菜单（可选，提升可用性）

「应用功能 → 机器人」→ 消息卡片/菜单设置里可加 1~3 个入口（如「客服日报」「风险队列」）。

坑：该版本的"发送文字消息"菜单**没有内容输入框**，用户点菜单后发出的是**菜单名称本身**（如"客服日报"）。所以网关必须有**关键词兜底**——收到"客服日报"就当日志指令执行，别指望带参数。

## 6. 对外共享与外部群

发版页有「对外共享」两项：允许进外部群、允许外部用户单聊。

- 未认证时勾选框是灰色 disabled，把鼠标悬停上去会浮出「个人实名认证」按钮，点开是二维码。
- 认证必须本人在手机飞书扫码 + 人脸/银行卡核验，**无法代做**；认证是**人的属性**，一次认证后该账号下所有应用都能开对外共享。
- 认证后勾选，并把"外部用户首次单聊"设为「无需审核」，否则每个外部用户都要你在后台批。
- 外部群里的机器人受同样约束：**只有被 @ 才会收到消息**，且卡片可正常下发（实测外部群 interactive 卡片 code 0）。

## 7. 发版

「版本管理与发布」→ 创建版本 → 版本号自增 → 填更新说明 → 保存 → 确认发布。

个人版**免审**，提交即通过。每改一次权限/事件/回调/菜单都要重新发版才生效——这是最容易漏的一步。应用多时用 `1.0.x` 递增，把"改了哪一项"写进更新说明，排障时能对上。

## 8. 建群与入群

- **自动建群（推荐）**：`POST /open-apis/im/v1/chats?user_id_type=open_id`，body 带 `name`、`description`、`owner_id`、`user_id_list`、`chat_mode=group`、`chat_type=private`、`external=false`。返回的 `chat_id` 即推送地址。
- **进已有群**：只能由群成员在客户端「群设置 → 群机器人 → 添加机器人」操作，API 无法代替。用户做完再回来取 `chat_id`。
- 取 `chat_id`：`GET /open-apis/im/v1/chats` 按群名匹配；外部群带 `"external": true`。
- 同一群可以同时挂多个机器人（小C、小H 可共群），但**一个应用只能有一个事件回调地址**，所以多个机器人靠 `app_id` 区分，不靠群区分。

## 9. 服务端网关（多应用版）

两个模板，按需取：

- [scripts/feishu_bot.py](scripts/feishu_bot.py) — 最小骨架（约 200 行），只做 challenge 回显 + 收发 + 指令路由，适合快速验证。
- [scripts/feishu_bot_full.py](scripts/feishu_bot_full.py) — **生产版参考实现**（小C 在用的同一份代码），含多应用注册表、卡片回调、指令路由、LLM 自由问答、settings 存取与 `/settings/ui`。新工具接入直接复制它，改业务函数即可。

挂 `POST /feishu/event` 即可。

必做六点：

1. `.env` 写 `FEISHU_APPS_JSON`（一张表挂全部机器人），单应用兼容 `FEISHU_APP_ID/SECRET/CHAT_ID`
2. 网关路径与后台填的请求地址逐字符一致
3. 先回 200 再干活（`BackgroundTasks`）
4. 用 `event_id` 去重（飞书会重试）
5. 加密策略保持"明文"；开加密就得自己实现 AES 解密
6. 过滤 `sender_type == "app"`，否则机器人会回自己的消息形成死循环

多应用写法：

```json
FEISHU_APPS_JSON={"cli_xxx":{"secret":"...","chat_id":"oc_...","name":"小C"},
                  "cli_yyy":{"secret":"...","chat_id":"oc_...","name":"小H"}}
```

网关按事件头 `header.app_id` 选凭证、按应用维度缓存 `tenant_access_token`。**新增一个机器人 = 加一行配置，不新增服务、不改代码。**

## 10. 从"固定指令应答"升级到"LLM 自由问答"

固定指令（/日报 /超时 /风险）负责**确定性任务**，LLM 负责**开放问题**（"客户说尺寸偏大要换小一号，帮我写段英文回复"）。路由顺序永远是：**指令命中 → 关键词兜底 → LLM 兜底**。

Key 管理三层优先级（同一套给所有机器人共用，小H 直接复用）：

1. 该用户自己绑的 Key（按 `open_id` 或邮箱身份）
2. 管理员默认 Key（`settings.json` 的 `default`，回落到 `.env`）
3. 都没有 → 回固定话术"未配置模型，请联系管理员"

接口（完整字段与示例见 [references/llm-gateway.md](references/llm-gateway.md)）：

| 接口 | 鉴权 | 用途 |
|---|---|---|
| `GET /health` | 无 | 返回 `llm / llm_model / feishu / feishu_mode`，一眼看是否接上 |
| `GET /settings` | `X-Admin-Token` | 读默认配置 + 用户列表（Key 脱敏） |
| `POST /settings` | `X-Admin-Token` | 改默认 Key / 覆盖某人 Key / `remove_identity` 删人 |
| `GET/POST /settings/me` | `X-User-Identity` | 用户自助绑定自己的 Key |
| `GET /settings/ui` | 页面本身无鉴权，写入靠上面的头 | 零依赖单页设置界面 |

安全要点：Key 一律**脱敏回显**（`sk-7ac3********8e9e`）；`settings.json` 落在挂载卷上（`./agent-bot-data:/app/data`），别放容器内；多环境时 `SETTINGS_PATH` 显式指定；明文落盘是临时方案，上生产前换 Fernet/KMS 加密。

## 10.5 会话范围策略：对外只回指令，问答留在内部

机器人一旦被拉进外部群，群里的**任何人都能 @ 它**。如果此时 LLM 自由问答是开着的，等于把一个未审核的模型回答通道开放给了外部人员——说错价格、承诺赔付、泄露内部口径，都只需要对方问一句。

默认策略（推荐所有对外场景照抄）：

| 会话类型 | 指令（/日报 /超时 /风险 /群 /状态） | LLM 自由问答 |
|---|---|---|
| 白名单群（内部群） | ✅ | ✅ |
| 单聊（p2p） | ✅ | ✅ |
| 其他群（含外部群） | ✅ | ❌ 回固定话术，引导去内部群或私聊 |

实现只有一处判断，别散在业务代码里：

```python
LLM_GROUP_ALLOWED = [c.strip() for c in (os.getenv("LLM_GROUP_ALLOWED") or "").split(",") if c.strip()]
LLM_P2P_ALLOWED = os.getenv("LLM_P2P_ALLOWED", "true").lower() != "false"

def llm_allowed(chat_id: str, chat_type: str) -> bool:
    if chat_type == "p2p":
        return LLM_P2P_ALLOWED
    return chat_id in LLM_GROUP_ALLOWED        # 只认显式白名单，别用"应用默认群"兜底
```

`LLM_GROUP_ALLOWED` 填内部群的 `chat_id`（逗号分隔可多个）。注意两点：

1. **不要用"应用配置里的默认 chat_id"当白名单**——默认群往往正是那个对外告警群，一兜底就把外部群放进来了。
2. 兜底话术要给出路，不能只说"不支持"：`本群仅支持固定指令：/日报 /超时 /风险 /群 /状态。详细问答请到内部群 @我，或直接私聊我。`

`/health` 里回显当前策略，排障时一眼看清：

```json
"llm_scope": {"groups": ["oc_内部群"], "p2p": true, "other_groups": "commands_only"}
```

## 11. 新工具接入清单（以小H 接舆情 Radar 为例）

按顺序做，每步都有可验证的产物：

1. 建应用「小H」→ 开机器人能力 → 记 App ID / Secret
2. 开权限：最小集 + `im:chat:create` + `contact:*:readonly`
3. 发版 1.0.0（先把应用变成可用状态）
4. 用 `scripts/feishu_send.py chats` 确认能列群（token 通了）
5. 决定告警群：新建一个（API 建群）还是复用现有群（人工拉机器人）
6. 拿到 `chat_id`，写进 `FEISHU_APPS_JSON`
7. 重建网关容器（`docker compose up -d --build agent-bot`）
8. 配事件订阅到**同一路径** `/feishu/event`，加 `im.message.receive_v1`
9. 配卡片回调 `card.action.trigger`（要按钮就配）
10. 发版 1.0.1（事件/回调才生效）
11. 联调：`/health` 看 `feishu:true` → 发文本 → 发卡片 → @ 一次 → 点一次按钮
12. 在 Radar 侧接推送：命中负面/高风险时调 `feishu_push.py` 发卡片，正文带原文链接与舆情等级

关键点：**不要为第二个机器人复制一套服务**。网关已经多应用化，复制服务只会带来两套配置、两个回调地址、两倍维护成本。

## 12. 验收测试矩阵

每一步都要有返回码或可见结果，不能"看起来没问题"：

| # | 测试 | 期望 |
|---|---|---|
| 1 | `GET /health` | `llm:true`、`feishu:true`、`feishu_mode:"app"` |
| 2 | `feishu_send.py text <chat_id> "ping"` | 群里出现消息，API `code:0` |
| 3 | `feishu_send.py card <chat_id> 标题 正文` | 卡片正常渲染（含按钮） |
| 4 | `feishu_send.py event <chat_id> "/help"` | 机器人回帮助文本 |
| 5 | 群里 @ 机器人问一个开放问题 | 返回 LLM 生成的实质回答（不是固定话术） |
| 6 | 点卡片按钮 | 返回 `toast`，页面/卡片有反馈 |
| 7 | 外部群里 @ 机器人 | 有回复（需已认证 + 对外共享 + 已发版） |
| 8 | `POST /settings/me` 绑 Key 后再问 | 返回 `using:"own_key"`，回答走个人额度 |
| 9 | `GET /settings/ui` | HTTP 200，能读能写，Key 脱敏 |
| 10 | 内部群 @ 问开放问题 | 返回 LLM 实质回答 |
| 11 | 外部群 @ 问同一个问题 | 返回固定指令清单，不走模型 |
| 12 | `feishu_digest.py add` 同 key 连入 3 次 | `status` 仍为 1 条，`hits=3` |
| 13 | `feishu_digest.py send` 连发 4 次 | 第 4 次返回 `daily_cap`，群里只有 3 张卡 |
| 14 | 次日首次 `status` | `sent_today` 归零，`slots_done` 清空 |

第 5 条是分水岭：如果回答像"收到，已记录"这种模板话术，说明 LLM 没接上，回第 10 节查 Key 解析。

## 13. 高频坑

完整对照表见 [references/pitfalls.md](references/pitfalls.md)，最常踩的六条：

- 改完配置不发版 = 不生效
- 群消息只有被 @ 时才推给机器人（不是权限问题）
- 外部群与内部群的 `chat_id` 不同，别复用
- 机器人菜单的"发送文字消息"没有内容输入框，点击发的是**菜单名称**，网关要按关键词兜底
- 卡片回调的 `chat_id` 在 `event.context.open_chat_id`，取 `action.chat_id` 拿不到
- 机器人会收到自己发的消息，必须按 `sender_type == "app"` 过滤，否则死循环刷屏
- 只开 `im:message` 不开 `group_at_msg`：任务能发不能收，群里 @ 永远没反应
- 外部群默认允许任何人 @ 机器人，LLM 不设白名单等于把模型开放给外部

## 14. 智能提醒报告（营销工具默认推送形态）

**如果你的工具会"主动告诉人点什么"，默认就该走这一节，而不是一条一条 push。**

逐条推的结局是固定的：第一周新鲜，第二周嫌吵，第三周静音，然后所有告警一起失效。合并卡牺牲一点实时性，换来的是"每天都有人看"。

### 14.1 三条纪律

1. **只入池，不直接发**。业务代码里禁止出现 `send_card`，一律 `enqueue`。
2. **一天最多 3 张，时段固定**。超了返回 `daily_cap`，不发送，留到下一个时段。
3. **同 key 只留最新一条**。同一封邮件、同一个 SKU、同一场活动，反复触发就是一张卡的 `hits` 加一。

### 14.2 五类信号

| kind | 分区 | 进什么 |
|---|---|---|
| `risk` | 风险与投诉 | 拒付、律师函、KOL 公开吐槽、店铺被限流 |
| `metric` | 指标异动 | 转化率跌破基线、ROAS 环比跌、差评率超阈值 |
| `backlog` | 待办积压 | 待审草稿、待回工单、待审素材的数量与最老时长 |
| `channel` | 通道异常 | 数据 3 小时没更新、EDM 退信率超限、API 401 |
| `task` | 任务完成 | 周报生成完、活动发完、批量上架完成 |

### 14.3 卡片长什么样

```
🟥 口碑雷达 · 12-14 18:00 · 风险 3 · 指标异动 2 · 待办 1
风险与投诉 3 条
· r/smartrings 3 条负评集中在「续航」  `负面占比 18% ↑6pt`  [查看]
指标异动 2 条
· Shopify 转化率 · 近 7 天 1.82%，低于基线 2.35%  `↓0.53pt / 7d`
待办积压 1 条
· 待审批草稿 · 286 份积压，今日新增 12  `积压 3.4 天`
[打开看板]
每天最多 3 张 · 固定时段 09:30 / 14:00 / 18:00 · 数据截至 18:00
```

标题只放数字不放结论；每条一行；每区最多 6–8 条，超出写"另有 N 条，进看板"；脚注必须写清额度和数据截止时间。

### 14.4 直接复用 `scripts/feishu_digest.py`

纯标准库，无第三方依赖，一个类搞定池化 + 时段 + 上限 + 去重 + 渲染：

```python
import sys; sys.path.insert(0, "scripts")
from feishu_digest import DigestEngine

eng = DigestEngine(title="口碑雷达", dashboard_url="https://radar.example.com/inbox")

eng.enqueue("risk", key=f"post:{pid}", title="Reddit", level="warn",
            summary="3 条负评集中在「续航」", metric="负面占比 18% ↑6pt",
            link=post_url)

eng.run_forever()          # 容器内常驻；或 cron 每 5 分钟跑 `feishu_digest.py tick`
```

CLI 自测（不需要凭证）：

```bash
python3 scripts/feishu_digest.py demo      # 看渲染效果
python3 scripts/feishu_digest.py status    # 池子 / 今日额度 / 下一个时段
python3 scripts/feishu_digest.py add --kind risk --key conv:387 --summary "威胁拒付" --level danger
python3 scripts/feishu_digest.py send      # 手动合并发一张（仍受每日上限约束）
```

### 14.5 指标口径（报告可信度的全部）

- **窗口**：`近 7 天` / `近 24h` / `本周至今`，不写"下降"了事
- **对比对象**：`1.82% vs 基线 2.35%`，而不是裸的 `-0.53pt`
- **样本量下限**：n < 10 不下结论，写"样本不足，仅记录"
- **阈值判定**：`abs(delta) >= 阈值` 或 `z-score >= 2`，阈值放配置不写死

口径改了必须在脚注说明，否则第二天就有人拿旧数来对账。

### 14.6 验收

- `demo` 渲染分区与数字正确
- 同 key 连入 3 次 → `status` 里仍是一条，`hits=3`
- 发一张后池子清空、`sent_today +1`
- 连发第 4 次返回 `{"reason": "daily_cap"}`
- 次日 `status` 自动归零（按 `DIGEST_TZ`）
- 池子文件在挂载卷上，容器重启后当天数字不丢

完整设计说明、各工具适配表、反模式清单见 [references/digest-notify.md](references/digest-notify.md)。

## 参考

- [references/permissions.md](references/permissions.md) — 权限清单（含高权限风险）、免审规则、申请路径
- [references/gateway-api.md](references/gateway-api.md) — token、发消息、卡片 JSON、事件与回调结构
- [references/llm-gateway.md](references/llm-gateway.md) — LLM 接入、Key 分层、settings 接口与设置页
- [references/pitfalls.md](references/pitfalls.md) — 排障对照表
- [references/digest-notify.md](references/digest-notify.md) — 智能提醒报告设计规范（合并卡 / 额度 / 指标口径 / 各工具适配 / 反模式）
- [scripts/feishu_digest.py](scripts/feishu_digest.py) — 合并简报引擎（池化 + 时段 + 每日上限 + 去重 + 渲染），营销工具默认复用
- [examples/marketing_digest_example.py](examples/marketing_digest_example.py) — 营销工具接入示例（指标异动 / 口碑风险 / 任务完成）
- [scripts/feishu_send.py](scripts/feishu_send.py) — 推送/测试 CLI
- [scripts/feishu_bot.py](scripts/feishu_bot.py) — 最小网关骨架
- [scripts/feishu_bot_full.py](scripts/feishu_bot_full.py) — 生产版网关（多应用 + 卡片 + LLM + settings），直接复用
