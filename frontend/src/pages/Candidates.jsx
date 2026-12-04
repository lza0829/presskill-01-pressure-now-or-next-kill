import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Candidates() {
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const load = () => api("/候选").then(setData).catch((e) => setErr(String(e.message || e)));
  useEffect(() => { load(); }, []);
  const listen = async (v) => {
    try {
      setErr("");
      await api("/压规", { method: "POST", body: JSON.stringify({ listen: v }) });
      setMsg(v === "过阈当下" ? "已切到听过阈当下：此后过阈立即重排" : "已切到听下次处决：过阈后待下次处决时重排");
      load();
    } catch (e) { setErr(String(e.message || e)); }
  };
  const c = data || {};
  const trig = c.过阈 || {};
  const pending = c.待重排;
  const crossed = trig.status === "待重排" || trig.status === "已重排" || trig.status === "作废" || trig.status === "回落";
  return (
    <div>
      <h1>候选</h1>
      <p className="lead">按压规排序键排出可杀队列。过阈后候选听哪种落点，由压规旁读的听法定，一次只听一种。</p>
      {err && <div className="err">{err}</div>}
      {msg && <div className="muted">{msg}</div>}
      <div className="row" style={{ marginBottom: 10 }}>
        <span className="muted">排序键 {(c.压规 || {}).sort_key || "-"} · 触发分 {(c.压规 || {}).trigger_score ?? "-"}</span>
        <button className={c.听法 === "过阈当下" ? "primary" : ""} onClick={() => listen("过阈当下")}>听过阈当下</button>
        <button className={c.听法 === "下次处决" ? "primary" : ""} onClick={() => listen("下次处决")}>听下次处决</button>
        <button onClick={load}>刷新</button>
      </div>
      <div className="grid">
        <div className="card">
          <h2>当前听法</h2>
          <div className="metric" style={{ fontSize: 22 }}>{c.听法 || "-"}</div>
          <div className="muted">{pending ? "过阈已发生，按所听待重排" : "无待重排"}</div>
        </div>
        <div className="card">
          <h2>过阈拓印</h2>
          {crossed ? (
            <div className="muted" style={{ lineHeight: 1.7 }}>
              触发 {trig.trigger_score} · 前 {trig.pre_score} → 后 {trig.post_score}<br />
              过阈前首位 {trig.pre_head_name || "-"}<br />
              过阈后首位 {trig.post_head_name || (pending ? "未定（待重排）" : "-")} · 加压计数 {trig.bump_before} → {trig.bump_after}<br />
              状态 {trig.status} · 听 {trig.listened || c.听法}<br />
              过阈时刻 {trig.at}
            </div>
          ) : <div className="muted">尚无过阈。压力分需越触发分。</div>}
        </div>
        <div className="card">
          <h2>首位</h2>
          <div className={`metric ${pending ? "kill" : ""}`}>{c.首位 || "-"}</div>
          <div className="muted">{pending ? `仍按旧序 ${c.旧序首位 || "-"}，下次处决按下才收口` : "已按当前压规收口"}</div>
        </div>
      </div>
      {pending && (
        <div className="card" style={{ marginTop: 12 }}>
          <h2>现算序（下次处决按下后以此收口）</h2>
          <table>
            <thead><tr><th>名次</th><th>ID</th><th>进程</th><th>可杀</th></tr></thead>
            <tbody>
              {(c.现算序 || []).map((r) => (
                <tr key={r.id}><td>{r.rank}</td><td>{r.id}</td><td>{r.name}</td><td className={r.可杀 === "是" ? "bad" : "ok"}>{r.可杀}</td></tr>
              ))}
            </tbody>
          </table>
          <div className="muted">现算首位 {c.现算首位}；旧序首位 {c.旧序首位}。改排序键或改护名只影响现算序，不冒充已重排。</div>
        </div>
      )}
      <div className="card" style={{ marginTop: 12 }}>
        <h2>生效序</h2>
        <table>
          <thead><tr><th>名次</th><th>ID</th><th>进程</th><th>可杀</th></tr></thead>
          <tbody>
            {(c.候选 || []).map((r) => (
              <tr key={r.id}><td>{r.rank}</td><td>{r.id}</td><td>{r.name}</td><td className={r.可杀 === "是" ? "bad" : "ok"}>{r.可杀}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
