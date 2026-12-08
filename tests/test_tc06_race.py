# -*- coding: utf-8 -*-
"""TC06 争用红档：同冷却双工位抢测 RFV，只一路。

  - 未稳：两路官写都拒，影子意图只一路（双轨各一行）
  - 已稳：两路抢测只一路成正式（主行+边同事务，唯一边约束兜底）
"""
from __future__ import annotations

import threading

import pytest

import db
from seed import seed_data
from services import cools_svc, unifys_svc

BATCH = "BATC-05"
COOL = "COOL-05"


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "tirecure.sqlite3")
    db.ensure_db()
    seed_data()
    return tmp_path


def _cool_id() -> int:
    with db.connect() as conn:
        row = conn.execute("SELECT id FROM demold_cool WHERE cool_no=?", (COOL,)).fetchone()
    assert row, "种子缺 COOL-05"
    return int(row["id"])


def _official_count() -> int:
    with db.connect() as conn:
        return int(conn.execute(
            "SELECT COUNT(*) AS c FROM uniformity_check WHERE batch_no=?", (BATCH,)
        ).fetchone()["c"])


def _shadow_counts() -> dict:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT track, COUNT(*) AS c FROM shadow_uniformity WHERE cool_no=? GROUP BY track",
            (COOL,),
        ).fetchall()
    return {r["track"]: int(r["c"]) for r in rows}


def _race_two(uni_a: str, uni_b: str) -> list:
    outcomes = []

    def worker(uni_no: str) -> None:
        try:
            unifys_svc.create_item({"uni_no": uni_no, "batch_no": BATCH, "rfv": 7.7}, "dispatcher")
            outcomes.append(("ok", uni_no))
        except ValueError as exc:
            outcomes.append(("err", str(exc)))

    threads = [threading.Thread(target=worker, args=(u,)) for u in (uni_a, uni_b)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return outcomes


def test_race_unstable_double_measure_single_shadow_path(lab):
    outcomes = _race_two("UNI-RACE-A", "UNI-RACE-B")
    assert sorted(o for o, _ in outcomes) == ["err", "err"], "未稳冷却两路官写都须被拒"
    assert _official_count() == 0, "均匀正式不涨"
    counts = _shadow_counts()
    assert counts.get("intent") == 1, "同冷却抢测影子意图只一路"
    assert counts.get("archive") == 1, "归档轨同样只一路"


def test_race_stable_double_measure_single_official(lab):
    cools_svc.update_status(_cool_id(), "已完成", "dispatcher")
    outcomes = _race_two("UNI-RACE-C", "UNI-RACE-D")
    assert sorted(o for o, _ in outcomes) == ["err", "ok"], "已稳冷却双测只一路成正式"
    assert _official_count() == 1
    with db.connect() as conn:
        n_edge = int(conn.execute(
            "SELECT COUNT(*) AS c FROM uniformity_edge WHERE cool_no=?", (COOL,)
        ).fetchone()["c"])
    assert n_edge == 1, "同冷却正式挂靠边只一路"
