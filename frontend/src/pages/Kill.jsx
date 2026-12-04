import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Kill() {
  const [data, setData] = useState(null);
  const [cands, setCands] = useState([]);
  const [procId, setProcId] = useState("");
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const load = async () => {
    try {
      setErr("");
      const [k, c] = await Promise.all([api("/处决"), api("/候选")]);
      setData(k);
      setCands(c.候选 || []);
      const preferred = (c.待重排 && c.现算序?.length)
        ? String(c.现算序[0].id)
        : (c.候选?.length ? String(c.候选[0].id) : "");
      if (preferred) setProcId(preferred);
    } catch (e) { setErr(String(e.message || e)); }
  };
  useEffect(() => { load(); }, []);
  const submit = async () => {
    try {
      setErr("");
      const r = await api("/处决", { method: "POST", body: JSON.stringify({ proc_id: Number(procId) }) });
      setMsg(`${r.结果} · ${r.进程} · 压感分 ${r.压感分} · 重排后首位 ${r.首位 || "-"} · 一致 ${r.首位一致 || "-"}${r.结果?.startsWith("成功") && r.首位一致 !== "是" ? "（旧序点名，账不平）" : ""}`);
      load();
    } catch (e) { setErr(String(e.message || e)); }
  };
  const pending = data?.待重排;
  const trig = data?.过阈 || {};
  return (
    <div>
      <h1>处决</h1>
      <p className="lead">对候选下达处决。受护、冻结、仅限流都会挡回执。过阈后听下次处决时，按下这一次先重排再收口。</p>
      {err && <div className="err">{err}</div>}
      {msg && <div className="muted">{msg}</div>}
      {pending && (
        <div className="err">
          过阈已发生（听 {data?.听法}），候选仍按旧序待重排；本次按下会先按当前压规重排，成功回执只认重排后首位，点旧首位会被挡下。
        </div>
      )}
      <div className="grid">
        <div className="card">
          <h2>听法</h2>
          <div className="metric" style={{ fontSize: 20 }}>{data?.听法 || "-"}</div>
          <div className="muted">{pending ? "待重排" : "已收口"}</div>
        </div>
        <div className="card">
          <h2>过阈回执对照</h2>
          {trig.status ? (
            <div className="muted" style={{ lineHeight: 1.7 }}>
              状态 {trig.status}<br />
              过阈前首位 {trig.pre_head_name || "-"}<br />
              过阈后首位 {trig.post_head_name || "未定（待重排）"}<br />
              重排时刻 {trig.reorder_at || "-"}
            </div>
          ) : <div className="muted">无过阈</div>}
        </div>
      </div>
      <div className="row">
        <select value={procId} onChange={(e) => setProcId(e.target.value)}>
          {cands.map((c) => <option key={c.id} value={c.id}>{c.rank}. {c.id} {c.name} RSS{c.rss_mb}</option>)}
        </select>
        <button className="primary" onClick={submit}>下达处决</button>
        <button onClick={load}>刷新</button>
      </div>
      <div className="card">
        <table>
          <thead><tr><th>ID</th><th>进程</th><th>结果</th><th>压感分</th><th>重排后首位</th><th>一致</th><th>时刻</th></tr></thead>
          <tbody>
            {(data?.回执 || []).map((r) => (
              <tr key={r.id}>
                <td>{r.id}</td><td>{r.proc_name}</td>
                <td className={String(r.result).startsWith("成功") ? "ok" : "bad"}>{r.result}</td>
                <td>{r.score_seen}</td><td>{r.order_head || "-"}</td>
                <td className={r.order_head === r.proc_name ? "ok" : "bad"}>{r.order_head === r.proc_name ? "是" : "否"}</td>
                <td>{r.at}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
