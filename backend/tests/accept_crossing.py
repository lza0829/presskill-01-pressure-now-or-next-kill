import sys
import httpx
"""过阈后候选听谁 —— 两听法对称验收。

用法：先起 API（全新库），再 `python tests/accept_crossing.py http://127.0.0.1:PORT/api`。
脚本会连续杀进程，不能在同一库上重复跑；重开/冷启动四项需单独验。"""

B = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:12944/api"
c = httpx.Client(base_url=B, timeout=10)
fails = []


def ok(cond, label):
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        fails.append(label)


def g(p):
    r = c.get(p)
    r.raise_for_status()
    return r.json()


def post(p, body=None):
    r = c.post(p, json=body or {})
    r.raise_for_status()
    return r.json()


def set_listen(v):
    post("/压规", {"listen": v})


def cand():
    return g("/候选")


def bump(n):
    return post("/压感/加压", {"delta_mb": n})


def normalize():
    """把压感、压规、护名、限流、过阈挂账都归位，保证脚本可重复跑。"""
    post("/压规", {"sort_key": "oom_score", "allow_kill": "是", "throttle_only": "否",
                   "frozen": "否", "trigger_score": 85.0})
    g("/候选")  # 触发冷启动补拓印（若分已在阈上）
    # 若已在阈上，先降压退场
    cur = float(g("/压感")["压感"]["score"])
    if cur >= 85.0:
        post("/压感/降压", {"delta_mb": int(cur - 40)})
    # 清掉所有进行中的半压行，避免后续误绑
    for row in g("/半压")["半压"]:
        if row["state"] == "进行中":
            post("/半压/收口", {"id": row["id"], "success": True})
    # 关掉限流
    post("/限流", {"mode": "关闭", "cap_mb": 0})
    return float(g("/压感")["压感"]["score"])


print("=== 0. 缺压规触发分旁读时未加压前对拍先红 ===")
normalize()
alive = [x for x in cand()["现算序"] if x["可杀"] == "是"]
if len(alive) < 2:
    print("!! 可用可杀进程不足 2 个（前一轮已杀），本脚本须在全新库上跑：rm 库后重启 API")
    sys.exit(2)
cc = cand()
ok("trigger_score" in (cc.get("压规") or {}), "候选页旁读带出压规触发分")
ok(float(cc["压规"]["trigger_score"]) > 0, "触发分非零可抄")
before_bump = g("/压感")["压感"]["bump_count"]
ok(isinstance(before_bump, int), "加压计数可抄")

print("=== 1. 听过阈当下：加压过触发分，同窗抄四格 ===")
set_listen("过阈当下")
p0 = g("/压感")
pre_score = p0["压感"]["score"]
pre_count = p0["压感"]["bump_count"]
head0 = cand()["首位"]
bump(400)
p1 = g("/压感")
cc = cand()
ok(p1["压感"]["score"] > pre_score, f"压力分上升 {pre_score}->{p1['压感']['score']}")
ok(p1["压感"]["score"] >= cc["压规"]["trigger_score"], "压力分已过触发分")
ok(p1["压感"]["bump_count"] - pre_count == 1, f"加压计数差值=1（{pre_count}->{p1['压感']['bump_count']}）")
trig = cc["过阈"]
ok(trig.get("status") == "已重排", "听过阈当下：过阈即重排收口")
ok(trig.get("listened") == "过阈当下", "过阈行记下所听")
ok(cc["待重排"] is False, "听过阈当下：无待重排残留")
ok(trig.get("pre_head_name") == head0, f"过阈前首位拓印={head0}")
ok(trig.get("post_head_name") == cc["首位"], f"过阈后首位={cc['首位']}")
ok(cc["首位"] == head0, "排序键未变时，过阈当下重排不该改首位（旧序=新序可证）")

print("=== 2. 由于排序键不同才有可辨的新首位；改用 rss 排序后再过阈 ===")
post("/压规", {"sort_key": "rss_mb"})
post("/压感/降压", {"delta_mb": 400})
p2 = g("/压感")
ok(p2["压感"]["score"] < (cc["压规"]["trigger_score"]), "降压回落到触发分下，退场")
old_head = cand()["首位"]
set_listen("下次处决")
print("   旧序首位（rss 键）=", old_head)
h0_count = g("/压感")["压感"]["bump_count"]
bump(400)
p3 = g("/压感")
cc3 = cand()
ok(p3["压感"]["score"] >= cc3["压规"]["trigger_score"], "再次过触发分")
ok(p3["压感"]["bump_count"] - h0_count == 1, "第二轮加压计数差值=1（不翻听、不重计）")
ok(cc3["听法"] == "下次处决", "听法为下次处决")
ok(cc3["待重排"] is True, "听下次处决：过阈后候选仍旧序待重排")
ok(cc3["首位"] == old_head, "过阈后首位仍为旧序首位")
ok(cc3["过阈"]["status"] == "待重排", "过阈行状态待重排")
ok(cc3["旧序首位"] == old_head, "旧序旁读首位可抄")
ok(cc3["过阈"]["listened"] == "下次处决", "过阈行记听下次处决")

