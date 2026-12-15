#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""飞书「智能提醒报告」引擎 —— 营销工具的默认推送形态。

一句话：所有提醒先进池子，按固定时段合并成一张卡片，每天有硬上限。
而不是"每发生一件事就推一条"。

用法
  python3 feishu_digest.py demo                      # 只看渲染结果，不发
  python3 feishu_digest.py status                    # 池子 / 额度 / 下一个时段
  python3 feishu_digest.py add --kind risk --key conv:387 \
      --summary "客户威胁拒付，需今天回" --metric "退款率 4.1% ↑1.2pt"
  python3 feishu_digest.py send [--override]         # 立刻合并发一张
  python3 feishu_digest.py tick                      # 到点才发（cron 每 5 分钟跑这个）
  python3 feishu_digest.py loop                      # 常驻进程版，内部 60s 一次 tick

凭证
  FEISHU_APP_ID / FEISHU_APP_SECRET / FEISHU_CHAT_ID
  多应用时可用 FEISHU_APPS_JSON（格式见 README），本脚本取第一个应用。
  也接受 --env=/path/to/.env。

配置（都可选，括号内为默认）
  DIGEST_POOL       池子文件（/app/data/notify_pool.json）
  DIGEST_SLOTS      时段（09:30,14:00,18:00）
  DIGEST_MAX_PER_DAY 每天最多几张（3）
  DIGEST_TTL_HOURS  同一 key 多久内不重复进卡（8）
  DIGEST_TZ         时区（Asia/Shanghai）
  DIGEST_TITLE      卡片标题前缀（品牌名，如「Circul 客服」「口碑雷达」）
  DASHBOARD_URL     按钮跳转地址（没有就不放按钮）
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import urllib.request
from datetime import datetime

try:
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None

API = os.environ.get("FEISHU_API_BASE", "https://open.feishu.cn/open-apis").rstrip("/")

# ---------------------------------------------------------------- 类型定义
# kind → (分区名, 每区最多显示几条, 排序权重)
KIND_META = {
    "risk": ("风险与投诉", 8, 0),
    "metric": ("指标异动", 6, 1),
    "backlog": ("待办积压", 6, 2),
    "channel": ("通道异常", 4, 3),
    "task": ("任务完成", 6, 4),
    "ops": ("其他提醒", 4, 5),
}
LEVEL_EMOJI = {"danger": "🟥", "warn": "🟧", "info": "🟦", "ok": "🟩"}


def _now_tz(tz_name: str) -> datetime:
    if ZoneInfo:
        try:
            return datetime.now(ZoneInfo(tz_name))
        except Exception:
            pass
    return datetime.now()


def _load_env(path: str | None = None) -> None:
    cands = [path] if path else [".env", os.path.join("..", ".env")]
    for p in cands:
        if p and os.path.exists(p):
            for line in open(p, encoding="utf-8"):
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
            return


# ---------------------------------------------------------------- 发送
_TOKEN = {"value": "", "exp": 0.0, "app": ""}


def _http(method: str, url: str, body=None, headers=None, timeout: int = 20) -> dict:
    data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def _credentials() -> tuple[str, str, str]:
    raw = os.environ.get("FEISHU_APPS_JSON") or ""
    if raw.strip():
        try:
            apps = json.loads(raw)
            aid, cfg = next(iter(apps.items()))
            return aid, cfg.get("secret", ""), cfg.get("chat_id", "")
        except Exception:
            pass
    return (os.environ.get("FEISHU_APP_ID", ""),
            os.environ.get("FEISHU_APP_SECRET", ""),
            os.environ.get("FEISHU_CHAT_ID", ""))


def tenant_token() -> str:
    aid, secret, _ = _credentials()
    if not aid or not secret:
        raise RuntimeError("缺 FEISHU_APP_ID / FEISHU_APP_SECRET")
    if _TOKEN["value"] and _TOKEN["app"] == aid and time.time() < _TOKEN["exp"] - 300:
        return _TOKEN["value"]
    r = _http("POST", f"{API}/auth/v3/tenant_access_token/internal",
              {"app_id": aid, "app_secret": secret})
    if r.get("code") != 0:
        raise RuntimeError(f"取 token 失败: {r}")
    _TOKEN.update({"value": r["tenant_access_token"], "app": aid,
                   "exp": time.time() + int(r.get("expire", 7200))})
    return _TOKEN["value"]


