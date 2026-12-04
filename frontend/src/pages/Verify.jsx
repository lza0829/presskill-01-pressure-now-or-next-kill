import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Verify() {
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const load = () => api("/对读").then(setData).catch((e) => setErr(String(e.message || e)));
  useEffect(() => { load(); }, []);
  const trig = data?.过阈 || {};
  return (
    <div>
      <h1>对读</h1>
      <p className="lead">压力册、进程台账、限流态、候选序投影互证；只旁读，不另起第二听法。</p>
      {err && <div className="err">{err}</div>}
      <div className="grid">
        {(data?.投影 || []).map((r) => (
          <div className="card" key={r.id}>
            <h2>{r.kind}</h2>
            <div className="muted" style={{ fontSize: 14 }}>{r.projection}</div>
            <div className="muted" style={{ marginTop: 8 }}>{r.at}</div>
          </div>
        ))}
      </div>
      <div className="card" style={{ marginTop: 12 }}>
        <h2>过阈对读</h2>
        {trig.status ? (
          <div className="muted" style={{ lineHeight: 1.8 }}>
            听法 {data?.听法} · 待重排 {data?.待重排 ? "是" : "否"}<br />
            触发 {trig.trigger_score} · 前 {trig.pre_score} → 后 {trig.post_score}<br />
            过阈前首位 {trig.pre_head_name || "-"} · 过阈后首位 {trig.post_head_name || "-"}<br />
            当前首位 {data?.首位 || "-"} · 旧序首位 {data?.旧序首位 || "-"}<br />
            加压计数 {trig.bump_before} → {trig.bump_after} · 状态 {trig.status}<br />
            过阈拓印 {trig.at} · 重排时刻 {trig.reorder_at || "-"}
          </div>
        ) : <div className="muted">无过阈行。压力分需越触发分。</div>}
      </div>
      <div className="muted" style={{ marginTop: 12 }}>实测压感分 {data?.压感?.score ?? "-"} · 占用 {data?.压感?.used_mb ?? "-"}/{data?.压感?.total_mb ?? "-"}</div>
      <div className="row"><button onClick={load}>刷新投影</button></div>
    </div>
  );
}