print("=== 3. 未处决不得重排；过阈后不处决只刷压感与候选 ===")
for _ in range(3):
    cand(); g("/压感"); g("/对读")
ok(cand()["待重排"] is True, "反复刷页仍未擅自重排")
ok(cand()["首位"] == old_head, "反复刷页首位仍是旧序")

print("=== 4. 下次处决按下：先重排，回执须点重排后首位 ===")
cc4 = cand()
new_order = [x["name"] for x in cc4["候选"]]  # 当前按压规现算的序（下次处决应采的口径）
live_head_expected = new_order[0]
print("   过期旧首位=", old_head, " 重排后首位应为=", live_head_expected)
r = post("/处决", {"proc_id": int(cc4["候选"][0]["id"])})
ok(r["结果"].startswith("成功"), "处决成功")
ok(r["首位"] == live_head_expected, f"回执首位={r['首位']} 等于重排后首位")
ok(r["首位一致"] == "是", "回执进程名与重排后首位一致")
ok(r["过阈"]["status"] == "已重排", "重排已落盘")
cc5 = cand()
ok(cc5["待重排"] is False, "重排后无待重排")
ok(cc5["过阈"]["post_head_name"] == r["首位"], "过阈后首位回执与投影一致")

print("=== 4b. 待重排期间改排序键：旧首位若被点名，不得拿成功回执 ===")
cur = float(g("/压感")["压感"]["score"])
if cur >= float(cand()["压规"]["trigger_score"]):
    post("/压感/降压", {"delta_mb": int(cur - 40)})
post("/压规", {"sort_key": "oom_score", "listen": "下次处决"})
sc = float(g("/压感")["压感"]["score"])
trig4 = float(cand()["压规"]["trigger_score"])
need4 = int((trig4 - sc) / 100.0 * 8192) + 120
bump(need4)
c_b = cand()
old_head_b = c_b["旧序首位"]
new_head_b = old_head_b
chosen_key = None
for key in ("rss_mb", "started_at", "oom_score"):
    post("/压规", {"sort_key": key})
    c_try = cand()
    if c_try["现算首位"] != old_head_b:
        new_head_b = c_try["现算首位"]
        chosen_key = key
        break
if chosen_key is not None:
    ok(True, f"找到与旧首位可辨的排序键 {chosen_key}：{old_head_b} -> {new_head_b}")
    c_new = cand()
    ok(c_new["待重排"] is True, "改排序键不冒充重排，仍待重排")
    # 故意按旧首位点名：必须挡住
    old_id = next(x["id"] for x in c_new["旧序"] if x["name"] == old_head_b)
    r_old = post("/处决", {"proc_id": int(old_id)})
    ok(r_old["结果"] == "失败:旧序点名", f"点旧首位被挡：{r_old['结果']}")
    ok(r_old["首位"] == new_head_b, f"回执首位仍记重排后口径 {r_old['首位']}")
    # 按新首位点名：成功
    r_b = post("/处决", {"proc_id": int(c_new["现算序"][0]["id"])})
    ok(r_b["结果"].startswith("成功") and r_b["首位"] == new_head_b, f"按新首位成功：{r_b['结果']} 首位{r_b['首位']}")
    ok(r_b["首位一致"] == "是", "回执进程名与首位一致")
else:
    ok(False, "未能造出与旧首位可辨的排序变化（现有候选不足以分辨）")
post("/压规", {"sort_key": "oom_score"})

print("=== 5. 杀迹点名时刻晚于过阈 ===")
ev = g("/杀迹")
trig_at = ev["过阈"]["at"]
reorder_at = ev["过阈"].get("reorder_at")
ok(reorder_at and reorder_at > trig_at, f"重排时刻{reorder_at} > 过阈拓印{trig_at}")
last_rec = g("/处决")["回执"][0]
ok(last_rec["at"] > trig_at, "最近回执晚于过阈拓印")

print("=== 6. 备节点不吃主节点过阈改序 ===")
post("/节点/切换", {"node_id": 2})
c2 = cand()
ok(c2["节点"] == 2, "切到备节点")
ok(c2["过阈"] == {}, "备节点无过阈行")
ok(c2["听法"] == "下次处决", "备节点读同一压规听法")
p2n = g("/压感")["压感"]
ok(abs(float(p2n["score"]) - 25.6) < 0.2, "备节点压力分未被主节点过阈带走")
post("/节点/切换", {"node_id": 1})

print("=== 7. 连续加压两轮：第二轮不得翻听 ===")
normalize()
set_listen("下次处决")
lo = g("/压感")["压感"]["bump_count"]
trig_now = float(cand()["压规"]["trigger_score"])
sc = float(g("/压感")["压感"]["score"])
need = int((trig_now - sc) / 100.0 * 8192) + 200
bump(need)
mid = cand()
ok(mid["过阈"]["status"] == "待重排" and mid["过阈"]["listened"] == "下次处决", "第一轮过阈记听下次处决")
ok(mid["待重排"] is True, "第一轮后待重排")
# 不处决，再压一轮（仍在阈上）
bump(need)
after = cand()
ok(after["过阈"]["id"] == mid["过阈"]["id"], "第二轮未另起过阈行（已在阈上不重复拓印）")
ok(after["过阈"]["listened"] == "下次处决", "第二轮未翻听")
ok(after["待重排"] is True, "第二轮仍待重排")
ok(g("/压感")["压感"]["bump_count"] - lo == 2, "两轮加压计数+2可抄")

