from __future__ import annotations
import json
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from app.db import db
from app.services.common import now, row_dict
from app.services import oom as om

router = APIRouter()


class PressureBumpIn(BaseModel):
    delta_mb: int = 200


class KillIn(BaseModel):
    proc_id: int


class ThrottleIn(BaseModel):
    mode: str = "开启"
    cap_mb: int = 1024


class ProtectIn(BaseModel):
    proc_id: int
    reason: str = "临时护名"
    expires_at: str | None = None


class ProtectToggleIn(BaseModel):
    id: int
    active: str


class GroupMoveIn(BaseModel):
    proc_id: int
    group_id: int


class WatermarkIn(BaseModel):
    low_pct: float | None = None
    high_pct: float | None = None
    crit_pct: float | None = None


class RulesIn(BaseModel):
    trigger_score: float | None = None
    sort_key: str | None = None
    allow_kill: str | None = None
    throttle_only: str | None = None
    frozen: str | None = None
    listen: str | None = None


class NodeIn(BaseModel):
    node_id: int


class InflightIn(BaseModel):
    kind: str = "升压"
    target: str = Field(min_length=1, max_length=64)


class InflightFinishIn(BaseModel):
    id: int
    success: bool = True


class ReclaimIn(BaseModel):
    freed_mb: int = 512


@router.get("/压感")
def get_pressure():
    with db() as conn:
        nid = om.active_node_id(conn)
        om.ensure_cold_crossing(conn, nid)
        p = om.get_pressure(conn, nid)
        wm = om.get_watermarks(conn, nid)
        return {
            "节点": nid,
            "压感": p,
            "水位": wm,
            "听法": om.get_listen(conn),
            "过阈": om.latest_crossing(conn, nid),
            "待重排": bool(om.pending_crossing(conn, nid)),
            "压规": om.get_rules(conn),
        }


@router.post("/压感/加压")
def bump_up(body: PressureBumpIn):
    with db() as conn:
        nid = om.active_node_id(conn)
        pre = om.get_pressure(conn, nid)
        p = om.bump_pressure(conn, nid, abs(int(body.delta_mb)))
        om.add_event(conn, nid, "加压", f"+{body.delta_mb}")
        rec = om.maybe_cross_trigger(conn, nid, pre, p, source="加压")
        # 过阈才开自动半压；已开过则不重复挂行
        if rec and not rec.get("inflight_id"):
            cur = conn.execute(
                "INSERT INTO inflight(node_id, kind, target, state, score_at_start, at) VALUES (?,?,?,?,?,?)",
                (nid, "升压", "自动", "进行中", p.get("score", 0), now()),
            )
            conn.execute("UPDATE crossings SET inflight_id=? WHERE id=?", (cur.lastrowid, rec["id"]))
        om.refresh_verify(conn, nid)
        return {"节点": nid, "压感": p, "过阈": om.latest_crossing(conn, nid), "听法": om.get_listen(conn)}


@router.post("/压感/降压")
def bump_down(body: PressureBumpIn):
    with db() as conn:
        nid = om.active_node_id(conn)
        pre = om.get_pressure(conn, nid)
        p = om.bump_pressure(conn, nid, -abs(int(body.delta_mb)), count=False)
        om.add_event(conn, nid, "降压", f"-{body.delta_mb}")
        rules = om.get_rules(conn)
        # 降压回落到触发分以下：本拍过阈退场，作废挂账；不写序，不算重排
        if float(p.get("score") or 0) < float(rules.get("trigger_score", 85)):
            pend = om.pending_crossing(conn, nid)
            if pend:
                conn.execute("UPDATE crossings SET status='回落' WHERE id=?", (pend["id"],))
                om.add_event(conn, nid, "回落", f"分{float(p.get('score') or 0)}<触发{rules.get('trigger_score')}")
        om.refresh_verify(conn, nid)
        return {"节点": nid, "压感": p, "过阈": om.latest_crossing(conn, nid)}


@router.get("/候选")
def candidates():
    with db() as conn:
        nid = om.active_node_id(conn)
        view = om.order_view(conn, nid)
        return {
            "节点": nid,
            "候选": view["生效序"],
            "旧序": view["旧序"],
            "听法": view["听法"],
            "过阈": view["过阈"],
            "待重排": view["待重排"],
            "首位": view["首位"],
            "现算首位": view["现算首位"],
            "现算序": view["现算序"],
            "旧序首位": view["旧序首位"],
            "压规": om.get_rules(conn),
        }


