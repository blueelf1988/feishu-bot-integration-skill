<div align="center">

# feishu-bot-integration

**把飞书自建应用机器人，接成你产品里真正能干活的助手。**

推卡片 · @应答 · 私聊 · 按钮回调 · LLM 自由问答 · **智能提醒报告（合并简报卡）** · 一套网关挂多个机器人

</div>

---

## 这是什么

一个 Claude / 豆包办公可用的 Skill（也是可直接读的 SOP），把「飞书企业自建应用机器人」从零接到生产可用：建应用、开能力、配权限、配事件、配卡片回调、配菜单、发版、建群、部署网关、接大模型、做设置页、验收测试、排障。

从 v1.1 起，它还带了一套**智能提醒报告**机制：所有告警先进池子，按固定时段合并成一张卡片，每天最多 3 张——给营销工具接飞书提醒时，这是默认形态，不要一条一条推。

它不是一篇概念介绍，而是**在一套真实客服系统上跑通之后反向沉淀的操作手册**——小C（客服告警 + 对话助手）就是照它配出来的，`scripts/feishu_bot_full.py` 就是线上正在跑的那份网关代码。

## 解决什么问题

飞书开放平台的文档是"能力清单"，不是"操作路径"。真正动手时，卡点往往不在 API，而在这几件小事：

- 权限开了、事件配了，机器人还是不回话 —— 因为**没发版**
- 群里 @ 了没反应 —— 因为群消息**只有被 @ 才会推给机器人**，不是权限问题
- 点了卡片按钮没反应 —— 因为 `chat_id` 在 `event.context.open_chat_id`，不在 `action.chat_id`
- 机器人开始自己跟自己说话 —— 因为没过滤 `sender_type == "app"`
- 第二个产品要配小H，又把整套服务复制了一遍 —— 其实只要在 `FEISHU_APPS_JSON` 加一行
- 想让机器人"会说话"，结果全是固定话术 —— 因为没接 LLM，或者 Key 没被解析到
- 机器人进了外部群，外部客户问一句它就照答 —— 没有设会话范围白名单

这个 Skill 把这些坑一条条标出来了，并给出**可验证的返回码**，而不是"看起来没问题"。

## 能力边界

| 能力 | 支持 | 前置条件 |
|---|---|---|
| 群/单聊推文本、富文本、卡片 | ✅ | 基础权限 `im:message` + `im:message:send_as_bot` |
| 卡片带按钮，点击后回调更新 | ✅ | `card.action.trigger` 回调 |
| 群里被 @ 后回答（含 LLM 自由问答） | ✅ | `im.message.receive_v1` 事件 + 发版 |
| 与用户单聊（含外部用户） | ✅ | 对外共享 + 实名/企业认证 |
| 机器人进外部群 | ✅ | 认证 + 对外共享 + 客户端 ≥ 7.19 |
| 自动建群并拉人 | ✅ | `im:chat:create` + `contact:user.id:readonly` |
| 读群内**所有**消息（不只 @ 它的） | ⚠️ 需高权限 | `im:message.group_msg`，风险见 `references/permissions.md` |
| 撤回/禁言等群管理 | ⚠️ 需高权限 | `im:chat:moderate` |
| 外部群只回固定指令、问答限内部群 | ✅ | `LLM_GROUP_ALLOWED` 白名单，见示例 D |
| 一个群挂多个机器人 | ✅ | 平台允许，各自 app_id 独立 |
| 一个应用挂两套人设（小C + 小H） | ❌ | 一个应用只有一个回调地址与一套菜单，要两个人设就建两个应用、共用一个网关 |

只有两件事必须人工：**实名认证扫码**、**把机器人加进已有群**（API 无法代替）。其余可全自动。

## 快速开始

### 1. 装进你的 Agent

把本仓库放到 Skill 目录即可：

```bash
# Claude Code / 通用 Agent
git clone https://github.com/blueelf1988/feishu-bot-integration-skill.git \
  ~/.claude/skills/feishu-bot-integration

# 豆包办公（本机）
git clone https://github.com/blueelf1988/feishu-bot-integration-skill.git \
  "/Users/<you>/Library/Application Support/Doubao/Default/.doubao/agent_mode/workspace/.user_skills/feishu-bot-integration"
```