print("=== 8. 半截加压失败：候选与压感同回 ===")
# 先退回阈下，重新制造一次过阈 + 自动半压，再掐失败
cur = float(g("/压感")["压感"]["score"])
if cur >= float(cand()["压规"]["trigger_score"]):
    post("/压感/降压", {"delta_mb": int(cur - 50)})
set_listen("下次处决")
lo2 = float(g("/压感")["压感"]["score"])
trig2 = float(cand()["压规"]["trigger_score"])
need2 = int((trig2 - lo2) / 100.0 * 8192) + 150
bump(need2)
ccx = cand()
my_inflight = ccx["过阈"]["inflight_id"]
ok(my_inflight is not None, "过阈自动半压行已挂上")
pre_fail_score = g("/压感")["压感"]["score"]
pre_fail_head = ccx["首位"]
post("/半压/收口", {"id": my_inflight, "success": False})
pf = g("/压感")["压感"]
cf = cand()
ok(pf["score"] < pre_fail_score, f"半截失败后压感回 {pre_fail_score}->{pf['score']}")
ok(pf["score"] < trig2, "回落到触发分下")
ok(cf["过阈"]["status"] == "作废", "半截失败后过阈行作废")
ok(cf["待重排"] is False, "半截失败后不挂待重排")
ok(cf["首位"] == pre_fail_head, "候选序未因失败而改走新序")

print("=== 9. 对读只旁读，未起第三听法 ===")
v = g("/对读")
kinds = [x["kind"] for x in v["投影"]]
ok("候选序" in kinds, "对读投影含候选序")
ok(len([k for k in kinds if "听" in k]) <= 1, "对读未另起第二听法")
ok(v["听法"] in ("过阈当下", "下次处决"), "对读听法取值合法")

print("=== 10. 护名、限流旁证不得替代过阈重排 ===")
# 制造待重排
normalize()
set_listen("下次处决")
sc = float(g("/压感")["压感"]["score"])
trig = float(cand()["压规"]["trigger_score"])
bump(int((trig - sc) / 100.0 * 8192) + 150)
ok(cand()["待重排"] is True, "待重排就绪")
# 加护名：不得让待重排消失
head_id = next(x["id"] for x in cand()["旧序"][:1]) if cand()["旧序"] else 0
if head_id:
    post("/护名", {"proc_id": int(head_id), "reason": "旁证护名"})
    c_after = cand()
    ok(c_after["待重排"] is True, "加护名未替代重排（仍待重排）")
    ok(c_after["过阈"]["status"] == "待重排", "护名未改过阈行状态")
# 开限流：不得让待重排消失、不得重排
post("/限流", {"mode": "开启", "cap_mb": 512})
c_lim = cand()
ok(c_lim["待重排"] is True, "开限流未替代重排（仍待重排）")
post("/限流", {"mode": "关闭", "cap_mb": 0})
# 解护名
if head_id:
    prs = g("/护名")["护名"]
    for pr in prs:
        if pr["proc_id"] == int(head_id) and pr["active"] == "是":
            post("/护名/切换", {"id": pr["id"], "active": "否"})

print("=== 11. 冷启动高温旧序:首屏立即暴露听法 ===")
normalize()
set_listen("下次处决")
sc = float(g("/压感")["压感"]["score"])
trig = float(cand()["压规"]["trigger_score"])
bump(int((trig - sc) / 100.0 * 8192) + 150)
ok(cand()["待重排"] is True, "冷启动前待重排就绪")
print("   (进程重开验证在脚本外单独执行:四格仍可读且只支一侧)")

print("=== 12. 减弱旁路:降压回落只退场不写序,护名/限流不替代重排(已由 10 覆盖) ===")
# 造待重排后降压回落,旧序不应被视为重排
sc = float(g("/压感")["压感"]["score"])
trig = float(cand()["压规"]["trigger_score"])
bump(int((trig - sc) / 100.0 * 8192) + 150)
c_p = cand()
ok(c_p["待重排"] is True, "待重排就绪")
ok(c_p["过阈"]["reorder_at"] is None, "回落前未写重排时刻")
post("/压感/降压", {"delta_mb": 400})
c_r = cand()
ok(c_r["待重排"] is False, "回落后不再挂待重排")
ok(c_r["过阈"]["status"] == "回落", "过阈行标为回落")
ok(c_r["过阈"]["reorder_at"] is None, "回落路径未写重排时刻(不冒充重排)")
ok(c_r["首位"] == c_p["首位"], "回落后首位未被改走")
post("/压感/降压", {"delta_mb": 200})
normalize()

print("\n== 汇总 ==")
if fails:
    print(f"{len(fails)} 条 FAIL:")
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("全部 PASS")