@router.get("/处决")
def kill_list():
    with db() as conn:
        nid = om.active_node_id(conn)
        om.ensure_cold_crossing(conn, nid)
        rows = conn.execute(
            "SELECT * FROM kill_log WHERE node_id=? ORDER BY id DESC LIMIT 40", (nid,)
        ).fetchall()
        return {
            "节点": nid,
            "回执": [row_dict(r) for r in rows],
            "过阈": om.latest_crossing(conn, nid),
            "听法": om.get_listen(conn),
            "待重排": bool(om.pending_crossing(conn, nid)),
        }


@router.post("/处决")
def do_kill(body: KillIn):
    with db() as conn:
        nid = om.active_node_id(conn)
        om.ensure_cold_crossing(conn, nid)
        rules = om.get_rules(conn)
        th = om.get_throttle(conn, nid)
        p = om.get_pressure(conn, nid)
        score = float(p.get("score") or 0)
        proc = conn.execute(
            "SELECT * FROM procs WHERE id=? AND node_id=?", (body.proc_id, nid)
        ).fetchone()
        if not proc:
            raise HTTPException(404, "进程不存在")
        name = proc["name"]
        blocked = None
        if rules.get("frozen") == "是":
            blocked = "失败:压规已冻结"
        elif rules.get("allow_kill") != "是" or rules.get("throttle_only") == "是":
            blocked = "失败:仅限流禁处决"
        elif th.get("mode") == "开启" and rules.get("throttle_only") == "是":
            blocked = "失败:限流档禁处决"
        elif proc["alive"] != "是":
            blocked = "失败:已死"
        elif int(proc["id"]) in om.protected_ids(conn, nid):
            blocked = "失败:受护"

        crossed = om.pending_crossing(conn, nid)
        if blocked:
            # 闸门挡回：本次按下不算处决，不按所听重排，挂账照旧
            crossing = om.latest_crossing(conn, nid)
            view = om.order_view(conn, nid)
            result = blocked
        else:
            if crossed:
                # 听下次处决：按下这一次有效处决时按当前压规重排，再按重排后口径收口
                om.apply_reorder(conn, nid, crossed)
            crossing = om.latest_crossing(conn, nid)
            view = om.order_view(conn, nid)
            result = "成功"
            if (
                crossing
                and crossing.get("status") in ("待重排", "已重排")
                and crossing.get("pre_head_name")
                and name == crossing["pre_head_name"]
                and name != view["首位"]
                and (view["待重排"] or score >= float(rules.get("trigger_score") or 85))
            ):
                # 已在高压或重排未收口，却仍按过阈前旧首位点名：不许成功回执，也不落杀
                result = "失败:旧序点名"
            else:
                conn.execute("UPDATE procs SET alive='否' WHERE id=?", (body.proc_id,))
                om.bump_pressure(conn, nid, -int(proc["rss_mb"]), count=False)
                score = float(om.get_pressure(conn, nid).get("score") or 0)
        order_head = view["首位"]
        order_at = (crossing or {}).get("reorder_at") or now()
        if not blocked and view["待重排"]:
            # 兜底：高压挂账未收口不得留成功回执（正常路径不会走到）
            result = "失败:候选未重排"
        crossing = om.latest_crossing(conn, nid)
        conn.execute(
            "INSERT INTO kill_log(node_id, proc_id, proc_name, result, score_seen, at, "
            "order_head, order_at, crossing_id) VALUES (?,?,?,?,?,?,?,?,?)",
            (nid, body.proc_id, name, result, score, now(),
             order_head, order_at, (crossing or {}).get("id")),
        )
        om.add_event(conn, nid, "处决", f"{result}|{name}|首位{order_head}")
        om.refresh_verify(conn, nid)
        head_matches = "是" if order_head == name else "否"
        return {
            "结果": result,
            "进程": name,
            "压感分": score,
            "首位": order_head,
            "首位一致": head_matches,
            "过阈": crossing,
            "听法": om.get_listen(conn),
        }