def card_json(title: str, body: str, level: str = "info",
              buttons: list | None = None, footer: str = "") -> dict:
    color = {"info": "blue", "ok": "green", "warn": "orange", "danger": "red"}.get(level, "blue")
    els = [{"tag": "div", "text": {"tag": "lark_md", "content": body}}]
    if buttons:
        els.append({"tag": "hr"})
        els.append({"tag": "action", "actions": [
            {"tag": "button", "type": "primary", "url": b["url"],
             "text": {"tag": "plain_text", "content": b["text"]}}
            for b in buttons if b.get("url") and b.get("text")]})
    if footer:
        els.append({"tag": "note", "elements": [{"tag": "plain_text", "content": footer}]})
    return {"config": {"wide_screen_mode": True},
            "header": {"template": color, "title": {"tag": "plain_text", "content": title}},
            "elements": els}


def send_card(title: str, body: str, level: str = "info",
              buttons: list | None = None, footer: str = "", chat_id: str | None = None) -> bool:
    _, _, default_chat = _credentials()
    chat = chat_id or default_chat
    if not chat:
        raise RuntimeError("缺 FEISHU_CHAT_ID（或 --chat=oc_xxx）")
    r = _http("POST", f"{API}/im/v1/messages?receive_id_type=chat_id",
              {"receive_id": chat, "msg_type": "interactive",
               "content": json.dumps(card_json(title, body, level, buttons, footer),
                                     ensure_ascii=False)},
              {"Authorization": f"Bearer {tenant_token()}"})
    if r.get("code") != 0:
        raise RuntimeError(f"发送失败: {r.get('code')} {r.get('msg')}")
    return True


