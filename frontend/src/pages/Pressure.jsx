import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Pressure() {
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const load = () => api("/压感").then(setData).catch((e) => setErr(String(e.message || e)));
  useEffect(() => { load(); }, []);
  const p = data?.压感 || {};
  const pct = p.total_mb ? Math.min(100, (p.used_mb / p.total_mb) * 100) : 0;
  const r = data?.压规 || {};
  const trig = data?.过阈 || {};
  const crossed = trig.status === "待重排" || trig.status === "已重排" || trig.status === "作废" || trig.status === "回落";
  const bump = async (delta) => {
    try {
      setErr("");
      await api(delta > 0 ? "/压感/加压" : "/压感/降压", { method: "POST", body: JSON.stringify({ delta_mb: Math.abs(delta) }) });
      load();
    } catch (e) { setErr(String(e.message || e)); }
  };
  return (
    <div>
      <h1>压感</h1>
      <p className="lead">看节点内存占用与压力分。过阈后候选听哪种落点，是候选页按压规听法收口的事。</p>
      {err && <div className="err">{err}</div>}
      <div className="grid">
        <div className="card">
          <h2>压力分</h2>
          <div className={`metric ${pct >= 85 ? "kill" : ""}`}>{p.score ?? "-"}</div>
          <div className="bar" style={{ marginTop: 10 }}><i style={{ width: `${pct}%` }} /></div>
          <div className="muted" style={{ marginTop: 8 }}>占用 {p.used_mb ?? "-"} / {p.total_mb ?? "-"} MB · 节点 {data?.节点 ?? "-"}</div>
          <div className="muted" style={{ marginTop: 8 }}>触发分 {r.trigger_score ?? "-"} · 加压计数 {p.bump_count ?? 0}</div>
        </div>
        <div className="card">
          <h2>水位旁读</h2>
          <div className="muted">低 {data?.水位?.low_pct ?? "-"}% · 高 {data?.水位?.high_pct ?? "-"}% · 危 {data?.水位?.crit_pct ?? "-"}%</div>
          <div className="muted" style={{ marginTop: 8 }}>采样 {p.at ?? "-"}</div>
          <div className="muted" style={{ marginTop: 8 }}>听法 {data?.听法 ?? "-"}{data?.待重排 ? " · 待重排" : ""}</div>
        </div>
        <div className="card">
          <h2>本拍过阈</h2>
          {crossed ? (
            <div className="muted" style={{ lineHeight: 1.7 }}>
              状态 {trig.status} · 听 {trig.listened || data?.听法}<br />
              前 {trig.pre_score} → 后 {trig.post_score}<br />
              过阈前首位 {trig.pre_head_name || "-"}<br />
              过阈后首位 {trig.post_head_name || "-"}<br />
              计数 {trig.bump_before} → {trig.bump_after}<br />
              拓印 {trig.at}
            </div>
          ) : <div className="muted">尚未过阈</div>}
        </div>
      </div>
      <div className="row">
        <button className="primary" onClick={() => bump(200)}>加压 +200</button>
        <button className="ghost" onClick={() => bump(-200)}>降压 -200</button>
        <button onClick={load}>刷新</button>
      </div>
    </div>
  );
}
