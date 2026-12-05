"""飞书机器人网关 · 生产版参考实现（已实测）
来源：Circul Support Agent 的 agent-bot，含多应用注册表、事件/卡片回调、指令路由、
LLM 自由问答、settings 存取与 /settings/ui 设置页。可直接改业务函数后复用。

依赖：fastapi uvicorn
运行：uvicorn app:app --host 0.0.0.0 --port 8000
配置：见同目录 ../SKILL.md 与 ../references/llm-gateway.md
"""

"""
Support-Desk AI 分拣服务
接收 Chatwoot Agent Bot 的 webhook 事件：
  1. 物流查询：消息里含订单号 / 邮箱能匹配到已发货订单 -> 直接自动回复追踪链接（不经过大模型）
  2. 其他来信：调用大模型做 8 类分类 + 情绪 + 风险等级 -> 回写标签、自定义属性、内部摘要
  3. 风险等级为高或需要人工 -> 会话状态改为 open 并指派；其余保持 pending 供客服确认草稿
本服务只起草，不发送任何非自动回复类的客户消息。
"""
import hashlib
import hmac
import json
import os
import re
import time
import urllib.request
from typing import Any

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request

app = FastAPI(title="feishu-agent-bot")

CW_URL = os.environ["CHATWOOT_BASE_URL"].rstrip("/")
CW_PUBLIC = os.getenv("CHATWOOT_PUBLIC_URL", "https://your-chatwoot.example.com").rstrip("/")
CW_TOKEN = os.environ["CHATWOOT_API_TOKEN"]
ACCOUNT_ID = os.environ["CHATWOOT_ACCOUNT_ID"]
LLM_BASE = os.getenv("LLM_API_BASE", "https://api.deepseek.com/v1").rstrip("/")
LLM_KEY = os.environ.get("LLM_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "deepseek-chat")
SHOPIFY_DOMAIN = os.getenv("SHOPIFY_STORE_DOMAIN", "")
SHOPIFY_TOKEN = os.getenv("SHOPIFY_ACCESS_TOKEN", "")
FEISHU_WEBHOOK = os.getenv("FEISHU_WEBHOOK_URL", "")
FEISHU_APP_ID = os.getenv("FEISHU_APP_ID", "")
FEISHU_APP_SECRET = os.getenv("FEISHU_APP_SECRET", "")
FEISHU_CHAT_ID = os.getenv("FEISHU_CHAT_ID", "")
FEISHU_API = os.getenv("FEISHU_API_BASE", "https://open.feishu.cn/open-apis").rstrip("/")
AGENT_BOT_SECRET = os.getenv("AGENT_BOT_HMAC_SECRET", "")

# ---- 后台设置存储（settings.json）：默认 LLM + 每个用户自己的 Key ----
SETTINGS_PATH = os.getenv("SETTINGS_PATH", "/app/data/settings.json")
SETTINGS_ADMIN_TOKEN = os.getenv("SETTINGS_ADMIN_TOKEN", "") or AGENT_BOT_SECRET


def load_settings() -> dict:
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {"llm": {"default": {}, "users": {}}}


def save_settings(data: dict) -> None:
    os.makedirs(os.path.dirname(SETTINGS_PATH), exist_ok=True)
    tmp = f"{SETTINGS_PATH}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, SETTINGS_PATH)


def resolve_llm(identity: str | None = None) -> tuple[str, str, str]:
    """返回 (api_base, api_key, model)。用户自己配了 Key 就优先用用户 Key，否则用默认。"""
    st = load_settings().get("llm") or {}
    conf = {}
    users = st.get("users") or {}
    if identity and isinstance(users, dict):
        conf = users.get(identity) or {}
    if not conf.get("api_key"):
        conf = st.get("default") or {}
    base = (conf.get("api_base") or LLM_BASE).rstrip("/")
    key = conf.get("api_key") or LLM_KEY
    model = conf.get("model") or LLM_MODEL
    return base, key, model


def mask(key: str) -> str:
    if not key:
        return ""
    return key[:4] + "*" * 8 + key[-4:] if len(key) > 12 else "***"

LABELS = ["物流查询", "发货延迟", "换货", "退款", "尺寸更换", "产品技术", "差评与红人", "其他"]
RISK_KEYWORDS = ["refund", "dispute", "chargeback", "complaint", "review", "influencer", "lawyer", "bbb"]
ORDER_RE = re.compile(r"#?(\d{4,8})")

# 未配置大模型时的规则兜底：按关键词粗分 8 类，保证“转人工”前也有可读标签
KEYWORD_LABELS = [
    ("退款", ["refund", "chargeback", "money back", "cancel order", "cancellation"]),
    ("物流查询", ["track", "tracking", "shipment", "shipping", "delivery", "where is my order", "order status"]),
    ("发货延迟", ["delay", "delayed", "late", "not shipped", "not yet shipped", "still not"]),
    ("尺寸更换", ["size", "sizing", "too big", "too small", "too large", "too tight", "doesn't fit", "fit"]),
    ("换货", ["exchange", "replace", "replacement", "swap", "wrong item"]),
    ("产品技术", ["technical", "connect", "app", "sync", "pair", "firmware", "charging", "battery", "sensor", "update", "not working"]),
    ("差评与红人", ["review", "rating", "influencer", "collab", "ambassador", "creator", "affiliate", "ugc"]),
]

SYSTEM_PROMPT = (
    "你是电商客服分拣助手。根据客户来信输出 JSON："
    '{"label": "%s 之一, "sentiment": "负|中|正", "risk": "高|中|低", '
    '"needs_human": true|false, "summary": "不超过60字的中文摘要"}。'
    "退款、纠纷、差评、红人、法律威胁、情绪强烈时 risk 为高且 needs_human 为 true。"
    "只输出 JSON。" % "|".join(LABELS)
)


def http_json(method: str, url: str, body: Any = None, headers: dict | None = None) -> Any:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read()
        return json.loads(raw) if raw else {}


def cw(method: str, path: str, body: Any = None) -> Any:
    return http_json(method, f"{CW_URL}/api/v1/accounts/{ACCOUNT_ID}{path}", body,
                     {"api_access_token": CW_TOKEN})


def cw_quiet(method: str, path: str, body: Any = None) -> Any:
    """回写失败不中断整条分类（例如 Chatwoot 侧瞬时 15s 超时）。"""
    try:
        return cw(method, path, body)
    except Exception as exc:  # noqa: BLE001
        print(f"[cw] {method} {path} failed: {exc}", flush=True)
        return None


def rule_classify(text: str) -> str:
    t = text.lower()
    for label, kws in KEYWORD_LABELS:
        if any(k in t for k in kws):
            return label
    return "其他"


def llm_classify(text: str, identity: str | None = None) -> dict:
    _base, _key, _model = resolve_llm(identity)
    if not _key:
        label = rule_classify(text)
        neg = any(w in text.lower() for w in ["refund", "chargeback", "dispute", "complaint", "bad", "horrible",
                                              "awful", "angry", "frustrated", "wrong", "broken", "damaged"])
        return {"label": label, "sentiment": "负" if neg else "中", "risk": "中",
                "needs_human": True, "summary": f"规则分拣（未配置大模型）：{label}"}
    resp = http_json("POST", f"{_base}/chat/completions", {
        "model": _model,
        "temperature": 0,
        "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                     {"role": "user", "content": text[:4000]}],
    }, {"Authorization": f"Bearer {_key}"})
    content = resp["choices"][0]["message"]["content"]
    return json.loads(content[content.find("{"): content.rfind("}") + 1])


def shopify_lookup(email: str | None, order_number: str | None) -> dict | None:
    """只读查询：返回最近的已发货订单及追踪链接。"""
    if not (SHOPIFY_DOMAIN and SHOPIFY_TOKEN):
        return None
    query = "query($q:String!){orders(first:1,query:$q){nodes{name displayFulfillmentStatus totalPriceSet{shopMoney{amount}} fulfillments(first:1){nodes{trackingInfo(first:1){number url}}}}}}"
    term = f"email:{email}" if email else f"name:{order_number}"
    try:
        resp = http_json("POST", f"https://{SHOPIFY_DOMAIN}/admin/api/2026-01/graphql.json",
                         {"query": query, "variables": {"q": term}},
                         {"X-Shopify-Access-Token": SHOPIFY_TOKEN})
        nodes = resp.get("data", {}).get("orders", {}).get("nodes") or []
        return nodes[0] if nodes else None
    except Exception:
        return None


# 多应用注册表：{app_id: {"secret","chat_id","name"}}
# 通过 FEISHU_APPS_JSON 配置，例如
# {"cli_aaa":{"secret":"x","chat_id":"oc_1","name":"小C"},
#  "cli_bbb":{"secret":"y","chat_id":"oc_2","name":"小H"}}
def _load_apps() -> dict:
    raw = os.getenv("FEISHU_APPS_JSON", "").strip()
    if raw:
        try:
            data = json.loads(raw)
            if isinstance(data, dict) and data:
                return {k: {"secret": v.get("secret", ""), "chat_id": v.get("chat_id", ""),
                            "name": v.get("name", "bot")} for k, v in data.items()}
        except Exception as exc:  # noqa: BLE001
            print(f"[feishu] FEISHU_APPS_JSON 解析失败: {exc}", flush=True)
    if FEISHU_APP_ID and FEISHU_APP_SECRET:
        return {FEISHU_APP_ID: {"secret": FEISHU_APP_SECRET, "chat_id": FEISHU_CHAT_ID,
                                "name": os.getenv("BOT_NAME", "小C")}}
    return {}


FEISHU_APPS = _load_apps()
_TOKENS: dict[str, dict] = {}


def feishu_token(app_id: str | None = None) -> str:
    """按应用取 tenant_access_token，各自缓存到过期前 5 分钟。"""
    aid = app_id or next(iter(FEISHU_APPS), "")
    cfg = FEISHU_APPS.get(aid)
    if not cfg:
        raise RuntimeError(f"unknown feishu app: {aid}")
    slot = _TOKENS.setdefault(aid, {"value": "", "exp": 0.0})
    if slot["value"] and time.time() < slot["exp"] - 300:
        return slot["value"]
    resp = http_json("POST", f"{FEISHU_API}/auth/v3/tenant_access_token/internal",
                     {"app_id": aid, "app_secret": cfg["secret"]})
    if resp.get("code") != 0:
        raise RuntimeError(f"feishu token error({aid}): {resp}")
    slot["value"] = resp["tenant_access_token"]
    slot["exp"] = time.time() + int(resp.get("expire", 7200))
    return slot["value"]


def feishu_card(title: str, body: str, level: str = "info") -> dict:
    color = {"info": "blue", "warn": "orange", "danger": "red", "ok": "green"}.get(level, "blue")
    return {
        "config": {"wide_screen_mode": True},
        "header": {"template": color, "title": {"tag": "plain_text", "content": title}},
        "elements": [
            {"tag": "div", "text": {"tag": "lark_md", "content": body}},
            {"tag": "hr"},
            {
                "tag": "action",
                "actions": [{
                    "tag": "button",
                    "text": {"tag": "plain_text", "content": "打开工作台"},
                    "url": f"{CW_PUBLIC}/app/login",
                    "type": "primary",
                }],
            },
            {"tag": "note", "elements": [{"tag": "plain_text", "content": "Circul Support Agent · 小C"}]},
        ],
    }


def feishu_send(title: str, body: str, level: str = "info") -> bool:
    """优先用飞书应用机器人（可发卡片、可 @），退回到自定义机器人 Webhook。"""
    if FEISHU_APP_ID and FEISHU_APP_SECRET and FEISHU_CHAT_ID:
        try:
            token = feishu_token()
            http_json(
                "POST",
                f"{FEISHU_API}/im/v1/messages?receive_id_type=chat_id",
                {
                    "receive_id": FEISHU_CHAT_ID,
                    "msg_type": "interactive",
                    "content": json.dumps(feishu_card(title, body, level), ensure_ascii=False),
                },
                {"Authorization": f"Bearer {token}"},
            )
            return True
        except Exception as exc:  # noqa: BLE001
            print(f"[feishu] app push failed: {exc}", flush=True)
    if FEISHU_WEBHOOK:
        try:
            http_json("POST", FEISHU_WEBHOOK,
                      {"msg_type": "text", "content": {"text": f"{title}\n{body}"}})
            return True
        except Exception as exc:  # noqa: BLE001
            print(f"[feishu] webhook push failed: {exc}", flush=True)
    return False


def feishu_alert(text: str) -> None:
    if FEISHU_WEBHOOK or (FEISHU_APP_ID and FEISHU_APP_SECRET and FEISHU_CHAT_ID):
        feishu_send("🔴 客服风险提醒", text, level="danger")


@app.get("/health")
def health():
    return {
        "ok": True,
        "time": int(time.time()),
        "llm": bool(LLM_KEY),
        "llm_model": LLM_MODEL,
        "shopify": bool(SHOPIFY_DOMAIN and SHOPIFY_TOKEN),
        "feishu": bool(
            (FEISHU_APP_ID and FEISHU_APP_SECRET and FEISHU_CHAT_ID) or FEISHU_WEBHOOK
        ),
        "feishu_mode": "app" if (FEISHU_APP_ID and FEISHU_APP_SECRET and FEISHU_CHAT_ID) else (
            "webhook" if FEISHU_WEBHOOK else "off"),
    }


@app.post("/webhook")
async def webhook(req: Request):
    raw = await req.body()
    if AGENT_BOT_SECRET:
        ts = req.headers.get("X-Chatwoot-Timestamp", "")
        sig = req.headers.get("X-Chatwoot-Signature", "")
        if not ts or not sig:
            raise HTTPException(status_code=401, detail="missing signature")
        expected = "sha256=" + hmac.new(AGENT_BOT_SECRET.encode(), f"{ts}.".encode() + raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, sig):
            raise HTTPException(status_code=401, detail="invalid signature")
    try:
        payload = json.loads(raw)
    except Exception:
        raise HTTPException(status_code=400, detail="invalid json")
    if payload.get("event") != "message_created":
        return {"ignored": payload.get("event")}
    conv = payload.get("conversation") or {}
    conv_id = conv.get("id")
    content = (payload.get("content") or "").strip()
    sender = payload.get("sender") or {}
    email = sender.get("email") or ((conv.get("contact") or {}).get("email"))
    mt = payload.get("message_type")
    incoming = mt in (0, "0", "incoming")
    if not conv_id or not incoming or not content:
        return {"ignored": "not incoming"}

    # 1) 物流查询：确定性规则，不走大模型
    m = ORDER_RE.search(content)
    order = shopify_lookup(email, m.group(1) if m else None)
    tracking = None
    try:
        tracking = order["fulfillments"]["nodes"][0]["trackingInfo"][0]
    except Exception:
        tracking = None
    if order and tracking and tracking.get("url"):
        text = f"Hi, your order {order['name']} has shipped. Track it here: {tracking['url']}"
        cw_quiet("POST", f"/conversations/{conv_id}/messages",
                 {"content": text, "message_type": "outgoing", "private": False})
        cw_quiet("POST", f"/conversations/{conv_id}/labels", {"labels": ["物流查询"]})
        cw_quiet("POST", f"/conversations/{conv_id}/custom_attributes",
                 {"custom_attributes": {"risk_level": "低", "order_number": order["name"], "tracking_url": tracking["url"]}})
        cw_quiet("PATCH", f"/conversations/{conv_id}", {"status": "resolved"})
        return {"handled": "wismo_auto_reply", "conversation": conv_id}

    # 2) 其他来信：大模型分拣
    try:
        result = llm_classify(content)
    except Exception as exc:
        result = {"label": "其他", "sentiment": "中", "risk": "中", "needs_human": True, "summary": f"分拣失败：{exc}"}
    lowered = content.lower()
    keyword_hit = [k for k in RISK_KEYWORDS if k in lowered]
    if keyword_hit:
        result["risk"] = "高"
        result["needs_human"] = True

    cw_quiet("POST", f"/conversations/{conv_id}/labels", {"labels": [result["label"]]})
    cw_quiet("POST", f"/conversations/{conv_id}/custom_attributes", {"custom_attributes": {
        "category": result["label"], "sentiment": result["sentiment"],
        "risk_level": result["risk"], "needs_human": str(result["needs_human"]).lower()}})
    cw_quiet("POST", f"/conversations/{conv_id}/messages", {
        "content": f"[AI 分拣] {result['label']}｜情绪 {result['sentiment']}｜风险 {result['risk']}｜{result['summary']}",
        "message_type": "activity", "private": True})

    if result["risk"] == "高":
        feishu_alert(f"【客服风险提醒】会话 #{conv_id}｜{result['label']}｜风险 高\n{result['summary']}\n{CW_URL}/app/accounts/{ACCOUNT_ID}/conversations/{conv_id}")
    if result["needs_human"]:
        cw_quiet("PATCH", f"/conversations/{conv_id}", {"status": "open"})
    return {"handled": "classified", "conversation": conv_id, "result": result}


# ============================================================
# 飞书机器人对话网关（事件订阅 im.message.receive_v1）
# ============================================================
import threading  # noqa: E402

FEISHU_VERIFY_TOKEN = os.getenv("FEISHU_VERIFY_TOKEN", "")
BOT_NAME = os.getenv("BOT_NAME", "小C")
_SEEN: dict[str, float] = {}
_SEEN_LOCK = threading.Lock()


def _seen_once(event_id: str) -> bool:
    """飞书会重试，按 event_id 去重；保留最近 1000 条、2 小时。"""
    if not event_id:
        return False
    now = time.time()
    with _SEEN_LOCK:
        for k, v in list(_SEEN.items()):
            if now - v > 7200:
                _SEEN.pop(k, None)
        if event_id in _SEEN:
            return True
        _SEEN[event_id] = now
        if len(_SEEN) > 1000:
            for k, _ in sorted(_SEEN.items(), key=lambda kv: kv[1])[:200]:
                _SEEN.pop(k, None)
    return False


def feishu_reply(chat_id: str, text: str, app_id: str | None = None) -> None:
    token = feishu_token(app_id)
    http_json(
        "POST",
        f"{FEISHU_API}/im/v1/messages?receive_id_type=chat_id",
        {"receive_id": chat_id, "msg_type": "text", "content": json.dumps({"text": text}, ensure_ascii=False)},
        {"Authorization": f"Bearer {token}"},
    )


def _extract_text(message: dict) -> str:
    mtype = message.get("message_type", "")
    raw = message.get("content") or "{}"
    try:
        c = json.loads(raw)
    except Exception:
        return ""
    if mtype == "text":
        t = c.get("text", "")
    elif mtype == "post":
        parts = []
        for line in (c.get("content") or []):
            for seg in line:
                if seg.get("tag") in ("text", "a"):
                    parts.append(seg.get("text", ""))
        t = " ".join(parts)
    else:
        t = ""
    # 去掉 @ 占位符
    return re.sub(r"@_user_\d+", " ", t).strip()


HELP_TEXT = """我是 Circul 的运营助理「小C」，能做的事：

· /日报 —— 当前客服工单概览
· /超时 —— 超过 24h 未处理工单
· /风险 —— 高风险会话
· /群 —— 我在哪些群里（含 chat_id）
· /状态 —— 机器人通道自检
· 直接说话 —— 我会按 Circul 客服口径回答

外部群提示：我只能读到你 @ 我 的那条消息，看不到其它聊天内容。"""


def _cmd_daily() -> str:
    data = cw("GET", "/conversations?status=open")
    payload = (data.get("data") or data).get("payload") or []
    meta = (data.get("data") or data).get("meta") or {}
    pend = cw("GET", "/conversations?status=pending")
    ppayload = (pend.get("data") or pend).get("payload") or []
    pmeta = (pend.get("data") or pend).get("meta") or {}
    now = int(time.time())
    hits = [c for c in payload + ppayload
            if now - int(c.get("waiting_since") or c.get("last_activity_at") or c.get("created_at") or 0) > 86400]
    return (f"📊 Circul 客服日报\n"
            f"打开中：{meta.get('all_count', len(payload))}（未分配 {meta.get('unassigned_count', 0)}）\n"
            f"待处理：{pmeta.get('all_count', len(ppayload))}\n"
            f"超 24h：{len(hits)}")


def _cmd_overdue() -> str:
    now = int(time.time())
    lines = []
    for st in ("open", "pending"):
        d = cw("GET", f"/conversations?status={st}")
        for c in (d.get("data") or d).get("payload") or []:
            w = int(c.get("waiting_since") or c.get("last_activity_at") or c.get("created_at") or 0)
            h = (now - w) / 3600.0
            if h > 24:
                email = ((c.get("meta") or {}).get("sender") or {}).get("email", "?")
                lines.append(f"#{c.get('id')} {email} 已等 {h:.0f}h")
    if not lines:
        return "✅ 没有超过 24 小时的工单。"
    return "⏰ 超时工单：\n" + "\n".join(lines[:15])


def _cmd_risk() -> str:
    d = cw("GET", "/conversations?status=open")
    payload = (d.get("data") or d).get("payload") or []
    hi = [c for c in payload
          if str((c.get("custom_attributes") or {}).get("risk_level", "")) == "高"]
    if not hi:
        return "✅ 当前打开中的会话没有高风险。"
    return "🔴 高风险会话：\n" + "\n".join(
        f"#{c.get('id')}｜{(c.get('custom_attributes') or {}).get('category', '')}｜{((c.get('meta') or {}).get('sender') or {}).get('email', '?')}"
        for c in hi[:15])


def _cmd_groups() -> str:
    d = http_json("GET", f"{FEISHU_API}/im/v1/chats?page_size=20",
                  None, {"Authorization": f"Bearer {feishu_token()}"})
    items = (d.get("data") or {}).get("items") or []
    if not items:
        return "我目前不在任何群里。"
    return "我所在的群：\n" + "\n".join(
        f"· {c.get('name')}（{'外部' if c.get('external') else '内部'}）\n  chat_id: {c.get('chat_id')}"
        for c in items)


def _llm_chat(text: str, identity: str | None = None) -> str:
    _base, _key, _model = resolve_llm(identity)
    if not _key:
        return ("（还没配置大模型 Key，只能回固定指令）\n\n" + HELP_TEXT)
    sys_prompt = (
        "你是「小C」，Circul 智能戒指品牌的客服运营助理，服务对象是内部同事和项目合作方。"
        "回答要短、具体、可执行，中文为主，涉及客户回复时给英文话术。"
        "不确定的信息不要编，直接说不确定并建议查 Chatwoot 工作台。"
    )
    resp = http_json("POST", f"{_base}/chat/completions", {
        "model": _model,
        "temperature": 0.3,
        "messages": [{"role": "system", "content": sys_prompt},
                     {"role": "user", "content": text[:2000]}],
    }, {"Authorization": f"Bearer {_key}"})
    return resp["choices"][0]["message"]["content"].strip()


def handle_feishu_message(event: dict, app_id: str | None = None) -> None:
    msg = event.get("message") or {}
    sender = event.get("sender") or {}
    if (sender.get("sender_type") or "") == "app":
        return
    open_id = ((sender.get("sender_id") or {}).get("open_id") or "")
    identity = f"fs:{open_id}" if open_id else None
    chat_id = msg.get("chat_id")
    text = _extract_text(msg)
    if not chat_id or not text:
        return
    low = text.lower()
    try:
        if any(k in low for k in ("/帮助", "/help", "帮助", "能做什么")):
            reply = HELP_TEXT
        elif any(k in text for k in ("/日报", "日报", "工单概览")) or "/daily" in low:
            reply = _cmd_daily()
        elif any(k in text for k in ("/超时", "超时", "超时工单")) or "/overdue" in low:
            reply = _cmd_overdue()
        elif any(k in text for k in ("/风险", "风险", "高风险")) or "/risk" in low:
            reply = _cmd_risk()
        elif any(k in text for k in ("/群", "我所在的群", "chat_id")) or "/chat" in low:
            reply = _cmd_groups()
        elif any(k in text for k in ("/状态", "自检")) or "/status" in low:
            reply = (f"机器人通道：{('app' if FEISHU_APP_ID else 'off')}\n"
                     f"Chatwoot：{CW_URL}\n"
                     f"大模型：{LLM_MODEL if LLM_KEY else '未配置'}")
        else:
            reply = _llm_chat(text, identity)
    except Exception as exc:  # noqa: BLE001
        reply = f"出错了：{exc}"
    try:
        feishu_reply(chat_id, reply, app_id)
    except Exception as exc:  # noqa: BLE001
        print(f"[feishu-bot] reply failed: {exc}", flush=True)


def card_action(action: dict) -> dict:
    """卡片按钮点击：跑对应指令，把结果作为新消息发回会话。"""
    ctx = action.get("context") or {}
    value = action.get("value") or {}
    cmd = (value.get("cmd") or (action.get("action") or {}).get("value", {}).get("cmd") or "").strip()
    chat_id = (ctx.get("open_chat_id") or action.get("chat_id") or "").strip()
    mapping = {"daily": _cmd_daily, "overdue": _cmd_overdue, "risk": _cmd_risk,
               "groups": _cmd_groups}
    if cmd not in mapping or not chat_id:
        return {"toast": {"type": "info", "content": "该按钮暂未绑定动作"}}
    try:
        feishu_reply(chat_id, mapping[cmd]())
    except Exception as exc:  # noqa: BLE001
        return {"toast": {"type": "error", "content": f"执行失败：{exc}"}}
    return {"toast": {"type": "success", "content": "已更新"}}


@app.post("/feishu/event")
async def feishu_event(req: Request, background: BackgroundTasks):
    body = await req.json()
    # 1) 配置回调地址时的挑战校验
    if body.get("type") == "url_verification":
        return {"challenge": body.get("challenge", "")}
    # 2) 明文事件（未开加密）
    header = body.get("header") or {}
    if FEISHU_VERIFY_TOKEN and header.get("token") and header.get("token") != FEISHU_VERIFY_TOKEN:
        raise HTTPException(status_code=401, detail="bad token")
    if "encrypt" in body:
        print("[feishu-bot] encrypted payload not supported; turn off encryption", flush=True)
        return {"code": 0}
    etype = header.get("event_type", "")
    eid = header.get("event_id", "")
    if etype == "im.message.receive_v1" and not _seen_once(eid):
        background.add_task(handle_feishu_message, body.get("event") or {})
        return {"code": 0}
    if etype == "card.action.trigger":
        return card_action(body.get("event") or {})
    return {"code": 0}


# ============================================================
# 后台设置：LLM 默认 Key + 每个用户自己的 Key
# ============================================================
def _require_admin(req: Request) -> None:
    if not SETTINGS_ADMIN_TOKEN:
        raise HTTPException(status_code=503, detail="SETTINGS_ADMIN_TOKEN 未配置")
    if (req.headers.get("x-admin-token") or "") != SETTINGS_ADMIN_TOKEN:
        raise HTTPException(status_code=403, detail="需要管理员令牌")


@app.get("/settings")
def get_settings(req: Request):
    """管理员：看默认配置与所有用户（Key 已脱敏）。"""
    _require_admin(req)
    st = load_settings()
    llm = st.get("llm") or {}
    users = {k: {**v, "api_key": mask(v.get("api_key", ""))}
             for k, v in (llm.get("users") or {}).items()}
    default = dict(llm.get("default") or {})
    default["api_key"] = mask(default.get("api_key", ""))
    return {
        "llm": {"default": default, "users": users,
                "effective_default_key": bool((llm.get("default") or {}).get("api_key") or LLM_KEY)},
        "feishu_apps": {k: {"name": v["name"], "chat_id": v["chat_id"]} for k, v in FEISHU_APPS.items()},
        "settings_path": SETTINGS_PATH,
    }


@app.get("/settings/ui")
async def settings_ui():
    """后台设置页（单文件，前端调用 /settings 与 /settings/me）。"""
    from fastapi.responses import HTMLResponse
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "settings_ui.html")
    try:
        with open(path, encoding="utf-8") as f:
            return HTMLResponse(f.read())
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="settings_ui.html 未部署")