@router.get("/限流")
def throttle_get():
    with db() as conn:
        nid = om.active_node_id(conn)
        return {"节点": nid, "限流": om.get_throttle(conn, nid), "压规": om.get_rules(conn)}


@router.post("/限流")
def throttle_set(body: ThrottleIn):
    with db() as conn:
        nid = om.active_node_id(conn)
        conn.execute(
            "UPDATE throttle SET mode=?, cap_mb=?, at=? WHERE node_id=?",
            (body.mode, body.cap_mb, now(), nid),
        )
        if body.mode == "开启":
            conn.execute(
                "UPDATE rules SET throttle_only='是' WHERE id=1"
            )
        om.add_event(conn, nid, "限流", f"{body.mode}|{body.cap_mb}")
        om.refresh_verify(conn, nid)
        return {"节点": nid, "限流": om.get_throttle(conn, nid)}


@router.get("/护名")
def protect_list():
    with db() as conn:
        nid = om.active_node_id(conn)
        rows = conn.execute(
            """
            SELECT pr.*, p.name AS proc_name FROM protect pr
            JOIN procs p ON p.id = pr.proc_id
            WHERE pr.node_id=? ORDER BY pr.id
            """,
            (nid,),
        ).fetchall()
        return {"节点": nid, "护名": [row_dict(r) for r in rows]}


@router.post("/护名")
def protect_add(body: ProtectIn):
    with db() as conn:
        nid = om.active_node_id(conn)
        proc = conn.execute(
            "SELECT id FROM procs WHERE id=? AND node_id=?", (body.proc_id, nid)
        ).fetchone()
        if not proc:
            raise HTTPException(404, "进程不存在")
        conn.execute(
            "INSERT INTO protect(node_id, proc_id, reason, expires_at, active) VALUES (?,?,?,?, '是')",
            (nid, body.proc_id, body.reason, body.expires_at),
        )
        conn.execute("UPDATE procs SET protected='是' WHERE id=?", (body.proc_id,))
        om.add_event(conn, nid, "护名", f"+{body.proc_id}")
        om.refresh_verify(conn, nid)
        return {"结果": "成功"}


@router.post("/护名/切换")
def protect_toggle(body: ProtectToggleIn):
    with db() as conn:
        nid = om.active_node_id(conn)
        row = conn.execute("SELECT * FROM protect WHERE id=? AND node_id=?", (body.id, nid)).fetchone()
        if not row:
            raise HTTPException(404, "护名不存在")
        conn.execute("UPDATE protect SET active=? WHERE id=?", (body.active, body.id))
        if body.active != "是":
            conn.execute("UPDATE procs SET protected='否' WHERE id=?", (row["proc_id"],))
        om.add_event(conn, nid, "护名切换", f"{body.id}->{body.active}")
        om.refresh_verify(conn, nid)
        return {"结果": "成功"}


@router.get("/群组")
def groups_list():
    with db() as conn:
        nid = om.active_node_id(conn)
        groups = conn.execute(
            "SELECT * FROM groups WHERE node_id=? ORDER BY id", (nid,)
        ).fetchall()
        members = conn.execute(
            "SELECT id, name, rss_mb, group_id, alive FROM procs WHERE node_id=? ORDER BY id",
            (nid,),
        ).fetchall()
        return {
            "节点": nid,
            "群组": [row_dict(r) for r in groups],
            "成员": [row_dict(r) for r in members],
        }


@router.post("/群组/迁入")
def group_move(body: GroupMoveIn):
    with db() as conn:
        nid = om.active_node_id(conn)
        g = conn.execute(
            "SELECT id FROM groups WHERE id=? AND node_id=?", (body.group_id, nid)
        ).fetchone()
        if not g:
            raise HTTPException(404, "群组不存在")
        conn.execute(
            "UPDATE procs SET group_id=? WHERE id=? AND node_id=?",
            (body.group_id, body.proc_id, nid),
        )
        om.add_event(conn, nid, "迁群", f"{body.proc_id}->{body.group_id}")
        om.refresh_verify(conn, nid)
        return {"结果": "成功"}


@router.get("/水位")
def watermarks_get():
    with db() as conn:
        nid = om.active_node_id(conn)
        return {"节点": nid, "水位": om.get_watermarks(conn, nid)}


