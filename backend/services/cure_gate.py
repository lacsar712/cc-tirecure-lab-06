# -*- coding: utf-8 -*-
"""联读门闩 · 轮胎硫化台。"""
from __future__ import annotations
from typing import Any
from db import connect


def reconcile() -> dict[str, Any]:
    """冷却稳态 × 均匀主边 跨表双写联查（账实对账）。

    checks 全 0 为账实相符；info 为参考计数（含历史无主边台账行）。
    """
    from services.policy import COOL_STABLE_STATUSES
    stable = tuple(sorted(COOL_STABLE_STATUSES))
    ph = ",".join("?" for _ in stable)
    with connect() as conn:
        def cnt(sql: str, args: tuple = ()) -> int:
            return int(conn.execute(sql, args).fetchone()["c"])
        edge_unstable = cnt(
            f"SELECT COUNT(*) AS c FROM uniformity_edge e JOIN demold_cool c ON c.cool_no=e.cool_no"
            f" WHERE c.status NOT IN ({ph})", stable)
        dangling_edge = cnt(
            "SELECT COUNT(*) AS c FROM uniformity_edge e"
            " LEFT JOIN uniformity_check u ON u.uni_no=e.uni_no"
            " LEFT JOIN demold_cool c ON c.cool_no=e.cool_no"
            " WHERE u.id IS NULL OR c.id IS NULL")
        unstable_in_read_set = cnt(
            f"SELECT COUNT(*) AS c FROM uniformity_check u"
            f" JOIN uniformity_edge e ON e.uni_no=u.uni_no"
            f" JOIN demold_cool c ON c.cool_no=e.cool_no"
            f" WHERE c.status NOT IN ({ph})", stable)
        pending_with_official = cnt(
            "SELECT COUNT(*) AS c FROM shadow_uniformity s JOIN uniformity_edge e"
            " ON e.cool_no=s.cool_no WHERE s.track='intent' AND s.status='待升正'")
        info = {
            "official_without_edge": cnt(
                "SELECT COUNT(*) AS c FROM uniformity_check u"
                " LEFT JOIN uniformity_edge e ON e.uni_no=u.uni_no WHERE e.id IS NULL"),
            "shadow_pending": cnt(
                "SELECT COUNT(*) AS c FROM shadow_uniformity WHERE track='intent' AND status='待升正'"),
            "shadow_archive": cnt(
                "SELECT COUNT(*) AS c FROM shadow_uniformity WHERE track='archive'"),
        }
    checks = {
        "edge_bound_unstable_cool": edge_unstable,
        "dangling_edge": dangling_edge,
        "unstable_in_official_read_set": unstable_in_read_set,
        "pending_shadow_with_official_edge": pending_with_official,
    }
    return {
        "title": "冷却稳态×均匀主边 账实对账",
        "checks": checks,
        "info": info,
        "ok": all(v == 0 for v in checks.values()),
    }


def snapshot(ref: str = "") -> dict[str, Any]:
    with connect() as conn:
        packs = {
        "greens": conn.execute("SELECT * FROM green_tire ORDER BY id DESC LIMIT 8").fetchall(),
        "batches": conn.execute("SELECT * FROM cure_batch ORDER BY id DESC LIMIT 8").fetchall(),
        "curves": conn.execute("SELECT * FROM press_curve ORDER BY id DESC LIMIT 8").fetchall(),
        "rheos": conn.execute("SELECT * FROM rheometer_point ORDER BY id DESC LIMIT 8").fetchall(),
        "cools": conn.execute("SELECT * FROM demold_cool ORDER BY id DESC LIMIT 8").fetchall(),
        "unifys": conn.execute("SELECT * FROM uniformity_check ORDER BY id DESC LIMIT 8").fetchall(),
        "balances": conn.execute("SELECT * FROM balance_recheck ORDER BY id DESC LIMIT 8").fetchall(),
        "certs": conn.execute("SELECT * FROM cure_cert ORDER BY id DESC LIMIT 8").fetchall(),
        }
    out = {k: [dict(r) for r in rows] for k, rows in packs.items()}
    checks = []
    for k, rows in out.items():
        ok = bool(rows)
        checks.append({
            "title": k,
            "ok": ok,
            "detail": ("已有记录" if ok else "尚无记录") + (f" · 引用={ref}" if ref else ""),
        })
    rec = reconcile()
    for key, val in rec["checks"].items():
        checks.append({"title": f"对账:{key}", "ok": val == 0, "detail": f"差异计数={val}"})
    from services.rules import rules_bundle
    return {
        "ref": ref,
        "pages": out,
        "rules": rules_bundle(),
        "readiness": {
            "summary_zh": "联读齐套概览（基线占位，功能题再钉门闩）",
            "checks": checks,
        },
    }


def triage() -> dict[str, Any]:
    items = []
    snap = snapshot()
    for c in snap["readiness"]["checks"]:
        if not c["ok"]:
            items.append({"kind": "缺册", "ref": c["title"], "text": c["detail"]})
    from services.rules import all_rule_entries
    for e in all_rule_entries():
        if e.get("status") in {"草稿", "试硫", "试排", "试压", "试灰", "试酸", "失败"}:
            items.append({"kind": "规则提示", "ref": e["slug"], "text": e["hint"]})
    return {"count": len(items), "items": items}


def board() -> dict[str, Any]:
    t = triage()
    from services.rules import rules_bundle
    return {"title": '轮胎硫化台', "triage": t, "chain": '生胎入模 → 硫化批 → 温压曲线 → 硫变仪读点 → 出模冷却 → 均匀性测 → 动平衡复检 → 出厂硫化签', "rules": rules_bundle()}