# ---------------------------------------------------------------- 引擎
class DigestEngine:
    """池化 + 时段 + 每日上限 + 去重。所有工具共用这一套。"""

    def __init__(self, pool_path: str | None = None, slots: list | None = None,
                 max_per_day: int | None = None, ttl_hours: float | None = None,
                 tz: str | None = None, title: str | None = None,
                 dashboard_url: str | None = None, chat_id: str | None = None,
                 sender=send_card):
        self.path = pool_path or os.environ.get("DIGEST_POOL", "/app/data/notify_pool.json")
        raw = ",".join(slots) if slots else os.environ.get("DIGEST_SLOTS", "09:30,14:00,18:00")
        self.slots = [s.strip() for s in raw.split(",") if len(s.strip()) == 5 and ":" in s.strip()]
        self.max_per_day = int(max_per_day or os.environ.get("DIGEST_MAX_PER_DAY", "3"))
        self.ttl_hours = float(ttl_hours or os.environ.get("DIGEST_TTL_HOURS", "8"))
        self.tz = tz or os.environ.get("DIGEST_TZ", "Asia/Shanghai")
        self.title = title or os.environ.get("DIGEST_TITLE", "简报")
        self.dashboard_url = dashboard_url or os.environ.get("DASHBOARD_URL", "")
        self.chat_id = chat_id or os.environ.get("FEISHU_CHAT_ID", "")
        self.sender = sender
        self._lock = threading.Lock()
        self.state = self._load()

    # ---------- 状态 ----------
    def _blank(self) -> dict:
        return {"items": [], "sent_today": 0, "day": "", "slots_done": [],
                "last_flush": 0.0, "last_keys": {}}

    def _load(self) -> dict:
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
        except Exception:
            return self._blank()
        base = self._blank()
        base.update({k: d.get(k, base[k]) for k in base})
        base["items"] = d.get("items") or []
        return base

    def _save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = f"{self.path}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.state, f, ensure_ascii=False)
            os.replace(tmp, self.path)
        except Exception as exc:  # noqa: BLE001
            print(f"[digest] 保存池子失败: {exc}", file=sys.stderr)

    def _rollover(self) -> None:
        today = _now_tz(self.tz).strftime("%Y-%m-%d")
        if self.state.get("day") != today:
            self.state.update({"day": today, "sent_today": 0, "slots_done": [], "last_keys": {}})

    # ---------- 入池 ----------
    def enqueue(self, kind: str, key: str, summary: str = "", title: str = "",
                level: str = "info", metric: str = "", link: str = "",
                dedupe: bool = True) -> dict:
        """同 key 只留最新一条；ttl 内已经发过的 key 直接丢弃，避免同一件事每个时段都报一遍。"""
        kind = kind if kind in KIND_META else "ops"
        with self._lock:
            self._rollover()
            if dedupe and key:
                last = float((self.state.get("last_keys") or {}).get(key) or 0)
                if last and (time.time() - last) < self.ttl_hours * 3600:
                    return {"ok": True, "skipped": "recently_sent", "key": key}
                for it in self.state["items"]:
                    if it.get("key") == key:
                        it.update({"summary": summary or it.get("summary", ""),
                                   "metric": metric or it.get("metric", ""),
                                   "link": link or it.get("link", ""),
                                   "level": level or it.get("level", "info"),
                                   "ts": int(time.time()),
                                   "hits": int(it.get("hits") or 1) + 1})
                        self._save()
                        return {"ok": True, "updated": key, "hits": it["hits"]}
            item = {"key": key, "kind": kind, "title": title, "summary": summary[:200],
                    "metric": metric[:120], "link": link, "level": level,
                    "ts": int(time.time()), "hits": 1}
            self.state["items"].append(item)
            self.state["items"] = self.state["items"][-200:]
            self._save()
            return {"ok": True, "queued": key, "pooled": len(self.state["items"])}

    # ---------- 渲染 ----------
    def render(self, items: list | None = None) -> tuple[str, str, str]:
        items = list(items if items is not None else self.state["items"])
        if not items:
            return "", "", "info"
        groups: dict[str, list] = {}
        for it in sorted(items, key=lambda x: (KIND_META.get(x.get("kind"), KIND_META["ops"])[2],
                                               -int(x.get("ts") or 0))):
            groups.setdefault(it.get("kind", "ops"), []).append(it)

        lines: list[str] = []
        for kind, rows in groups.items():
            name, cap, _ = KIND_META.get(kind, KIND_META["ops"])
            lines.append(f"**{name} {len(rows)} 条**")
            for r in rows[:cap]:
                bits = [r.get("title") or "", r.get("summary") or ""]
                body = " · ".join([b for b in bits if b])
                if r.get("metric"):
                    body += f"  `{r['metric']}`"
                if r.get("hits", 1) > 1:
                    body += f"（×{r['hits']}）"
                link = r.get("link")
                lines.append(f"· {body}" + (f" [查看]({link})" if link else ""))
            if len(rows) > cap:
                lines.append(f"· 另有 {len(rows) - cap} 条，进看板看全量")
            lines.append("")

        head = []
        for kind, rows in groups.items():
            head.append(f"{KIND_META.get(kind, KIND_META['ops'])[0].replace('与投诉', '').replace('提醒', '')} {len(rows)}")
        level = "danger" if any(r.get("level") == "danger" for r in items) else \
                ("warn" if any(r.get("level") in ("warn", "danger") for r in items) else "info")
        slot = _now_tz(self.tz).strftime("%m-%d %H:%M")
        title = f"{LEVEL_EMOJI[level]} {self.title} · {slot}" + (f" · {' · '.join(head)}" if head else "")
        return title, "\n".join(lines).strip(), level

    def footer(self) -> str:
        return (f"每天最多 {self.max_per_day} 张 · 固定时段 {' / '.join(self.slots)} · "
                f"数据截至 {_now_tz(self.tz).strftime('%H:%M')} · 明细进看板")

    # ---------- 发送 ----------
    def flush(self, force: bool = False, reason: str = "manual", override: bool = False) -> dict:
        with self._lock:
            self._rollover()
            items = list(self.state["items"])
            if not items:
                return {"ok": True, "sent": 0, "reason": "empty"}
            if not override and self.state["sent_today"] >= self.max_per_day:
                return {"ok": True, "sent": 0, "reason": "daily_cap",
                        "sent_today": self.state["sent_today"], "max_per_day": self.max_per_day}
            title, body, level = self.render(items)
            buttons = [{"text": "打开看板", "url": self.dashboard_url}] if self.dashboard_url else []
            try:
                self.sender(title, body, level, buttons, self.footer(), self.chat_id or None)
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "sent": 0, "error": str(exc)}
            now = time.time()
            keys = {i.get("key") for i in items if i.get("key")}
            self.state["last_keys"].update({k: now for k in keys})
            self.state["items"] = []
            self.state["sent_today"] += 1
            self.state["last_flush"] = now
            if reason.startswith("slot:"):
                self.state["slots_done"].append(reason.split(":", 1)[1])
            self._save()
            return {"ok": True, "sent": len(items), "title": title, "reason": reason}

    def next_slot(self) -> str | None:
        now = _now_tz(self.tz)
        done = set(self.state.get("slots_done") or [])
        for s in self.slots:
            if s in done:
                continue
            h, m = s.split(":")
            slot_dt = now.replace(hour=int(h), minute=int(m), second=0, microsecond=0)
            if slot_dt > now:
                return s
        return None

    def tick(self, window_s: int = 600) -> dict:
        """到点（或刚过点 10 分钟内）且今天没发过这个时段 → 合并发一张。"""
        with self._lock:
            self._rollover()
            items = list(self.state["items"])
        if not items:
            return {"ok": True, "sent": 0, "reason": "empty"}
        if self.state["sent_today"] >= self.max_per_day:
            return {"ok": True, "sent": 0, "reason": "daily_cap"}
        now = _now_tz(self.tz)
        done = set(self.state.get("slots_done") or [])
        for s in self.slots:
            if s in done:
                continue
            h, m = s.split(":")
            slot_dt = now.replace(hour=int(h), minute=int(m), second=0, microsecond=0)
            if 0 <= (now - slot_dt).total_seconds() <= window_s:
                return self.flush(force=True, reason=f"slot:{s}")
        return {"ok": True, "sent": 0, "reason": "not_due", "next_slot": self.next_slot()}

    def run_forever(self, interval: int = 60) -> None:
        while True:
            try:
                print(self.tick(), flush=True)
            except Exception as exc:  # noqa: BLE001
                print(f"[digest] tick failed: {exc}", file=sys.stderr, flush=True)
            time.sleep(interval)

    # ---------- 观测 ----------
    def status(self) -> dict:
        self._rollover()
        return {"pooled": len(self.state["items"]),
                "kinds": {k: sum(1 for i in self.state["items"] if i.get("kind") == k)
                          for k in KIND_META},
                "sent_today": self.state["sent_today"], "max_per_day": self.max_per_day,
                "slots": self.slots, "slots_done": self.state.get("slots_done") or [],
                "next_slot": self.next_slot(), "ttl_hours": self.ttl_hours,
                "pool_path": self.path}