@router.post("/水位")
def watermarks_set(body: WatermarkIn):
    with db() as conn:
        nid = om.active_node_id(conn)
        cur = om.get_watermarks(conn, nid)
        low = body.low_pct if body.low_pct is not None else cur["low_pct"]
        high = body.high_pct if body.high_pct is not None else cur["high_pct"]
        crit = body.crit_pct if body.crit_pct is not None else cur["crit_pct"]
        conn.execute(
            "UPDATE watermarks SET low_pct=?, high_pct=?, crit_pct=? WHERE node_id=?",
            (low, high, crit, nid),
        )
        om.add_event(conn, nid, "改水位", f"{low}/{high}/{crit}")
        om.refresh_verify(conn, nid)
        return {"节点": nid, "水位": om.get_watermarks(conn, nid)}


@router.get("/压规")
def rules_get():
    with db() as conn:
        return {"压规": om.get_rules(conn)}

@router.post("/压规")
def rules_set(body: RulesIn):
    with db() as conn:
        cur = om.get_rules(conn)
        fields = {
            "trigger_score": body.trigger_score if body.trigger_score is not None else cur["trigger_score"],
            "sort_key": body.sort_key if body.sort_key is not None else cur["sort_key"],
            "allow_kill": body.allow_kill if body.allow_kill is not None else cur["allow_kill"],
            "throttle_only": body.throttle_only if body.throttle_only is not None else cur["throttle_only"],
            "frozen": body.frozen if body.frozen is not None else cur["frozen"],
            "listen": body.listen if body.listen is not None else (cur.get("listen") or "过阈当下"),
        }
        if fields["listen"] not in ("过阈当下", "下次处决"):
            raise HTTPException(422, "听法只能是 过阈当下 或 下次处决")
        conn.execute(
            "UPDATE rules SET trigger_score=?, sort_key=?, allow_kill=?, throttle_only=?, frozen=?, listen=? WHERE id=1",
            (fields["trigger_score"], fields["sort_key"], fields["allow_kill"], fields["throttle_only"], fields["frozen"], fields["listen"]),
        )
        om.add_event(conn, om.active_node_id(conn), "改压规", str(fields))
        # 听法只对之后新发生的过阈生效；已在途的过阈行按它发生时的听法收口，不翻听。
        om.refresh_verify(conn, om.active_node_id(conn))
        return {"压规": om.get_rules(conn)}


@router.get("/杀迹")
def events_list():
    with db() as conn:
        nid = om.active_node_id(conn)
        om.ensure_cold_crossing(conn, nid)
        rows = conn.execute(
            "SELECT * FROM events WHERE node_id=? ORDER BY id DESC LIMIT 50", (nid,)
        ).fetchall()
        return {"节点": nid, "杀迹": [row_dict(r) for r in rows], "过阈": om.latest_crossing(conn, nid)}


@router.get("/半压")
def inflight_list():
    with db() as conn:
        nid = om.active_node_id(conn)
        rows = conn.execute(
            "SELECT * FROM inflight WHERE node_id=? ORDER BY id DESC LIMIT 30", (nid,)
        ).fetchall()
        return {"节点": nid, "半压": [row_dict(r) for r in rows]}


@router.post("/半压")
def inflight_open(body: InflightIn):
    with db() as conn:
        nid = om.active_node_id(conn)
        p = om.get_pressure(conn, nid)
        conn.execute(
            "INSERT INTO inflight(node_id, kind, target, state, score_at_start, at) VALUES (?,?,?,?,?,?)",
            (nid, body.kind, body.target, "进行中", float(p.get("score") or 0), now()),
        )
        om.add_event(conn, nid, "半压开", body.target)
        return {"结果": "成功"}


