# -*- coding: utf-8 -*-
"""TC06 收工轮验：出模冷却 → 均匀性测 → 动平衡复检 → 硫变仪读点 → 硫化批，五页账实对账。

流程：COOL-05 未稳偷测被拒（三面同缺）→ 冷却转稳 → 影子票升正 → 五页轮验。
账 = 各席服务读出；实 = 库表直查。二者须一致，且总闸对账 ok。

用法：python3 scripts/verify_tc06_chain.py   （TIRECURE_DATA 可指定数据目录）
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

if not os.environ.get("TIRECURE_DATA"):
    base = "/dev/shm" if Path("/dev/shm").is_dir() else None
    os.environ["TIRECURE_DATA"] = tempfile.mkdtemp(prefix="tc06-verify-", dir=base)

import db  # noqa: E402
from seed import seed_data  # noqa: E402
from services import (  # noqa: E402
    balances_svc,
    batches_svc,
    cools_svc,
    cure_gate,
    rheos_svc,
    unifys_svc,
)

BATCH = "BATC-05"
COOL = "COOL-05"
UNI = "UNI-VERIFY-01"

# 轮验顺序：出模冷却 → 均匀性测 → 动平衡复检 → 硫变仪读点 → 硫化批
PAGES = [
    ("出模冷却", cools_svc, "demold_cool"),
    ("均匀性测", unifys_svc, "uniformity_check"),
    ("动平衡复检", balances_svc, "balance_recheck"),
    ("硫变仪读点", rheos_svc, "rheometer_point"),
    ("硫化批", batches_svc, "cure_batch"),
]


def db_count(table: str) -> int:
    with db.connect() as conn:
        return int(conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()["c"])


def main() -> int:
    db.ensure_db()
    seed_data()
    failures = []

    # ── 第一幕：未稳偷测，三面同缺 ─────────────────────────
    try:
        unifys_svc.create_item({"uni_no": UNI, "batch_no": BATCH, "rfv": 9.1}, "工位甲")
        failures.append("未稳偷测未被拒")
    except ValueError as e:
        print(f"[拒写] {e}")
    with db.connect() as conn:
        cool = conn.execute("SELECT * FROM demold_cool WHERE cool_no=?", (COOL,)).fetchone()
    detail = cools_svc.get_detail(int(cool["id"]))
    if not any("未稳" in str(a.get("detail")) for a in detail["audits"]):
        failures.append("出模详情缺未稳原因")
    if detail["item"]["status"] != "降温中":
        failures.append("未稳态被清")
    cands0 = [c for c in balances_svc.candidates()["candidates"] if c["batch_no"] == BATCH]
    if cands0:
        failures.append(f"动平衡候补列假绿：{cands0}")
    with db.connect() as conn:
        uni_batch = int(conn.execute(
            "SELECT COUNT(*) AS c FROM uniformity_check WHERE batch_no=?", (BATCH,)
        ).fetchone()["c"])
    print(f"[三面] 出模详情未稳原因在案；本批均匀正式={uni_batch}；候补列对本批=空")

    # ── 第二幕：冷却转稳，影子票升正 ───────────────────────
    cools_svc.update_status(int(cool["id"]), "已完成", "dispatcher")
    intent = [s for s in unifys_svc.list_shadows(BATCH) if s["track"] == "intent"][0]
    unifys_svc.promote_shadow(int(intent["id"]), "dispatcher")
    print(f"[升正] 影子票 {intent['shadow_no']} → 正式 {UNI}")

    # ── 第三幕：五页轮验账实 ───────────────────────────────
    for title, svc, table in PAGES:
        listed = svc.list_items()
        real = db_count(table)
        summary = svc.summarize()
        ok = len(listed) == real and int(summary["total"]) == real
        print(f"[轮验] {title:<6} 账(list)={len(listed)} 实(db)={real} 汇总={summary['total']} → {'符' if ok else '不符'}")
        if not ok:
            failures.append(f"{title} 账实不符：list={len(listed)} db={real} sum={summary['total']}")

    # 升正后动平衡改读已稳冷却集合
    cands = [c for c in balances_svc.candidates()["candidates"] if c["batch_no"] == BATCH]
    if not (len(cands) == 1 and cands[0]["recheckable"] and cands[0]["light"] == "绿"):
        failures.append(f"升正后候补列异常：{cands}")
    else:
        print(f"[候补] {BATCH} 对账灯=绿（冷却 {cands[0]['cool_no']} 已稳）")

    # 跨表双写联查：正式主行 ↔ 挂靠边 ↔ 已稳冷却
    with db.connect() as conn:
        edge = conn.execute("SELECT * FROM uniformity_edge WHERE uni_no=?", (UNI,)).fetchone()
    if not edge or edge["cool_no"] != COOL:
        failures.append(f"主边双写缺失：{dict(edge) if edge else None}")
    rec = cure_gate.reconcile()
    print(f"[对账] checks={rec['checks']} ok={rec['ok']}")
    if not rec["ok"]:
        failures.append("总闸账实对账不符")

    if failures:
        print("VERIFY-TC06 FAIL")
        for f in failures:
            print("  -", f)
        return 1
    print("VERIFY-TC06 PASS：五页账实相符，主边双写联查一致")
    return 0


if __name__ == "__main__":
    sys.exit(main())
