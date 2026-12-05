#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""飞书机器人网关模板（FastAPI）。

挂载方式（目标服务已有 FastAPI app 时）:

    from feishu_bot import router
    app.include_router(router)

独立运行:

    uvicorn feishu_bot:router_app --host 0.0.0.0 --port 8000

环境变量:
    FEISHU_APP_ID / FEISHU_APP_SECRET     必填
    FEISHU_APP_SECRET                     凭证页点眼睛读出
    FEISHU_VERIFY_TOKEN                   可选，填了会校验 header.token
    BOT_NAME                              默认"小C"
    FEISHU_GATEWAY_URL                    仅测试用

设计要点:
    1. 先回 200 再处理（BackgroundTasks），飞书 3 秒超时
    2. event_id 去重，保留 2 小时
    3. sender_type == "app" 直接丢弃，避免自问自答
    4. 卡片回调的 chat_id 在 event.context.open_chat_id
"""
import json
import os
import re
import threading
import time
import urllib.request

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request

API = os.environ.get("FEISHU_API_BASE", "https://open.feishu.cn/open-apis").rstrip("/")
APP_ID = os.environ.get("FEISHU_APP_ID", "")
APP_SECRET = os.environ.get("FEISHU_APP_SECRET", "")
VERIFY_TOKEN = os.environ.get("FEISHU_VERIFY_TOKEN", "")
BOT_NAME = os.environ.get("BOT_NAME", "小C")

router = APIRouter()
_TOKEN = {"value": "", "exp": 0.0}
_SEEN: dict[str, float] = {}
_LOCK = threading.Lock()


def http(method, url, body=None, headers=None):
    data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def token():
    if _TOKEN["value"] and time.time() < _TOKEN["exp"] - 300:
        return _TOKEN["value"]
    r = http("POST", f"{API}/auth/v3/tenant_access_token/internal",
             {"app_id": APP_ID, "app_secret": APP_SECRET})
    if r.get("code") != 0:
        raise RuntimeError(f"feishu token error: {r}")
    _TOKEN["value"] = r["tenant_access_token"]
    _TOKEN["exp"] = time.time() + int(r.get("expire", 7200))
    return _TOKEN["value"]


def send_text(chat_id: str, text: str):
    http("POST", f"{API}/im/v1/messages?receive_id_type=chat_id",
         {"receive_id": chat_id, "msg_type": "text",
          "content": json.dumps({"text": text}, ensure_ascii=False)},
         {"Authorization": f"Bearer {token()}"})


def seen_once(event_id: str) -> bool:
    if not event_id:
        return False
    now = time.time()
    with _LOCK:
        for k, v in list(_SEEN.items()):
            if now - v > 7200:
                _SEEN.pop(k, None)
        if event_id in _SEEN:
            return True
        _SEEN[event_id] = now
    return False


def extract_text(message: dict) -> str:
    mtype = message.get("message_type", "")
    try:
        c = json.loads(message.get("content") or "{}")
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
        t = "\n".join("".join(s.get("text", "") for s in line) for line in (c.get("content") or []))
    else:
        return ""
    return re.sub(r"@_user_\d+", " ", t).strip()


HELP = f"""我是{BOT_NAME}。可用指令：
/帮助  这份说明
/日报  今日概览
/状态  通道自检
也可以直接问我问题。"""


def route_text(text: str) -> str:
    """把这里换成你自己的业务逻辑（查库、调 LLM、发卡片）。"""
    low = text.lower()
    if any(k in low for k in ("/帮助", "/help", "帮助", "能做什么")):
        return HELP
    if any(k in text for k in ("/状态", "自检")) or "/status" in low:
        return f"在线 ✅\n应用：{APP_ID}\n时间：{time.strftime('%Y-%m-%d %H:%M:%S')}"
    return f"收到：{text}\n（业务逻辑待接入）"


def handle_message(event: dict):
    sender = event.get("sender") or {}
    if (sender.get("sender_type") or "") == "app":
        return
    msg = event.get("message") or {}
    chat_id = msg.get("chat_id")
    text = extract_text(msg)
    if not chat_id or not text:
        return
    try:
        send_text(chat_id, route_text(text))
    except Exception as exc:  # noqa: BLE001
        print(f"[feishu-bot] reply failed: {exc}", flush=True)


def handle_card(action: dict):
    ctx = action.get("context") or {}
    chat_id = ctx.get("open_chat_id") or ""
    cmd = ((action.get("action") or {}).get("value") or {}).get("cmd") or ""
    if chat_id and cmd == "status":
        send_text(chat_id, f"在线 ✅ {time.strftime('%H:%M:%S')}")
        return {"toast": {"type": "success", "content": "已刷新"}}
    return {"toast": {"type": "info", "content": "该按钮未绑定动作"}}


@router.post("/feishu/event")
async def feishu_event(req: Request, background: BackgroundTasks):
    body = await req.json()
    if body.get("type") == "url_verification":
        return {"challenge": body.get("challenge", "")}
    header = body.get("header") or {}
    if VERIFY_TOKEN and header.get("token") and header.get("token") != VERIFY_TOKEN:
        raise HTTPException(status_code=401, detail="bad token")
    if "encrypt" in body:
        print("[feishu-bot] 收到加密载荷，请在后台关闭加密或自行实现解密", flush=True)
        return {"code": 0}
    etype = header.get("event_type", "")
    if etype == "im.message.receive_v1" and not seen_once(header.get("event_id", "")):
        background.add_task(handle_message, body.get("event") or {})
        return {"code": 0}
    if etype == "card.action.trigger":
        return handle_card(body.get("event") or {})
    return {"code": 0}