然后对它说：「按 feishu-bot-integration 帮我把飞书机器人接进来」。Agent 会读 `SKILL.md` 按章节执行。

### 2. 或者当 SOP 人肉照做

`SKILL.md` 的 13 章就是执行顺序，`references/` 是查表，`scripts/` 是能直接跑的工具。按章节走，每章末尾都有可验证结果。

## 使用方法示例

### 示例 A｜先验证通道，别急着写代码

```bash
export FEISHU_APP_ID=cli_xxxxxxxx
export FEISHU_APP_SECRET=xxxxxxxx
export FEISHU_CHAT_ID=oc_xxxxxxxx

python3 scripts/feishu_send.py chats                       # 机器人现在在哪些群、chat_id 是多少
python3 scripts/feishu_send.py text  $FEISHU_CHAT_ID "通道测试"
python3 scripts/feishu_send.py card  $FEISHU_CHAT_ID "客服日报" "今日 12 封 / 3 待处理 / 1 风险" danger
python3 scripts/feishu_send.py event $FEISHU_CHAT_ID "/help"   # 模拟一条事件，验证网关是否活着
```

四条依次通过，说明「token 通 → 能发文本 → 能发卡片 → 网关能收」，再往下写业务才不会白调。

### 示例 B｜一套网关挂两个机器人（小C + 小H）

`.env` 只加一行，不用新服务、不用改代码：

```json
FEISHU_APPS_JSON={"cli_aaa":{"secret":"...","chat_id":"oc_1","name":"小C"},
                  "cli_bbb":{"secret":"...","chat_id":"oc_2","name":"小H"}}
```

网关按事件头 `header.app_id` 选凭证、按应用缓存 `tenant_access_token`。接第二个产品时：

1. 建应用「小H」→ 开机器人能力 → 开权限（最小集 + `im:chat:create` + `contact:*:readonly`）
2. 发版 1.0.0，让它变成可用状态
3. 告警群：API 新建，或让群成员把它拉进现有群
4. 拿到 `chat_id`，写进 `FEISHU_APPS_JSON`
5. `docker compose up -d --build agent-bot`
6. 事件订阅指向**同一路径** `/feishu/event`，加 `im.message.receive_v1`
7. 发版 1.0.1（事件/回调才生效）
8. 联调：`/health` → 发文本 → 发卡片 → @ 一次 → 点一次按钮

### 示例 C｜让机器人从"固定话术"变成"会说话"

路由顺序固定：**指令优先 → 关键词兜底 → LLM 兜底**。确定性任务交代码，开放问题交模型。

```bash
# Key 解析：用户自己的 → 管理员默认 → 无则回兜底话术
curl -X POST https://bot.example.com/settings \
  -H "X-Admin-Token: $ADMIN_TOKEN" -H 'Content-Type: application/json' \
  -d '{"default":{"api_key":"sk-...","api_base":"https://api.deepseek.com/v1","model":"deepseek-chat"}}'

# 同事绑自己的 Key（额度自负）
curl -X POST https://bot.example.com/settings/me \
  -H "X-User-Identity: email:alice@example.com" -H 'Content-Type: application/json' \
  -d '{"api_key":"sk-..."}'
# → {"ok":true,"using":"own_key"}
```

不想让同事发请求，就用自带设置页：`GET /settings/ui`，填邮箱绑 Key、填管理令牌改默认 Key，改完即时生效。

验收标准：在群里问一句「客户说戒指尺寸偏大要换小一号，帮我写段英文回复」，回出来的是**带品牌口径的实质内容**；如果回"收到，已记录"，说明走了兜底话术，回 `references/llm-gateway.md` 查 Key 解析。

### 示例 D｜外部群只回指令，问答留在内部群

机器人进了外部群，群里任何人都能 @ 它。默认策略：**白名单群和单聊可以用 LLM，其他群只回固定指令**。

```bash
LLM_GROUP_ALLOWED=oc_内部群chatid      # 逗号分隔可多个
LLM_P2P_ALLOWED=true
```

外部群 @ 它问开放问题，回的是：

> 本群仅支持固定指令：/日报、/超时、/风险、/群、/状态。详细问答请到内部群 @我，或直接私聊我。

