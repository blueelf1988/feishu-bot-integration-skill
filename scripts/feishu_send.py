#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""飞书机器人推送/测试 CLI（通用）。

用法:
  python3 feishu_send.py chats
  python3 feishu_send.py text  <chat_id> "内容"
  python3 feishu_send.py card  <chat_id> "标题" "正文" [danger|warn|info|ok]
  python3 feishu_send.py event <chat_id> "/help"      # 模拟 im.message.receive_v1
  python3 feishu_send.py cardcb <chat_id> daily       # 模拟 card.action.trigger

凭证来源（按优先级）:
  1) 环境变量 FEISHU_APP_ID / FEISHU_APP_SECRET / FEISHU_GATEWAY_URL
  2) --env 指定的 .env 文件（默认会尝试 ./.env .../../.env）
"""
import json
import os
import sys
import urllib.request

API = os.environ.get("FEISHU_API_BASE", "https://open.feishu.cn/open-apis").rstrip("/")
ENV = {}


def load_env(path=None):
    cands = [path] if path else [".env", os.path.join("..", ".env"),
                                 os.path.join(os.path.expanduser("~"), "circul-support-agent", ".env")]
    for p in cands:
        if p and os.path.exists(p):
            for line in open(p, encoding="utf-8"):
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                ENV[k.strip()] = v.strip().strip('"').strip("'")
            return p
    return None


def g(k, d=""):
    return os.environ.get(k) or ENV.get(k, d)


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
    r = http("POST", f"{API}/auth/v3/tenant_access_token/internal",
             {"app_id": g("FEISHU_APP_ID"), "app_secret": g("FEISHU_APP_SECRET")})
    if r.get("code") != 0:
        sys.exit(f"取 token 失败: {r}")
    return r["tenant_access_token"]


def card_json(title, body, level="info"):
    color = {"info": "blue", "ok": "green", "warn": "orange", "danger": "red"}.get(level, "blue")
    return {
        "config": {"wide_screen_mode": True},
        "header": {"template": color, "title": {"tag": "plain_text", "content": title}},
        "elements": [
            {"tag": "div", "text": {"tag": "lark_md", "content": body}},
            {"tag": "note", "elements": [{"tag": "plain_text", "content": "feishu-send"}]},
        ],
    }


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    env_path = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--env=")), None)
    load_env(env_path)
    if not args:
        sys.exit(__doc__)
    cmd = args[0]
    tk = token()

    if cmd == "chats":
        r = http("GET", f"{API}/im/v1/chats?page_size=20", None, {"Authorization": f"Bearer {tk}"})
        for c in (r.get("data") or {}).get("items", []):
            print(f"{c.get('chat_id')}  {'外部' if c.get('external') else '内部'}  {c.get('name')}")
        return

    if cmd in ("text", "card"):
        chat = args[1]
        if cmd == "text":
            payload = {"receive_id": chat, "msg_type": "text",
                       "content": json.dumps({"text": args[2]}, ensure_ascii=False)}
        else:
            level = args[4] if len(args) > 4 else "info"
            payload = {"receive_id": chat, "msg_type": "interactive",
                       "content": json.dumps(card_json(args[2], args[3], level), ensure_ascii=False)}
        r = http("POST", f"{API}/im/v1/messages?receive_id_type=chat_id", payload,
                 {"Authorization": f"Bearer {tk}"})
        print(r.get("code"), r.get("msg"), (r.get("data") or {}).get("message_id"))

    elif cmd in ("event", "cardcb"):
        gw = g("FEISHU_GATEWAY_URL", "https://bot.119-28-58-44.sslip.io/feishu/event")
        chat, text = args[1], (args[2] if len(args) > 2 else "/help")
        if cmd == "event":
            body = {"schema": "2.0",
                    "header": {"event_id": f"cli-{os.getpid()}-{int(__import__('time').time())}",
                               "event_type": "im.message.receive_v1", "token": ""},
                    "event": {"sender": {"sender_id": {"open_id": "ou_cli"}, "sender_type": "user"},
                              "message": {"message_id": "om_cli", "chat_id": chat, "chat_type": "group",
                                          "message_type": "text",
                                          "content": json.dumps({"text": text}, ensure_ascii=False)}}}
        else:
            body = {"schema": "2.0",
                    "header": {"event_id": f"cli-cb-{os.getpid()}", "event_type": "card.action.trigger",
                               "token": ""},
                    "event": {"operator": {"open_id": "ou_cli"},
                              "action": {"value": {"cmd": text}, "tag": "button"},
                              "context": {"open_chat_id": chat}}}
        print(http("POST", gw, body))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