@app.post("/settings")
async def post_settings(req: Request):
    """管理员：写默认 LLM 配置 / 覆盖某个用户的 Key。"""
    _require_admin(req)
    body = await req.json()
    st = load_settings()
    llm = st.setdefault("llm", {"default": {}, "users": {}})
    if isinstance(body.get("default"), dict):
        cur = llm.setdefault("default", {})
        for k in ("api_base", "api_key", "model"):
            if body["default"].get(k):
                cur[k] = body["default"][k]
    if isinstance(body.get("user"), dict) and body["user"].get("identity"):
        u = body["user"]
        conf = llm.setdefault("users", {}).setdefault(u["identity"], {})
        for k in ("api_base", "api_key", "model", "label"):
            if u.get(k):
                conf[k] = u[k]
    if isinstance(body.get("remove_identity"), str):
        (llm.get("users") or {}).pop(body["remove_identity"], None)
    st["updated_at"] = int(time.time())
    save_settings(st)
    return {"ok": True, "default_set": bool((llm.get("default") or {}).get("api_key"))}


@app.post("/settings/me")
async def post_settings_me(req: Request):
    """普通用户：绑定/更新自己的 LLM Key（头部 X-User-Identity 标识身份）。"""
    identity = (req.headers.get("x-user-identity") or "").strip()
    if not identity:
        raise HTTPException(status_code=400, detail="缺少 X-User-Identity")
    body = await req.json()
    st = load_settings()
    llm = st.setdefault("llm", {"default": {}, "users": {}})
    conf = llm.setdefault("users", {}).setdefault(identity, {})
    for k in ("api_base", "api_key", "model", "label"):
        if body.get(k):
            conf[k] = body[k]
    st["updated_at"] = int(time.time())
    save_settings(st)
    has_default = bool((llm.get("default") or {}).get("api_key") or LLM_KEY)
    return {"ok": True, "using": "own_key" if conf.get("api_key") else ("default_key" if has_default else "none")}


@app.get("/settings/me")
def get_settings_me(req: Request):
    """普通用户：看自己当前用的是谁的 Key。"""
    identity = (req.headers.get("x-user-identity") or "").strip()
    st = load_settings()
    llm = st.get("llm") or {}
    mine = ((llm.get("users") or {}).get(identity) or {})
    has_default = bool((llm.get("default") or {}).get("api_key") or LLM_KEY)
    return {
        "identity": identity,
        "own_key": mask(mine.get("api_key", "")),
        "model": mine.get("model") or LLM_MODEL,
        "using": "own_key" if mine.get("api_key") else ("default_key" if has_default else "none"),
    }