判断逻辑只有一处（`llm_allowed(chat_id, chat_type)`），不要用"应用默认群"兜底——那个默认群往往正是对外的告警群。`/health` 会回显 `llm_scope`，一眼看清当前策略。

### 示例 E｜卡片按钮真的能改状态

```
用户点按钮
  → 飞书 POST /feishu/event（event_type = card.action.trigger）
    → 取 chat_id 必须用 event.context.open_chat_id（不是 action.chat_id）
      → 3 秒内同步返回 {"toast":{"type":"success","content":"已更新"}}
```

超 3 秒判失败，所以耗时逻辑一律丢进后台任务，先回 toast 再干活。

### 示例 F｜别再一条条推了，合并成一张日报卡

这是给营销工具（品牌增长看板、口碑雷达、EDM、客服台、店铺脚本）接飞书提醒时的**默认做法**。

```
❌ 逐条推：一天 40 条「待审批」「超时」「风险」，第三天被静音
✅ 合并卡：一天 3 张，抬头就是当日数字，点按钮进看板看明细
```

```python
import sys; sys.path.insert(0, "scripts")
from feishu_digest import DigestEngine

eng = DigestEngine(title="口碑雷达", dashboard_url="https://radar.example.com/inbox")

# 业务侧只入池，绝不直接发
eng.enqueue("risk",   key=f"post:{pid}", title="Reddit", level="warn",
            summary="3 条负评集中在「续航」", metric="负面占比 18% ↑6pt", link=url)
eng.enqueue("metric", key="metric:conversion", title="Shopify 转化率",
            summary="近 7 天 1.82%，低于基线 2.35%", metric="↓0.53pt / 7d")

eng.run_forever()   # 容器内常驻，60s 一次 tick；或宿主机 cron 每 5 分钟跑 tick
```

渲染出来是这样：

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

不装 SDK、不写凭证也能先看效果：

```bash
python3 scripts/feishu_digest.py demo                # 渲染预览
python3 scripts/feishu_digest.py status              # 池子 / 今日额度 / 下一时段
python3 scripts/feishu_digest.py add --kind risk --key conv:387 --summary "威胁拒付" --level danger
python3 scripts/feishu_digest.py send                # 合并发一张（第 4 次会被 daily_cap 拦住）
```

三条纪律（违反任何一条，合并就失效）：**只入池不直接发**、**一天最多 3 张**、**同 key 只留最新一条**。设计细节与各工具适配表见 [references/digest-notify.md](references/digest-notify.md)。

## 目录结构

```
feishu-bot-integration/
├── SKILL.md                     # 14 章主 SOP：从选路径到验收矩阵到提醒报告
├── README.md                    # 你正在看的这份
├── references/
│   ├── permissions.md           # 权限清单 + 高权限风险表 + 认证三种路径 + 能力边界
│   ├── gateway-api.md           # token、发消息、卡片 JSON、事件与回调结构
│   ├── llm-gateway.md           # LLM 接入、Key 三层解析、settings 接口、设置页
│   ├── pitfalls.md              # 排障对照表（症状 → 原因 → 修法）
│   └── digest-notify.md         # 智能提醒报告规范：合并卡 / 额度 / 指标口径 / 适配表 / 反模式
└── scripts/
    ├── feishu_send.py           # 推送/测试 CLI：chats / text / card / event
    ├── feishu_bot.py            # 最小网关骨架（约 200 行），快速验证用
    ├── feishu_bot_full.py       # 生产版网关：多应用 + 卡片回调 + 指令 + LLM + settings
    └── feishu_digest.py         # 智能提醒报告引擎：池化 + 时段 + 每日上限 + 去重 + 渲染
examples/
└── marketing_digest_example.py  # 营销工具接入示例（指标异动 / 口碑风险 / 任务完成）
```

## 配置速查

