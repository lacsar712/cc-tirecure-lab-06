# -*- coding: utf-8 -*-
"""TC06 争用复现：冷却 COOL-05 未稳，双工位并发抢测 RFV。

期望账实：
  - 两路官写全拒（均匀正式不涨）
  - 影子意图只一路（intent/archive 双轨各一行）
  - COOL-05 未稳态未清（仍 降温中）
  - 总闸对账 ok

用法：python3 scripts/race_tc06_cool_uni.py   （TIRECURE_DATA 可指定数据目录）
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

if not os.environ.get("TIRECURE_DATA"):
    base = "/dev/shm" if Path("/dev/shm").is_dir() else None
    os.environ["TIRECURE_DATA"] = tempfile.mkdtemp(prefix="tc06-race-", dir=base)

import db  # noqa: E402
from seed import seed_data  # noqa: E402
from services import cools_svc, cure_gate, unifys_svc  # noqa: E402

BATCH = "BATC-05"
COOL = "COOL-05"
ROUNDS = 3


def official_count() -> int:
    with db.connect() as conn:
        return int(conn.execute(
            "SELECT COUNT(*) AS c FROM uniformity_check WHERE batch_no=?", (BATCH,)
        ).fetchone()["c"])


def shadow_counts() -> dict:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT track, COUNT(*) AS c FROM shadow_uniformity WHERE cool_no=? GROUP BY track",
            (COOL,),
        ).fetchall()
    return {r["track"]: int(r["c"]) for r in rows}


def main() -> int:
    db.ensure_db()
    seed_data()
    with db.connect() as conn:
        cool = conn.execute("SELECT * FROM demold_cool WHERE cool_no=?", (COOL,)).fetchone()
    assert cool and cool["status"] == "降温中", f"夹具异常：{COOL} 应未稳，实际 {dict(cool) if cool else None}"
    print(f"[夹具] {COOL} 状态={cool['status']}（未稳），批={BATCH}")

    failures = []
    for rnd in range(1, ROUNDS + 1):
        outcomes = []

        def worker(station: str, uni_no: str) -> None:
            try:
                unifys_svc.create_item({"uni_no": uni_no, "batch_no": BATCH, "rfv": 7.7}, station)
                outcomes.append((station, "ok"))
            except ValueError as exc:
                outcomes.append((station, f"拒:{exc}"))

        t_a = threading.Thread(target=worker, args=("工位甲", f"UNI-R{rnd}-A"))
        t_b = threading.Thread(target=worker, args=("工位乙", f"UNI-R{rnd}-B"))
        t_a.start(); t_b.start(); t_a.join(); t_b.join()
        for station, res in outcomes:
            print(f"[第{rnd}轮] {station} → {res}")
        if not all(res.startswith("拒") for _, res in outcomes):
            failures.append(f"第{rnd}轮存在官写成功：{outcomes}")
        sc = shadow_counts()
        print(f"[第{rnd}轮] 正式均匀={official_count()} 影子票={sc}")
        if official_count() != 0:
            failures.append(f"第{rnd}轮均匀正式台账被写入")
        if sc.get("intent") != 1 or sc.get("archive") != 1:
            failures.append(f"第{rnd}轮影子票不只一路：{sc}")

    with db.connect() as conn:
        cool2 = conn.execute("SELECT status FROM demold_cool WHERE cool_no=?", (COOL,)).fetchone()
    if cool2["status"] != "降温中":
        failures.append(f"未稳态被清：{COOL} → {cool2['status']}")
    rec = cure_gate.reconcile()
    print(f"[对账] checks={rec['checks']} info={rec['info']} ok={rec['ok']}")
    if not rec["ok"]:
        failures.append("总闸账实对账不符")

    if failures:
        print("RACE-TC06 FAIL")
        for f in failures:
            print("  -", f)
        return 1
    print("RACE-TC06 PASS：双工位抢测只一路，正式零增，未稳未清")
    return 0


if __name__ == "__main__":
    sys.exit(main())
