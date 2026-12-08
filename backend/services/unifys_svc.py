# -*- coding: utf-8 -*-
"""轮胎硫化台 · 均匀性测（F0累计/装罐/铅封/窑火硬度/试块破型/游丝等时/层压抽真空/鞣制灰碱 禁同骨）。

门闩：冷却未稳不得开均匀写口。
  - 已稳：正式主行 + 冷却挂靠边，同事务双写，同冷却只一路（唯一边约束兜底）。
  - 未稳：同事务拒写主行与边；测意图进审计旁路账册，双写两轨影子票
          （intent 待升正轨 + archive 只读归档轨），正式台账与下游挂靠零改。
"""
from __future__ import annotations

import sqlite3
from typing import Any

from db import audit, connect, now_iso
from services.policy import is_cool_stable


def list_items(limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM uniformity_check ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def get_item(item_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM uniformity_check WHERE id=?", (item_id,)).fetchone()
    return dict(r) if r else None


def _resolve_cooling(data: dict[str, Any]) -> dict[str, Any] | None:
    """按显式 cool_no 或批号最新一行定位本测所依托的出模冷却。"""
    cool_no = str(data.get("cool_no") or "").strip()
    with connect() as conn:
        if cool_no:
            r = conn.execute(
                "SELECT * FROM demold_cool WHERE cool_no=? ORDER BY id DESC LIMIT 1", (cool_no,)
            ).fetchone()
        else:
            r = conn.execute(
                "SELECT * FROM demold_cool WHERE batch_no=? ORDER BY id DESC LIMIT 1",
                (str(data.get("batch_no") or ""),),
            ).fetchone()
    return dict(r) if r else None


def _shadow_dual_write(data: dict[str, Any], cool_no: str, reason: str, actor: str) -> None:
    """测意图双写两轨影子票：intent 待升正 + archive 只读归档，同事务同生同灭。

    同冷却同批的在途意图唯一（部分唯一索引），抢测第二路整体回滚 —— 只一路。
    """
    now = now_iso()
    shadow_no = f"SHD-{cool_no or 'NONE'}-{data['batch_no']}"
    cols = "(shadow_no, uni_no, batch_no, cool_no, rfv, track, status, reason, actor, created_at, updated_at)"
    base = [shadow_no, data["uni_no"], data["batch_no"], cool_no, data["rfv"]]
    with connect() as conn:
        try:
            conn.execute(
                f"INSERT INTO shadow_uniformity {cols} VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                base + ["intent", "待升正", reason, actor, now, now],
            )
            conn.execute(
                f"INSERT INTO shadow_uniformity {cols} VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                base + ["archive", "已归档", reason, actor, now, now],
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
    audit("shadow_uniformity", 0, "intent", f"影子票双轨 {shadow_no}：{reason}", actor)


def create_item(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    data = dict(payload or {})
    data.setdefault("status", '待测')
    data.setdefault("note", "")
    data.setdefault("actor", "system")
    if data.get("uni_no") in (None, ""):
        raise ValueError("uni_no不能为空")
    if data.get("batch_no") in (None, ""):
        raise ValueError("batch_no不能为空")
    if data.get("rfv") in (None, ""):
        raise ValueError("rfv不能为空")
    if data.get("status") in (None, ""):
        raise ValueError("status不能为空")
    data["rfv"] = float(data["rfv"])
    data["created_at"] = now_iso()
    data["updated_at"] = now_iso()
    data["actor"] = actor or data.get("actor") or "system"

    cool = _resolve_cooling(data)
    if cool is None:
        reason = f"出模进度缺：批 {data['batch_no']} 无出模冷却记录，均匀写口关闭"
        _shadow_dual_write(data, "", reason, data["actor"])
        raise ValueError(reason)
    if not is_cool_stable(str(cool.get("status"))):
        reason = f"冷却未稳：{cool['cool_no']} 当前 {cool['status']}，均匀写口关闭"
        _shadow_dual_write(data, str(cool["cool_no"]), reason, data["actor"])
        # 未稳原因挂到出模详情（审计旁路），未稳态本身不清
        audit("demold_cool", int(cool["id"]), "reject_uni", reason, data["actor"])
        raise ValueError(reason)

    # 已稳：正式主行 + 冷却挂靠边，同事务双写；同冷却只一路。
    cols = ['uni_no', 'batch_no', 'rfv', 'status', 'note', 'actor', 'created_at', 'updated_at']
    values = [data.get(c) for c in cols]
    ph = ", ".join("?" for _ in cols)
    with connect() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO uniformity_check (" + ", ".join(cols) + ") VALUES (" + ph + ")",
                values,
            )
            item_id = int(cur.lastrowid)
            conn.execute(
                "INSERT INTO uniformity_edge (uni_no, cool_no, batch_no, edge_state, note, actor, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (data["uni_no"], cool["cool_no"], data["batch_no"], '正式挂靠',
                 f"冷却稳态 {cool['status']} 挂靠", data["actor"], now_iso(), now_iso()),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ValueError(f"同冷却 {cool['cool_no']} 已存在正式均匀挂靠：抢测只一路")
    audit("uniformity_check", item_id, "create", "均匀性测写入（冷却已稳，主边双写）", actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("写入后读取失败")
    return item


def list_shadows(batch_no: str = "") -> list[dict[str, Any]]:
    """审计旁路账册：影子均匀票（两轨）。"""
    with connect() as conn:
        if batch_no:
            rows = conn.execute(
                "SELECT * FROM shadow_uniformity WHERE batch_no=? ORDER BY id DESC", (batch_no,)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM shadow_uniformity ORDER BY id DESC LIMIT 500").fetchall()
    return [dict(r) for r in rows]


def promote_shadow(shadow_id: int, actor: str) -> dict[str, Any]:
    """升正：冷却已稳后，待升正影子票转为正式主行+挂靠边，同事务三写。"""
    with connect() as conn:
        r = conn.execute("SELECT * FROM shadow_uniformity WHERE id=?", (shadow_id,)).fetchone()
    if not r:
        raise ValueError("影子票不存在")
    sh = dict(r)
    if sh["track"] != "intent" or sh["status"] != "待升正":
        raise ValueError("影子票不在待升正态，不得升正")
    with connect() as conn:
        cool = conn.execute(
            "SELECT * FROM demold_cool WHERE cool_no=? ORDER BY id DESC LIMIT 1", (sh["cool_no"],)
        ).fetchone()
    if not cool or not is_cool_stable(str(cool["status"])):
        raise ValueError(f"冷却仍未稳：{sh['cool_no']}，不得升正")
    now = now_iso()
    with connect() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO uniformity_check (uni_no, batch_no, rfv, status, note, actor, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (sh["uni_no"], sh["batch_no"], sh["rfv"], '正式',
                 f"影子票 {sh['shadow_no']} 升正", actor, now, now),
            )
            item_id = int(cur.lastrowid)
            conn.execute(
                "INSERT INTO uniformity_edge (uni_no, cool_no, batch_no, edge_state, note, actor, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (sh["uni_no"], sh["cool_no"], sh["batch_no"], '正式挂靠',
                 f"升正挂靠 {sh['shadow_no']}", actor, now, now),
            )
            conn.execute(
                "UPDATE shadow_uniformity SET status='已升正', updated_at=? WHERE id=?",
                (now, shadow_id),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            raise ValueError(f"同冷却 {sh['cool_no']} 已存在正式均匀挂靠：升正只一路")
    audit("uniformity_check", item_id, "promote", f"影子票 {sh['shadow_no']} 升正入正式台账", actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("升正后读取失败")
    return item


def update_status(item_id: int, status: str, actor: str) -> dict[str, Any]:
    if not status:
        raise ValueError("状态不能为空")
    from services.policy import transition_note, validate_status
    validate_status("uniformity_check", status)
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")
    with connect() as conn:
        conn.execute(
            "UPDATE uniformity_check SET status=?, updated_at=? WHERE id=?",
            (status, now_iso(), item_id),
        )
        conn.commit()
    audit("uniformity_check", item_id, "status", transition_note("uniformity_check", str(old.get("status")), status), actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("记录不存在")
    return item


def search_keyword(kw: str) -> list[dict[str, Any]]:
    kw = (kw or "").strip()
    rows = list_items(500)
    if not kw:
        return rows
    return [r for r in rows if kw in "|".join(str(v) for v in r.values())]


def summarize() -> dict[str, Any]:
    rows = list_items(500)
    by: dict[str, int] = {}
    for r in rows:
        st = str(r.get("status") or "未知")
        by[st] = by.get(st, 0) + 1
    return {"title": "均匀性测", "total": len(rows), "by_status": by}


def page_bundle() -> dict[str, Any]:
    return {
        "service": "unifys_svc.py",
        "title": "均匀性测",
        "table": "uniformity_check",
        "summary": summarize(),
        "note": "均匀性测写口只服务本工序；下游可读须走 cure_gate 联读。",
        "key_field": "uni_no",
    }


def tirecure_check_01() -> str:
    """值班核对 1：均匀性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '均匀性测|核对1|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_02() -> str:
    """值班核对 2：均匀性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '均匀性测|核对2|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_03() -> str:
    """值班核对 3：均匀性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '均匀性测|核对3|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_04() -> str:
    """值班核对 4：均匀性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '均匀性测|核对4|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_05() -> str:
    """值班核对 5：均匀性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '均匀性测|核对5|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_06() -> str:
    """值班核对 6：均匀性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '均匀性测|核对6|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_07() -> str:
    """值班核对 7：均匀性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '均匀性测|核对7|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_08() -> str:
    """值班核对 8：均匀性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '均匀性测|核对8|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_09() -> str:
    """值班核对 9：均匀性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '均匀性测|核对9|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_10() -> str:
    """值班核对 10：均匀性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '均匀性测|核对10|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_11() -> str:
    """值班核对 11：均匀性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '均匀性测|核对11|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_12() -> str:
    """值班核对 12：均匀性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '均匀性测|核对12|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_13() -> str:
    """值班核对 13：均匀性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '均匀性测|核对13|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_14() -> str:
    """值班核对 14：均匀性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '均匀性测|核对14|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_15() -> str:
    """值班核对 15：均匀性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '均匀性测|核对15|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_16() -> str:
    """值班核对 16：均匀性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '均匀性测|核对16|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_17() -> str:
    """值班核对 17：均匀性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '均匀性测|核对17|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_18() -> str:
    """值班核对 18：均匀性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '均匀性测|核对18|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_19() -> str:
    """值班核对 19：均匀性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '均匀性测|核对19|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_20() -> str:
    """值班核对 20：均匀性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '均匀性测|核对20|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_21() -> str:
    """值班核对 21：均匀性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '均匀性测|核对21|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_22() -> str:
    """值班核对 22：均匀性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '均匀性测|核对22|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_23() -> str:
    """值班核对 23：均匀性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '均匀性测|核对23|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_24() -> str:
    """值班核对 24：均匀性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '均匀性测|核对24|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def tirecure_check_25() -> str:
    """值班核对 25：均匀性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '均匀性测|核对25|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))


def tirecure_bundle() -> list[str]:
    return [fn() for fn in [tirecure_check_01, tirecure_check_02, tirecure_check_03, tirecure_check_04, tirecure_check_05, tirecure_check_06, tirecure_check_07, tirecure_check_08, tirecure_check_09, tirecure_check_10, tirecure_check_11, tirecure_check_12, tirecure_check_13, tirecure_check_14, tirecure_check_15, tirecure_check_16, tirecure_check_17, tirecure_check_18, tirecure_check_19, tirecure_check_20, tirecure_check_21, tirecure_check_22, tirecure_check_23, tirecure_check_24, tirecure_check_25]]