| 变量 | 说明 |
|---|---|
| `FEISHU_APP_ID` / `FEISHU_APP_SECRET` | 单应用模式 |
| `FEISHU_APPS_JSON` | 多应用模式，按 `app_id` 建表，优先于单应用变量 |
| `FEISHU_CHAT_ID` | 默认推送目标群 |
| `FEISHU_VERIFY_TOKEN` | 事件订阅校验 token（可选） |
| `LLM_API_KEY` / `LLM_API_BASE` / `LLM_MODEL` | 默认大模型额度 |
| `SETTINGS_PATH` | settings.json 落盘路径，**必须挂卷**，否则重建即丢 |
| `DIGEST_POOL` | 提醒池 JSON 路径，**必须挂卷**，否则重建当天数字归零 |
| `DIGEST_SLOTS` | 合并发送时段，默认 `09:30,14:00,18:00` |
| `DIGEST_MAX_PER_DAY` | 每天最多几张合并卡，默认 `3`（硬上限，超了不发） |
| `DIGEST_TTL_HOURS` | 同一 key 多久内不重复进卡，默认 `8` |
| `DIGEST_TZ` | 跨天与时段判定时区，默认 `Asia/Shanghai` |
| `DIGEST_TITLE` | 卡片标题前缀，填产品/店铺名 |
| `DASHBOARD_URL` | 卡片按钮跳转地址，留空则不放按钮 |

## 常见坑（完整版见 references/pitfalls.md）

| 症状 | 真因 |
|---|---|
| 配完不生效 | 权限/事件/回调/菜单改完都要**发版** |
| 群里 @ 没反应 | 群消息只有被 @ 才推机器人；未 @ 时它读不到 |
| 按钮点了没反应 | `chat_id` 取错字段；或回调超 3 秒 |
| 机器人刷屏 | 没过滤 `sender_type == "app"` |
| 菜单点了发的是菜单名 | 该版本"发送文字消息"没有内容框，网关要关键词兜底 |
| 群里 @ 永远没反应 | 只开了 `im:message`，没开 `group_at_msg`（收发是两套权限） |
| 外部群进不去 | 未认证 → 对外共享勾选框是 disabled；认证只能本人扫码 |
| 对外共享每次都要重勾 | 它是"应用 + 版本级"，每次发版都要勾 |

## 验收测试矩阵

| # | 测试 | 期望 |
|---|---|---|
| 1 | `GET /health` | `llm:true`、`feishu:true`、`feishu_mode:"app"` |
| 2 | `feishu_send.py text` | 群里有消息，`code:0` |
| 3 | `feishu_send.py card` | 卡片正常渲染，含按钮 |
| 4 | `feishu_send.py event "/help"` | 返回帮助文本 |
| 5 | 群里 @ 问开放问题 | LLM 实质回答（非固定话术） |
| 6 | 点卡片按钮 | 返回 toast，卡片有反馈 |
| 7 | 外部群 @ | 有回复（需认证 + 对外共享 + 已发版） |
| 8 | 绑定个人 Key 后再问 | `using:"own_key"` |
| 9 | `GET /settings/ui` | HTTP 200，可读可写，Key 脱敏 |

## 安全提醒

- Key 一律脱敏回显；`settings.json` 权限 600，不进 Git、不进镜像。
- 明文落盘只是临时方案，上生产前换 Fernet/KMS，或改成"每人自带 Key、服务端不存"。
- 开了 `im:message.group_msg` 就等于把群聊变成可读数据源，服务端必须做群白名单。
- `X-User-Identity` 是自称身份、无强鉴权，仅限内部工具；对外开放要换签名 token 或登录态。

## 更新记录

**v1.1** — 新增「智能提醒报告」（合并简报卡）
- `scripts/feishu_digest.py`：池化 + 固定时段 + 每日硬上限 + 同 key 去重 + 卡片渲染 + CLI（纯标准库）
- `references/digest-notify.md`：设计规范（为什么合并 / 五类信号 / 卡片信息架构 / 额度策略 / 指标口径 / 各工具适配表 / 反模式）
- `examples/marketing_digest_example.py`：营销工具接入示例
- `SKILL.md` 增第 14 章，验收矩阵补 3 条；`.env.example` 补 `DIGEST_*`

**v1.0** — 首次发布
- 14 章接入 SOP（建应用 → 权限 → 事件 → 回调 → 菜单 → 发版 → 建群 → 网关 → LLM → 验收 → 排障）
- 生产版多应用网关 `scripts/feishu_bot_full.py`
- 会话范围白名单 `group_at_msg` 说明

## License

MIT
