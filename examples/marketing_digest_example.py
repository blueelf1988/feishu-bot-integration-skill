#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""示例：把营销工具的产出接进飞书智能提醒报告（合并卡）。

跑法
  python3 examples/marketing_digest_example.py demo     # 本地渲染，不发
  python3 examples/marketing_digest_example.py send     # 真发（需 .env 凭证）

它演示三种最常见的接法：
  1. 指标口径：窗口 + 对比对象 + 样本量下限 + 阈值判定（不凭感觉）
  2. 风险事件：个体案例进 risk 区，一行摘要 + 链接
  3. 任务完成：跑完的批次进 task 区，带达成率
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

from feishu_digest import DigestEngine  # noqa: E402

# 阈值配置化，改口径不用改代码
THRESHOLDS = {
    "conversion_drop_pt": 0.30,   # 转化率低于基线 0.3pt 才算异动
    "neg_ratio_pct": 12.0,        # 负面占比超过 12% 算风险
    "min_sample": 10,             # 样本 < 10 不下结论
}


def check_conversion(current: float, baseline: float, n: int, eng: DigestEngine) -> None:
    delta = round(current - baseline, 2)
    if n < THRESHOLDS["min_sample"]:
        eng.enqueue("channel", key="conv:sample", title="转化率样本不足",
                    summary=f"近 7 天仅 {n} 个会话，不足以判定趋势", level="info")
        return
    if -delta >= THRESHOLDS["conversion_drop_pt"]:
        eng.enqueue(
            "metric", key="metric:conversion",
            title="Shopify 转化率",
            summary=f"近 7 天 {current:.2f}%，低于基线 {baseline:.2f}%",
            metric=f"{delta:+.2f}pt / 7d · n={n}",
            level="warn" if -delta < 0.8 else "danger",
            link="https://admin.shopify.com/store/e21a88-6b/analytics",
        )


def check_sentiment(neg: int, total: int, topics: str, link: str, eng: DigestEngine) -> None:
    if total < THRESHOLDS["min_sample"]:
        return
    ratio = neg / total * 100
    if ratio >= THRESHOLDS["neg_ratio_pct"]:
        eng.enqueue("risk", key="sentiment:weekly", title="口碑负面集中",
                    summary=f"{total} 条提及里 {neg} 条负面，集中在「{topics}」",
                    metric=f"负面占比 {ratio:.0f}%",
                    level="danger" if ratio > 20 else "warn", link=link)


def log_batch(name: str, sent: int, open_rate: float, target: float, eng: DigestEngine) -> None:
    eng.enqueue("task", key=f"edm:{name}", title=f"EDM {name}",
                summary=f"已发送 {sent:,} 封，打开率 {open_rate:.1f}%",
                metric=f"目标 {target:.0f}% · {'达标' if open_rate >= target else '未达标'}",
                level="ok" if open_rate >= target else "warn")


def build_demo(eng: DigestEngine) -> None:
    check_conversion(current=1.82, baseline=2.35, n=1_240, eng=eng)
    check_sentiment(neg=9, total=48, topics="续航 / 充电", link="https://radar.example.com/post/smartrings", eng=eng)
    log_batch("秋季复购", sent=12_400, open_rate=31.2, target=27.0, eng=eng)
    eng.enqueue("backlog", key="backlog:drafts", title="待审批草稿",
                summary="积压未处理，最早一条已超 3 天", metric="积压 286 · 今日新增 12",
                level="warn")


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "demo"
    eng = DigestEngine(title="口碑雷达", dashboard_url=os.environ.get("DASHBOARD_URL", ""))
    build_demo(eng)

    if mode == "demo":
        t, b, lv = eng.render()
        print(f"--- {t}  [{lv}]\n{b}\n--- {eng.footer()}")
        print("\n池子状态:", eng.status())
    else:
        print("已入池，准备合并发送…")
        print(eng.flush(force=True, reason="manual"))


if __name__ == "__main__":
    main()