from __future__ import annotations
import json
import sqlite3
from app.services.common import now, row_dict


def active_node_id(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT id FROM nodes WHERE active='是' ORDER BY id LIMIT 1").fetchone()
    if not row:
        raise RuntimeError("无活动节点")
    return int(row["id"])


def get_pressure(conn: sqlite3.Connection, node_id: int) -> dict:
    row = conn.execute("SELECT * FROM pressure WHERE node_id=?", (node_id,)).fetchone()
    return row_dict(row)


def get_rules(conn: sqlite3.Connection) -> dict:
    row = conn.execute("SELECT * FROM rules WHERE id=1").fetchone()
    return row_dict(row)


def get_watermarks(conn: sqlite3.Connection, node_id: int) -> dict:
    row = conn.execute("SELECT * FROM watermarks WHERE node_id=?", (node_id,)).fetchone()
    return row_dict(row)


def get_throttle(conn: sqlite3.Connection, node_id: int) -> dict:
    row = conn.execute("SELECT * FROM throttle WHERE node_id=?", (node_id,)).fetchone()
    return row_dict(row)


def add_event(conn: sqlite3.Connection, node_id: int, kind: str, detail: str = "") -> None:
    conn.execute(
        "INSERT INTO events(node_id, kind, detail, at) VALUES (?,?,?,?)",
        (node_id, kind, detail, now()),
    )


def protected_ids(conn: sqlite3.Connection, node_id: int) -> set[int]:
    rows = conn.execute(
        "SELECT proc_id FROM protect WHERE node_id=? AND active='是'",
        (node_id,),
    ).fetchall()
    ids = {int(r["proc_id"]) for r in rows}
    for r in conn.execute(
        "SELECT id FROM procs WHERE node_id=? AND protected='是' AND alive='是'",
        (node_id,),
    ):
        ids.add(int(r["id"]))
    return ids


def list_candidates(conn: sqlite3.Connection, node_id: int) -> list[dict]:
    """当前可杀队列。过阈待重排（听下次处决）时沿用已落盘的旧序。"""
    rules = get_rules(conn)
    sort_key = (rules or {}).get("sort_key") or "oom_score"
    rows = conn.execute(
        "SELECT * FROM procs WHERE node_id=? AND alive='是' ORDER BY id",
        (node_id,),
    ).fetchall()
    prot = protected_ids(conn, node_id)
    items = []
    for r in rows:
        d = row_dict(r)
        d["受护"] = "是" if int(d["id"]) in prot else "否"
        d["可杀"] = "否" if d["受护"] == "是" else "是"
        items.append(d)
    if sort_key == "rss_mb":
        items.sort(key=lambda x: (-int(x["rss_mb"]), int(x["id"])))
    elif sort_key == "started_at":
        items.sort(key=lambda x: (x["started_at"], -int(x["oom_score"])))
    else:
        items.sort(key=lambda x: (-int(x["oom_score"]), -int(x["rss_mb"]), int(x["id"])))
    items.sort(key=lambda x: (0 if x["可杀"] == "是" else 1,))
    return items


def live_order(conn: sqlite3.Connection, node_id: int) -> list[dict]:
    """按当前压规现算的序，不落盘。"""
    return list_candidates(conn, node_id)


def refresh_verify(conn: sqlite3.Connection, node_id: int) -> None:
    p = get_pressure(conn, node_id)
    alive = conn.execute(
        "SELECT COUNT(*) AS c, COALESCE(SUM(rss_mb),0) AS s FROM procs WHERE node_id=? AND alive='是'",
        (node_id,),
    ).fetchone()
    dead = conn.execute(
        "SELECT COUNT(*) AS c FROM procs WHERE node_id=? AND alive='否'",
        (node_id,),
    ).fetchone()
    th = get_throttle(conn, node_id)
    rules = get_rules(conn)
    order = conn.execute(
        "SELECT rank, name FROM cand_order WHERE node_id=? ORDER BY rank", (node_id,)
    ).fetchall()
    order_head = order[0]["name"] if order else ""
    pend = pending_crossing(conn, node_id)
    listen = get_listen(conn)
    projections = [
        ("压力册", f"占用{p.get('used_mb',0)}/{p.get('total_mb',0)} 分{p.get('score',0)}"),
        ("进程台账", f"存活{alive['c']} RSS合计{alive['s']} 已死{dead['c']}"),
        ("限流态", f"{th.get('mode','无')}|帽{th.get('cap_mb',0)}"),
        (
            "候选序",
            f"听{listen}|{ '待重排' if pend else '已收口'}|落盘首位{order_head}"
            f"|触发{(rules or {}).get('trigger_score')}",
        ),
    ]
    conn.execute("DELETE FROM verify_proj WHERE node_id=?", (node_id,))
    ts = now()
    for kind, proj in projections:
        conn.execute(
            "INSERT INTO verify_proj(node_id, kind, projection, at) VALUES (?,?,?,?)",
            (node_id, kind, proj, ts),
        )


def recompute_score(conn: sqlite3.Connection, node_id: int) -> float:
    p = get_pressure(conn, node_id)
    if not p or not p.get("total_mb"):
        return 0.0
    used = int(p["used_mb"])
    total = int(p["total_mb"])
    score = round(used / total * 100.0, 1)
    conn.execute(
        "UPDATE pressure SET score=?, at=? WHERE node_id=?",
        (score, now(), node_id),
    )
    return score


def bump_pressure(
    conn: sqlite3.Connection, node_id: int, delta_mb: int, count: bool = True
) -> dict:
    p = get_pressure(conn, node_id)
    used = max(0, min(int(p["total_mb"]), int(p["used_mb"]) + delta_mb))
    if count:
        conn.execute(
            "UPDATE pressure SET used_mb=?, bump_count=COALESCE(bump_count,0)+1, at=? WHERE node_id=?",
            (used, now(), node_id),
        )
    else:
        conn.execute(
            "UPDATE pressure SET used_mb=?, at=? WHERE node_id=?",
            (used, now(), node_id),
        )
    score = recompute_score(conn, node_id)
    out = get_pressure(conn, node_id)
    out["score"] = score
    return out


def get_listen(conn: sqlite3.Connection) -> str:
    """压规旁读的听法：'过阈当下' 或 '下次处决'。"""
    rules = get_rules(conn)
    listen = (rules or {}).get("listen") or "过阈当下"
    return listen if listen in ("过阈当下", "下次处决") else "过阈当下"


def _order_payload(items: list[dict]) -> list[dict]:
    return [
        {"id": int(x["id"]), "name": x["name"], "可杀": x["可杀"], "rank": i + 1}
        for i, x in enumerate(items)
    ]


def snapshot_order(conn: sqlite3.Connection, node_id: int, items: list[dict] | None = None) -> list[dict]:
    ts = now()
    payload = _order_payload(items if items is not None else live_order(conn, node_id))
    conn.execute("DELETE FROM cand_order WHERE node_id=?", (node_id,))
    for row in payload:
        conn.execute(
            "INSERT INTO cand_order(node_id, rank, proc_id, name, at) VALUES (?,?,?,?,?)",
            (node_id, row["rank"], row["id"], row["name"], ts),
        )
    return payload


def get_snapshot(conn: sqlite3.Connection, node_id: int) -> dict:
    rows = conn.execute(
        "SELECT * FROM cand_order WHERE node_id=? ORDER BY rank", (node_id,)
    ).fetchall()
    if not rows:
        return {}
    return {
        "at": rows[0]["at"],
        "seq": [{"id": int(r["proc_id"]), "name": r["name"], "rank": int(r["rank"])} for r in rows],
        "head": rows[0]["name"],
        "head_id": int(rows[0]["proc_id"]),
    }


def head_of(items: list[dict]) -> dict:
    if not items:
        return {"id": None, "name": ""}
    head = items[0]
    return {"id": int(head["id"]), "name": head["name"]}


def _crossing_dict(row) -> dict:
    return row_dict(row)


def latest_crossing(conn: sqlite3.Connection, node_id: int) -> dict:
    row = conn.execute(
        "SELECT * FROM crossings WHERE node_id=? ORDER BY id DESC LIMIT 1", (node_id,)
    ).fetchone()
    return _crossing_dict(row)


def pending_crossing(conn: sqlite3.Connection, node_id: int) -> dict:
    """已过阈但尚未按所听完成重排的过阈行。"""
    row = conn.execute(
        "SELECT * FROM crossings WHERE node_id=? AND status='待重排' ORDER BY id DESC LIMIT 1",
        (node_id,),
    ).fetchone()
    return _crossing_dict(row)


def _insert_crossing(
    conn: sqlite3.Connection,
    node_id: int,
    *,
    source: str,
    trigger: float,
    pre: dict,
    post: dict,
    pre_head: dict,
    bump_before: int,
    bump_after: int,
    pre_seq: list[dict],
    inflight_id: int | None,
) -> dict:
    ts = now()
    cur = conn.execute(
        """
        INSERT INTO crossings(node_id, source, trigger_score, pre_score, post_score,
            pre_used_mb, post_used_mb, pre_head_id, pre_head_name, post_head_id, post_head_name,
            bump_before, bump_after, listened, status, pre_order_json, inflight_id, at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            node_id, source, float(trigger),
            float(pre.get("score") or 0), float(post.get("score") or 0),
            int(pre.get("used_mb") or 0), int(post.get("used_mb") or 0),
            pre_head.get("id"), pre_head.get("name", ""),
            None, "",
            int(bump_before), int(bump_after),
            get_listen(conn), "待重排", json.dumps(pre_seq, ensure_ascii=False), inflight_id, ts,
        ),
    )
    row = conn.execute("SELECT * FROM crossings WHERE id=?", (cur.lastrowid,)).fetchone()
    return _crossing_dict(row)


def maybe_cross_trigger(
    conn: sqlite3.Connection,
    node_id: int,
    pre: dict,
    post: dict,
    source: str = "加压",
    inflight_id: int | None = None,
) -> dict | None:
    """压力分首次越过触发分时拓印四格并登记过阈行。"""
    rules = get_rules(conn)
    if not rules or rules.get("trigger_score") is None:
        return None
    trigger = float(rules["trigger_score"])
    pre_score = float(pre.get("score") or 0)
    post_score = float(post.get("score") or 0)
    if not (pre_score < trigger <= post_score):
        return None
    pre_items = live_order(conn, node_id)
    pre_seq = _order_payload(pre_items)
    pre_head = head_of(pre_items)
    bump_before = int(pre.get("bump_count") or 0)
    bump_after = int(post.get("bump_count") or 0)
    if pre_seq:
        snapshot_order(conn, node_id, pre_items)
    rec = _insert_crossing(
        conn, node_id,
        source=source, trigger=trigger, pre=pre, post=post,
        pre_head=pre_head, bump_before=bump_before, bump_after=bump_after,
        pre_seq=pre_seq, inflight_id=inflight_id,
    )
    add_event(
        conn, node_id, "过阈",
        f"触发{trigger}|前{pre_score}->后{post_score}|前置首位{pre_head['name']}|计数{bump_before}->{bump_after}",
    )
    # 听下次处决：候选先仍旧序，等下一次处决按下时重排；听过阈当下：立刻重排。
    if get_listen(conn) == "过阈当下":
        apply_reorder(conn, node_id, rec)
        rec = latest_crossing(conn, node_id)
    return rec


def apply_reorder(conn: sqlite3.Connection, node_id: int, rec: dict | None = None) -> dict | None:
    """按压规把候选序落盘为当前序，并把过阈行收口为已重排。"""
    rec = rec or pending_crossing(conn, node_id)
    if not rec:
        return None
    items = live_order(conn, node_id)
    payload = snapshot_order(conn, node_id, items)
    head = payload[0] if payload else {"id": None, "name": "", "rank": 0}
    ts = now()
    listen = rec.get("listened") or get_listen(conn)
    conn.execute(
        "UPDATE crossings SET status='已重排', listened=?, post_head_id=?, post_head_name=?, "
        "post_score=?, reorder_at=? WHERE id=?",
        (listen, head.get("id"), head.get("name", ""),
         float(get_pressure(conn, node_id).get("score") or 0), ts, rec["id"]),
    )
    add_event(
        conn, node_id, "候选重排",
        f"触发{rec['trigger_score']}|首位{head.get('name','')}|听{listen}",
    )
    row = conn.execute("SELECT * FROM crossings WHERE id=?", (rec["id"],)).fetchone()
    return _crossing_dict(row) or None


def ensure_cold_crossing(conn: sqlite3.Connection, node_id: int) -> dict:
    """冷启动时压力分已在触发分之上而库中无过阈行：补拓印一次，首屏立即可读听法。"""
    if latest_crossing(conn, node_id):
        return {}
    rules = get_rules(conn)
    p = get_pressure(conn, node_id)
    if not rules or rules.get("trigger_score") is None or not p:
        return {}
    trigger = float(rules["trigger_score"])
    score = float(p.get("score") or 0)
    if score < trigger:
        return {}
    pre_items = live_order(conn, node_id)
    pre_seq = _order_payload(pre_items)
    pre_head = head_of(pre_items)
    if pre_seq:
        snapshot_order(conn, node_id, pre_items)
    rec = _insert_crossing(
        conn, node_id,
        source="冷启动", trigger=trigger,
        pre={**p, "score": score}, post={**p, "score": score},
        pre_head=pre_head,
        bump_before=int(p.get("bump_count") or 0), bump_after=int(p.get("bump_count") or 0),
        pre_seq=pre_seq, inflight_id=None,
    )
    add_event(conn, node_id, "冷启动过阈", f"分{score}>=触发{trigger}|旧序首位{pre_head['name']}")
    if get_listen(conn) == "过阈当下":
        apply_reorder(conn, node_id, rec)
    return latest_crossing(conn, node_id)


def order_view(conn: sqlite3.Connection, node_id: int) -> dict:
    """候选页读数：当前生效序与过阈拓印。"""
    ensure_cold_crossing(conn, node_id)
    rec = latest_crossing(conn, node_id)
    pend = pending_crossing(conn, node_id)
    snap = get_snapshot(conn, node_id)
    if pend:
        items = live_order(conn, node_id)
        by_id = {int(x["id"]): x for x in items}
        old_seq = snap.get("seq") or []
        stale = []
        for s in old_seq:
            live = by_id.get(int(s["id"]))
            if not live:
                continue
            stale.append({"id": int(s["id"]), "name": live["name"], "可杀": live["可杀"], "rank": len(stale) + 1})
        effective = list(stale)
    else:
        effective = [
            {"id": int(i["id"]), "name": i["name"], "可杀": i["可杀"], "rank": k + 1}
            for k, i in enumerate(live_order(conn, node_id))
        ]
        stale = []
    live_seq = [
        {"id": int(i["id"]), "name": i["name"], "可杀": i["可杀"], "rank": k + 1}
        for k, i in enumerate(live_order(conn, node_id))
    ]
    return {
        "听法": get_listen(conn),
        "过阈": rec,
        "待重排": bool(pend),
        "生效序": effective,
        "旧序": stale,
        "现算序": live_seq,
        "首位": effective[0]["name"] if effective else "",
        "现算首位": live_seq[0]["name"] if live_seq else "",
        "旧序首位": (snap.get("head") if pend else ""),
        "拓印": rec,
    }

