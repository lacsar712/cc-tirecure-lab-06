# -*- coding: utf-8 -*-
"""TC06 甲侧红档：COOL-05 未稳偷测 RFV —— 均匀写口必须在同事务内拒写主行与冷却挂靠边。

盯四项：
  1. 均匀正式不涨（official 台账零新增）
  2. 未稳原因在出模详情（cools 详情含拒测缘由）
  3. 未稳态未清（COOL-05 仍是 降温中，拒测不得清态）
  4. 边表不得绑未稳键（uniformity_edge 不得出现 COOL-05 挂靠）

失败测甲对照：均匀主行已在而冷却仍抖、边表仍绑未稳键 —— 本档断言其反面。
"""
from __future__ import annotations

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


def _edge_count() -> int:
    with db.connect() as conn:
        return int(conn.execute(
            "SELECT COUNT(*) AS c FROM uniformity_edge WHERE cool_no=?", (COOL,)
        ).fetchone()["c"])


def test_unstable_cool_rejects_main_and_edge_in_one_txn(lab):
    before = _official_count()
    with pytest.raises(ValueError):
        unifys_svc.create_item({"uni_no": "UNI-SNEAK-01", "batch_no": BATCH, "rfv": 9.5}, "dispatcher")
    # 1) 均匀正式不涨
    assert _official_count() == before == 0
    # 4) 边表不得绑未稳键（同事务拒写，主行与边同生同灭）
    assert _edge_count() == 0
    # 3) 未稳态未清：拒测不得把 COOL-05 清出 降温中
    cool = cools_svc.get_item(_cool_id())
    assert cool["status"] == "降温中"
    # 2) 未稳原因在出模详情
    detail = cools_svc.get_detail(_cool_id())
    assert any("未稳" in str(a.get("detail")) for a in detail["audits"])
