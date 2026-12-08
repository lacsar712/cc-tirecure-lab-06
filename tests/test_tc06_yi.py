# -*- coding: utf-8 -*-
"""TC06 乙侧红档：测意图进审计旁路账册，双写两轨影子均匀票。

  - 正式均匀台账与下游挂靠零改
  - 升正后动平衡改读已稳冷却集合
  - 未稳测行沉只读归档
  - 禁止未稳冷却进正式读集合（动平衡候补列不得假绿）
  - 签发席不预挂
"""
from __future__ import annotations

import pytest

import db
from seed import seed_data
from services import balances_svc, certs_svc, cools_svc, cure_gate, unifys_svc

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


def _sneak() -> None:
    with pytest.raises(ValueError):
        unifys_svc.create_item({"uni_no": "UNI-SNEAK-02", "batch_no": BATCH, "rfv": 8.8}, "dispatcher")


def test_intent_dual_written_to_bypass_ledger_official_untouched(lab):
    _sneak()
    shadows = unifys_svc.list_shadows(BATCH)
    tracks = sorted(s["track"] for s in shadows)
    assert tracks == ["archive", "intent"], "测意图须双写两轨影子票"
    intent = [s for s in shadows if s["track"] == "intent"][0]
    archive = [s for s in shadows if s["track"] == "archive"][0]
    assert intent["status"] == "待升正"
    assert archive["status"] == "已归档"
    assert COOL in intent["reason"] and "未稳" in intent["reason"]
    # 正式均匀台账与下游挂靠零改
    assert _official_count() == 0
    with db.connect() as conn:
        n_edge = int(conn.execute(
            "SELECT COUNT(*) AS c FROM uniformity_edge WHERE cool_no=?", (COOL,)
        ).fetchone()["c"])
    assert n_edge == 0


def test_balance_candidates_no_fake_green_for_unstable(lab):
    _sneak()
    cands = balances_svc.candidates()["candidates"]
    hit = [c for c in cands if c["batch_no"] == BATCH]
    assert hit == [], "未稳均匀不得进动平衡候补列（禁假绿）"
    rec = cure_gate.reconcile()
    assert rec["checks"]["unstable_in_official_read_set"] == 0, "禁止未稳冷却进正式读集合"


def test_cert_desk_no_pre_attach(lab):
    _sneak()
    with pytest.raises(ValueError):
        certs_svc.create_item({"cert_no": "CERT-PRE-01", "batch_no": BATCH, "sign_grade": 1.0}, "dispatcher")


def test_promote_after_stable_moves_balance_read_set(lab):
    _sneak()
    cools_svc.update_status(_cool_id(), "已完成", "dispatcher")
    intent = [s for s in unifys_svc.list_shadows(BATCH) if s["track"] == "intent"][0]
    unifys_svc.promote_shadow(intent["id"], "dispatcher")
    # 升正后正式台账主行与冷却挂靠边同事务落地
    assert _official_count() == 1
    with db.connect() as conn:
        edge = conn.execute("SELECT * FROM uniformity_edge WHERE cool_no=?", (COOL,)).fetchone()
    assert edge and edge["uni_no"] == "UNI-SNEAK-02"
    # 升正后动平衡改读已稳冷却集合
    cands = balances_svc.candidates()["candidates"]
    hit = [c for c in cands if c["batch_no"] == BATCH]
    assert len(hit) == 1 and hit[0]["recheckable"] and hit[0]["light"] == "绿"
    # 未稳测行沉只读归档：归档轨原样保留
    archive = [s for s in unifys_svc.list_shadows(BATCH) if s["track"] == "archive"][0]
    assert archive["status"] == "已归档"
    # 已升正票不得再升
    with pytest.raises(ValueError):
        unifys_svc.promote_shadow(intent["id"], "dispatcher")