@router.post("/半压/收口")
def inflight_finish(body: InflightFinishIn):
    with db() as conn:
        nid = om.active_node_id(conn)
        row = conn.execute(
            "SELECT * FROM inflight WHERE id=? AND node_id=?", (body.id, nid)
        ).fetchone()
        if not row:
            raise HTTPException(404, "半压行不存在")
        state = "完成" if body.success else "失败"
        conn.execute("UPDATE inflight SET state=? WHERE id=?", (state, body.id))
        # 半截加压失败：候选与压感同回——回落到起压分，作废对应过阈行并复原旧序
        crossed = conn.execute(
            "SELECT * FROM crossings WHERE node_id=? AND inflight_id=? ORDER BY id DESC LIMIT 1",
            (nid, body.id),
        ).fetchone()
        if not body.success and crossed and crossed["status"] in ("待重排", "已重排"):
            cur = om.get_pressure(conn, nid)
            delta = float(cur.get("score") or 0) - float(crossed["pre_score"])
            if delta > 0:
                total = int(cur.get("total_mb") or 0)
                back_mb = int(round(delta / 100.0 * total)) if total else 0
                if back_mb:
                    om.bump_pressure(conn, nid, -back_mb, count=False)
            conn.execute(
                "UPDATE crossings SET status='作废', reorder_at=NULL, post_head_id=NULL, post_head_name='' WHERE id=?",
                (crossed["id"],),
            )
            pre_seq = json.loads(crossed["pre_order_json"] or "[]")
            if pre_seq:
                om.snapshot_order(conn, nid, pre_seq)
            om.add_event(conn, nid, "半压回", f"{body.id}|失败|压感候选同回")
        om.add_event(conn, nid, "半压收", f"{body.id}|{state}")
        om.refresh_verify(conn, nid)
        return {"结果": state, "压感": om.get_pressure(conn, nid)}


@router.get("/对读")
def verify_get():
    with db() as conn:
        nid = om.active_node_id(conn)
        om.ensure_cold_crossing(conn, nid)
        om.refresh_verify(conn, nid)
        rows = conn.execute(
            "SELECT * FROM verify_proj WHERE node_id=? ORDER BY id", (nid,)
        ).fetchall()
        view = om.order_view(conn, nid)
        return {
            "节点": nid,
            "投影": [row_dict(r) for r in rows],
            "压感": om.get_pressure(conn, nid),
            "听法": view["听法"],
            "过阈": view["过阈"],
            "待重排": view["待重排"],
            "首位": view["首位"],
            "旧序首位": view["旧序首位"],
        }


@router.get("/急释")
def reclaim_list():
    with db() as conn:
        nid = om.active_node_id(conn)
        rows = conn.execute(
            "SELECT * FROM reclaim_log WHERE node_id=? ORDER BY id DESC LIMIT 30", (nid,)
        ).fetchall()
        return {"节点": nid, "急释": [row_dict(r) for r in rows]}


@router.post("/急释")
def reclaim_do(body: ReclaimIn):
    with db() as conn:
        nid = om.active_node_id(conn)
        freed = abs(int(body.freed_mb))
        om.bump_pressure(conn, nid, -freed, count=False)
        conn.execute(
            "INSERT INTO reclaim_log(node_id, freed_mb, result, at) VALUES (?,?,?,?)",
            (nid, freed, "成功", now()),
        )
        om.add_event(conn, nid, "急释", f"-{freed}MB")
        # 急释清序不得冒充过阈重排时机：只在不救回阈上时让本拍退场，不重排、不写序
        rules = om.get_rules(conn)
        score = float(om.get_pressure(conn, nid).get("score") or 0)
        if score < float(rules.get("trigger_score") or 85):
            pend = om.pending_crossing(conn, nid)
            if pend:
                conn.execute("UPDATE crossings SET status='回落' WHERE id=?", (pend["id"],))
                om.add_event(conn, nid, "回落", "急释退场，不当作重排时机")
        om.refresh_verify(conn, nid)
        return {"结果": "成功", "释放": freed, "压感": om.get_pressure(conn, nid)}


@router.get("/节点")
def nodes_list():
    with db() as conn:
        rows = conn.execute("SELECT * FROM nodes ORDER BY id").fetchall()
        return {"节点": [row_dict(r) for r in rows], "当前": om.active_node_id(conn)}


@router.post("/节点/切换")
def nodes_switch(body: NodeIn):
    with db() as conn:
        row = conn.execute("SELECT id FROM nodes WHERE id=?", (body.node_id,)).fetchone()
        if not row:
            raise HTTPException(404, "节点不存在")
        conn.execute("UPDATE nodes SET active='否'")
        conn.execute("UPDATE nodes SET active='是' WHERE id=?", (body.node_id,))
        om.add_event(conn, body.node_id, "切节点", str(body.node_id))
        om.refresh_verify(conn, body.node_id)
        return {"当前": body.node_id}