# ---------------------------------------------------------------- CLI
def main() -> None:
    ap = argparse.ArgumentParser(add_help=True, description="飞书智能提醒报告引擎")
    ap.add_argument("cmd", nargs="?", default="status",
                    choices=["status", "demo", "add", "send", "tick", "loop", "drain"])
    ap.add_argument("--kind", default="ops")
    ap.add_argument("--key", default="")
    ap.add_argument("--title", default="")
    ap.add_argument("--summary", default="")
    ap.add_argument("--metric", default="")
    ap.add_argument("--level", default="info")
    ap.add_argument("--link", default="")
    ap.add_argument("--chat", default="")
    ap.add_argument("--pool", default="")
    ap.add_argument("--env", default="")
    ap.add_argument("--override", action="store_true")
    args = ap.parse_args()
    _load_env(args.env or None)

    eng = DigestEngine(pool_path=args.pool or None, chat_id=args.chat or None)

    if args.cmd == "status":
        print(json.dumps(eng.status(), ensure_ascii=False, indent=2))
    elif args.cmd == "demo":
        demo = [
            {"key": "d1", "kind": "risk", "title": "#387 Eric A", "level": "danger",
             "summary": "要求立即取消订单并全额退款，已向信用卡公司发起拒付", "metric": "退款率 4.1% ↑1.2pt", "ts": int(time.time())},
            {"key": "d2", "kind": "metric", "title": "Shopify 转化率", "level": "warn",
             "summary": "近 7 天 1.82%，低于基线 2.35%", "metric": "↓0.53pt / 7d", "ts": int(time.time())},
            {"key": "d3", "kind": "metric", "title": "Reddit 负面提及", "level": "warn",
             "summary": "r/smartrings 3 条负评集中在「续航」", "metric": "负面占比 18% ↑6pt", "ts": int(time.time())},
            {"key": "d4", "kind": "backlog", "title": "待审批草稿", "level": "info",
             "summary": "286 份积压，今日新增 12", "metric": "积压 3.4 天", "ts": int(time.time())},
            {"key": "d5", "kind": "task", "title": "EDM 秋季活动", "level": "ok",
             "summary": "已发送 12,400 封，打开率 31.2%", "metric": "超目标 +4.2pt", "ts": int(time.time())},
        ]
        t, b, lv = eng.render(demo)
        print(f"--- {t}  [{lv}]")
        print(b)
        print("--- footer:", eng.footer())
    elif args.cmd == "add":
        print(json.dumps(eng.enqueue(args.kind, args.key or args.title or args.summary[:24],
                                     args.summary, args.title, args.level, args.metric, args.link),
                         ensure_ascii=False))
    elif args.cmd == "send":
        print(json.dumps(eng.flush(force=True, reason="manual", override=args.override),
                         ensure_ascii=False))
    elif args.cmd == "tick":
        print(json.dumps(eng.tick(), ensure_ascii=False))
    elif args.cmd == "drain":
        eng.state["items"] = []
        eng._save()
        print('{"ok": true, "drained": true}')
    elif args.cmd == "loop":
        eng.run_forever()


if __name__ == "__main__":
    main()