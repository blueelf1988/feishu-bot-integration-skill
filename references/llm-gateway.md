# LLM 接入与 Key 管理

目标：机器人从"关键词命中才回固定话术"升级为"能自由回答业务问题"，同时让**管理员一把 Key 全员可用、同事各自绑自己的 Key**。

## 1. Key 解析顺序

```
用户自己的 Key（settings.users[identity]）
  → 管理员默认 Key（settings.default → .env 的 LLM_API_KEY）
    → 无：回固定话术「未配置模型，请联系管理员」
```

`identity` 建议用 `open_id`（飞书天然唯一）或 `email:<邮箱>`（人能记住，适合后台页面）。同一个人从群聊和私聊进来要能映射到同一个 identity，否则会出现"群里能用自己 Key、私聊又走默认 Key"。

## 2. settings.json 结构

```json
{
  "llm": {
    "default": {
      "api_base": "https://api.deepseek.com/v1",
      "api_key": "sk-...",
      "model": "deepseek-chat"
    },
    "users": {
      "email:alice@example.com": {
        "api_base": "https://api.deepseek.com/v1",
        "api_key": "sk-...",
        "model": "deepseek-chat",
        "label": "Alice"
      }
    }
  },
  "updated_at": 1796483400
}
```

落盘位置由 `SETTINGS_PATH` 指定，**必须在挂载卷上**（`./agent-bot-data:/app/data`），否则重建容器即丢。

## 3. 接口

### GET /health

无鉴权，用来一眼判断接入状态：

```json
{"ok":true,"llm":true,"llm_model":"deepseek-chat","feishu":true,"feishu_mode":"app"}
```

`llm:false` 说明 Key 没读到（查 `.env` / settings.json / 容器环境变量）。

### GET /settings（管理员）

```bash
curl -s https://<host>/settings -H "X-Admin-Token: <token>"
```

返回默认配置（Key 脱敏）+ 用户列表 + `effective_default_key`（是否走了 .env 兜底）。

### POST /settings（管理员）

```bash
# 改默认 Key
curl -X POST https://<host>/settings -H "X-Admin-Token: <token>" \
  -H 'Content-Type: application/json' \
  -d '{"default":{"api_key":"sk-...","api_base":"https://api.deepseek.com/v1","model":"deepseek-chat"}}'

# 覆盖某人的 Key
-d '{"user":{"identity":"email:a@b.com","api_key":"sk-...","model":"deepseek-chat","label":"A"}}'

# 删除某人（离职清额度）
-d '{"remove_identity":"email:a@b.com"}'
```

### GET/POST /settings/me（普通用户）

```bash
curl -X POST https://<host>/settings/me \
  -H "X-User-Identity: email:alice@example.com" \
  -H 'Content-Type: application/json' \
  -d '{"api_key":"sk-...","api_base":"https://api.deepseek.com/v1","model":"deepseek-chat"}'
# → {"ok":true,"using":"own_key"}
```

`X-User-Identity` 是**自称身份**，没有真实鉴权。内部工具可接受（谁泄露谁负责），对外开放前必须换成 Chatwoot 登录态、签名 token 或一次性绑定码。

### GET /settings/ui

零依赖单页：身份区（管理令牌 / 我的邮箱，存 localStorage）→ 我的 Key（DeepSeek/OpenAI/Moonshot/通义预设）→ 默认 Key（仅管理员）→ 当前状态（脱敏 JSON）。页面本身不校验，写入靠请求头。

## 4. 调用实现（OpenAI 兼容）

```python
def _llm_chat(text: str, identity: str) -> str:
    conf = resolve_llm(identity)          # 用户 → 默认 → None
    if not conf:
        return "未配置模型，请联系管理员在设置页绑定 API Key。"
    body = json.dumps({
        "model": conf["model"],
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": text},
        ],
        "temperature": 0.3,
    }).encode()
    req = urllib.request.Request(
        conf["api_base"].rstrip("/") + "/chat/completions",
        data=body,
        headers={"Authorization": "Bearer " + conf["api_key"],
                 "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())["choices"][0]["message"]["content"].strip()
```

要点：`timeout` 必须设（飞书回调 3 秒就判失败，LLM 调用要走 `BackgroundTasks` 异步）；`temperature` 0.2~0.4，客服口径要稳不要飘；`system prompt` 里写清品牌口径、语言、不能承诺的事（价格、赔付、时效）。

## 4.5 会话范围白名单（强烈建议）

LLM 兜底之前必须先判断"这个会话配不配用模型"：

```
指令命中 → 命中就执行
  → 未命中：llm_allowed() ? LLM : 固定指令清单
```

```python
def llm_allowed(chat_id, chat_type):
    if chat_type == "p2p":
        return LLM_P2P_ALLOWED          # 单聊默认放行
    return chat_id in LLM_GROUP_ALLOWED # 只认显式白名单
```

- 白名单只放内部群；外部群、临时群、客户群一律 commands_only。
- 不要拿"应用默认 chat_id"兜底：默认群通常就是对外的告警群。
- 兜底话术要给出路（"详细问答请到内部群 @我，或私聊我"），否则外部用户会反复试。
- `/health` 回显策略，方便远程确认：

```json
"llm_scope": {"groups": ["oc_xxx"], "p2p": true, "other_groups": "commands_only"}
```

## 5. 路由顺序

```
收到消息 → 去重（event_id）→ 过滤 sender_type=="app" → 清洗 @ 占位符
  → 指令路由（/日报 /超时 /风险 /群 /状态，及菜单名关键词兜底）
    → 未命中：LLM 兜底
```

指令优先于 LLM：确定性任务交给代码，别让模型去"理解"该发日报。

## 6. 测试

```bash
# 容器内直调，不经过飞书
docker exec <bot-container> python -c "import app;print(app._llm_chat('用一句话说明换货政策','fs:test'))"

# 走完整事件链路（会真的发到群里）
python3 scripts/feishu_send.py event <chat_id> "客户说尺寸偏大要换小一号，帮我写段英文回复"
```

看回答是不是"实质内容"：出现品牌口径、具体动作，说明通了；出现"收到，已记录"，说明走了兜底话术。

## 7. 安全与合规

- Key 一律脱敏回显（保留前 6 后 4）。
- `settings.json` 权限 600，不进 Git，不进镜像。
- 明文落盘是临时方案：上生产前用 Fernet（对称密钥放 KMS 或宿主 keyring）或直接换成"每人用自己 Key、服务端不存"的模式。
- 记录调用日志时只记 `identity + model + token 数`，不记 Key、不记完整对话。
- 多人共用一个默认 Key 时，在回答页脚标注"由默认额度回答"，避免额度纠纷。
