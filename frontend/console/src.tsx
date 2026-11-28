import {
  AccessForm,
  Admin,
  api,
  post,
  roleNames as roles,
  type Role,
} from "./Accounts";
import { Editor, Mapping, metricNames, type Template } from "./Templates";
import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";

type Batch = {
  id: string;
  scenario: string;
  members: Record<string, string>;
  inputs: Partial<Record<Role, { state: string; receipts: number }>>;
  job: {
    id: string;
    status: string;
    error: string;
    rule: Rule;
    verdict: boolean | null;
  } | null;
};
type Data = {
  user: string;
  role: Role;
  batches: Batch[];
  nodes: boolean[];
  templates: Template[];
  capacities: number[];
};
type Rule = {
  metric: "count" | "sum" | "avg";
  group: number;
  threshold: string;
};
const states: Record<string, string> = {
  READY: "已就绪",
  SENDING: "分发中",
  FAILED: "失败",
  QUEUED: "排队中",
  RUNNING: "计算中",
  SUCCEEDED: "已完成",
};
function Mark() {
  return (
    <span className="mark" aria-hidden="true">
      ≋
    </span>
  );
}
function Header({
  user,
  role,
  exit,
}: {
  user?: string;
  role?: Role;
  exit?: () => void;
}) {
  return (
    <header>
      <div className="brand">
        <Mark />
        SECRECY<span> / </span>
        <small>联合分析控制台</small>
      </div>
      <div className="session">
        <i /> MPC · ABY3{" "}
        {user && (
          <>
            <b>
              {user} · {role && roles[role]}
            </b>
            <button onClick={exit}>退出</button>
          </>
        )}
      </div>
    </header>
  );
}
function Network({ batch, nodes }: { batch?: Batch; nodes?: boolean[] }) {
  const ack = (r: Role, i: number) => (batch?.inputs[r]?.receipts || 0) > i;
  return (
    <div className="network">
      <div className="netstrip">
        <span>输入机构</span>
        <span>ABY3 计算节点</span>
        <span>结果接收方</span>
      </div>
      <div className="diagram">
        <svg
          viewBox="0 0 1000 180"
          preserveAspectRatio="none"
          aria-hidden="true"
        >
          {[49, 131].map((y, j) =>
            [32, 90, 148].map((z, i) => (
              <path
                key={j + "-" + i}
                className={ack(j ? "owner_b" : "owner_a", i) ? "lit" : ""}
                d={
                  "M 170 " +
                  y +
                  " H " +
                  (245 + j * 38) +
                  " L " +
                  (315 + j * 38) +
                  " " +
                  z +
                  " H 455"
                }
              />
            )),
          )}
          {[32, 90, 148].map((z) => (
            <path
              key={z}
              className={batch?.job?.status === "SUCCEEDED" ? "lit" : ""}
              d={"M 565 " + z + " H 650 L 730 90 H 820"}
            />
          ))}
        </svg>
        <div className="owners">
          {(["owner_a", "owner_b"] as Role[]).map((r) => (
            <div className="terminal" key={r}>
              <i className={batch?.inputs[r]?.state === "READY" ? "on" : ""} />
              {roles[r]}
            </div>
          ))}
        </div>
        <div className="nodes">
          {[0, 1, 2].map((i) => (
            <div className="terminal node" key={i}>
              <i className={nodes?.[i] ? "on" : ""} />
              <strong>P{i}</strong>
              <small>
                {nodes
                  ? nodes[i]
                    ? Number(ack("owner_a", i)) +
                      Number(ack("owner_b", i)) +
                      "/2"
                    : "离线"
                  : "节点"}
              </small>
            </div>
          ))}
        </div>
        <div className="terminal receiver">分析者</div>
      </div>
    </div>
  );
}
function Login({ done }: { done: () => void }) {
  return (
    <>
      <Header />
      <main className="login">
        <section className="logininfo">
          <div className="label">SECRECY / SECURE ANALYTICS</div>
          <h1>
            多方安全
            <br />
            联合分析<span>.</span>
          </h1>
          <p>机构分别提交数据，三方协作计算，分析者接收条件判断。</p>
          <Network />
        </section>
        <AccessForm done={done} />
      </main>
    </>
  );
}
function CheckPanel({
  batch,
  template,
  ready,
  online,
  reload,
}: {
  batch: Batch;
  template: Template;
  ready: boolean;
  online: boolean;
  reload: () => Promise<void>;
}) {
  const [metric, setMetric] = useState<Rule["metric"]>(
    batch.job?.rule.metric ?? template.metrics[0],
  );
  const [group, setGroup] = useState(batch.job?.rule.group ?? 1);
  function defaultThreshold(k: Rule["metric"]) {
    return k === "count"
      ? "2"
      : String(Math.min(k === "sum" ? 25 : 15, Number(template.maximum)));
  }
  const [threshold, setThreshold] = useState(
    batch.job?.rule.threshold ?? defaultThreshold(metric),
  );
  const [jobId, setJobId] = useState<string | null>(batch.job?.id ?? null);
  const [sending, setSending] = useState(false),
    [error, setError] = useState("");
  const groups = template.groups;
  const job = batch.job?.id === jobId ? batch.job : null;
  const running = ["RUNNING", "QUEUED"].includes(batch.job?.status ?? "");
  const unit = metric === "count" ? "笔" : template.unit;
  const phrase = {
    count: "匹配记录数是否至少为",
    sum: "的" + template.value_label + "总量是否超过",
    avg: "的平均" + template.value_label + "是否超过",
  }[metric];
  function clear() {
    setJobId(null);
    setError("");
  }
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    clear();
    setSending(true);
    try {
      const r = await post("/api/batches/" + batch.id + "/checks", {
        metric,
        group,
        threshold,
      });
      setJobId(r.id);
      await reload();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSending(false);
    }
  }
  return (
    <form className="checkform" onSubmit={submit}>
      <label>
        {template.group_label}
        <select
          disabled={sending || running}
          aria-label={template.group_label}
          value={group}
          onChange={(e) => {
            clear();
            setGroup(Number(e.target.value));
          }}
        >
          {groups.map((g, i) => (
            <option key={g} value={i + 1}>
              {g}
            </option>
          ))}
        </select>
      </label>
      <div className="metrics" aria-label="检验指标">
        {template.metrics.map((k) => (
          <button
            type="button"
            disabled={sending || running}
            aria-pressed={metric === k}
            key={k}
            onClick={() => {
              clear();
              setMetric(k);
              setThreshold(defaultThreshold(k));
            }}
          >
            {metricNames[k]}
          </button>
        ))}
      </div>
      <label>
        阈值（{unit}）
        <input
          required
          type="number"
          value={threshold}
          disabled={sending || running}
          min={metric === "count" ? 1 : 0}
          max={
            metric === "count"
              ? template.capacity
              : Number(template.maximum) *
                (metric === "sum" ? template.capacity : 1)
          }
          step={metric === "count" ? 1 : 10 ** -template.precision}
          onChange={(e) => {
            clear();
            setThreshold(e.target.value);
          }}
        />
      </label>
      <p className="question">
        {groups[group - 1]}
        {phrase} {threshold || "…"} {unit}？
      </p>
      <div className="actions">
        <button className="primary" disabled={!ready || sending || running}>
          开始检验 ▸
        </button>
        <small>
          {!online
            ? "检验未完成 · 节点离线"
            : !ready
              ? "等待双方输入就绪"
              : running
                ? "三方计算中"
                : "双方输入已就绪"}
        </small>
      </div>
      <div role="status" className="verdict">
        {error
          ? "检验未完成 · " + error
          : job?.status === "SUCCEEDED"
            ? job.verdict
              ? "条件成立"
              : "条件不成立"
            : job?.status === "FAILED"
              ? job.error
              : ""}
      </div>
      <small>多次调整阈值可推断统计范围。空组的条件判断为不成立。</small>
    </form>
  );
}
function Workspace({
  data,
  reload,
  exit,
}: {
  data: Data;
  reload: () => Promise<void>;
  exit: () => void;
}) {
  const [id, setBatchId] = useState(""),
    [ownerA, setOwnerA] = useState(""),
    [ownerB, setOwnerB] = useState(""),
    [scenario, setScenario] = useState(data.templates[0].digest),
    [msg, setFeedback] = useState(""),
    [busy, setBusy] = useState(false);
  const b = data.batches.find((x) => x.id === id) || data.batches[0],
    analyst = data.role === "analyst";
  useEffect(() => {
    setFeedback("");
  }, [b?.id]);
  const byDigest = Object.fromEntries(data.templates.map((t) => [t.digest, t]));
  const template = b ? byDigest[b.scenario] : null;
  async function action(f: () => Promise<string>) {
    setBusy(true);
    setFeedback("");
    try {
      const m = await f();
      await reload();
      setFeedback(m);
    } catch (e) {
      setFeedback((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const ready =
      data.nodes.every(Boolean) &&
      b &&
      b.inputs.owner_a?.state === "READY" &&
      b.inputs.owner_b?.state === "READY",
    reachable = data.nodes.every(Boolean);
  return (
    <>
      <Header user={data.user} role={data.role} exit={exit} />
      <main>
        <div className="top">
          <div>
            <div className="label">WORKSPACE / 联合分析</div>
            <h1>
              数据流指挥台<span>.</span>
            </h1>
          </div>
          <div className="tag">
            三方计算 <i /> FM64
          </div>
        </div>
        {analyst && (
          <Editor
            catalog={data.templates}
            capacities={data.capacities}
            publish={async (definition, base) => {
              const t = await post("/api/templates", { definition, base });
              await reload();
              setScenario(t.digest);
            }}
          />
        )}
        <div className="layout">
          <aside>
            <div className="label">BATCHES</div>
            <h2>
              分析批次{" "}
              <em>{data.batches.length.toString().padStart(2, "0")}</em>
            </h2>
            {analyst && (
              <div className="create">
                <label>
                  新批次模板
                  <select
                    value={scenario}
                    onChange={(e) => setScenario(e.target.value)}
                  >
                    {data.templates.map(({ digest: k, name: v, version }) => (
                      <option key={k} value={k}>
                        {v} · v{version}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  机构 A 用户名
                  <input
                    value={ownerA}
                    onChange={(e) => setOwnerA(e.target.value)}
                    required
                  />
                </label>
                <label>
                  机构 B 用户名
                  <input
                    value={ownerB}
                    onChange={(e) => setOwnerB(e.target.value)}
                    required
                  />
                </label>
                <button
                  disabled={busy || !ownerA.trim() || !ownerB.trim()}
                  onClick={() =>
                    action(async () => {
                      const r = await post("/api/batches", {
                        scenario,
                        owner_a: ownerA.trim(),
                        owner_b: ownerB.trim(),
                      });
                      setBatchId(r.id);
                      return "已分配给 " + ownerA + " 和 " + ownerB;
                    })
                  }
                >
                  ＋ 创建批次
                </button>
              </div>
            )}
            <nav>
              {data.batches.map((x) => (
                <button
                  key={x.id}
                  className={b?.id === x.id ? "selected" : ""}
                  onClick={() => setBatchId(x.id)}
                >
                  <small>{x.id.slice(0, 8).toUpperCase()}</small>
                  {byDigest[x.scenario].name} · v{byDigest[x.scenario].version}
                </button>
              ))}
            </nav>
          </aside>
          <div className="work">
            <section className="panel">
              <div className="paneltitle">
                <div>
                  <div className="label">01 / DATA FLOW</div>
                  <h2>
                    {template
                      ? template.name + " · v" + template.version
                      : "等待创建批次"}
                  </h2>
                </div>
                <small>{b ? "#" + b.id.slice(0, 8) : "—"}</small>
              </div>
              {b && (
                <small>
                  分析者 {b.members.analyst}　·　机构 A {b.members.owner_a}
                  　·　机构 B {b.members.owner_b}
                </small>
              )}
              <Network batch={b} nodes={data.nodes} />
              <div className="strip">
                <span>
                  公开输入容量{" "}
                  <b>
                    {template
                      ? template.capacity + " × " + template.capacity
                      : "—"}
                  </b>
                </span>
                <span>
                  连接槽位 <b>{template ? template.capacity ** 2 : "—"}</b>
                </span>
                <span>
                  计算节点 <b>03</b>
                </span>
              </div>
            </section>
            {b && template && (
              <section className="panel">
                <div className="label">
                  {analyst ? "02 / CHECK" : "02 / INPUT"}
                </div>
                <h2>{analyst ? "业务检验" : "提交本方数据"}</h2>
                {analyst ? (
                  <CheckPanel
                    key={b.id}
                    batch={b}
                    template={template}
                    ready={Boolean(ready)}
                    online={reachable}
                    reload={reload}
                  />
                ) : (
                  <Mapping
                    key={b.id}
                    template={template}
                    left={data.role === "owner_a"}
                    send={async (csv, mapping) => {
                      const ticket = await post(
                        "/api/batches/" + b.id + "/upload-ticket",
                        {},
                      );
                      await api(ticket.url, {
                        method: "POST",
                        credentials: "omit",
                        headers: {
                          Authorization: "Bearer " + ticket.token,
                          "Content-Type": "application/json",
                        },
                        body: JSON.stringify({
                          csv,
                          mapping,
                          digest: template.digest,
                        }),
                      });
                      await reload();
                    }}
                  />
                )}
              </section>
            )}
            <div className="feedback" role="status">
              {msg || (!b ? "请由分析者创建批次。" : "")}
            </div>
          </div>
        </div>
      </main>
    </>
  );
}
function App() {
  const [data, setData] = useState<Data | null>(null);
  const [unreachable, setUnreachable] = useState(false);
  async function refresh() {
    try {
      setData(await api("/api/state"));
      setUnreachable(false);
    } catch (e) {
      if ((e as Error).message === "请先登录") {
        setData(null);
        setUnreachable(false);
      } else {
        setUnreachable(true);
        throw e;
      }
    }
  }
  useEffect(() => {
    refresh().catch(() => {});
    const i = setInterval(() => refresh().catch(() => {}), 1800);
    return () => clearInterval(i);
  }, []);
  if (unreachable)
    return (
      <>
        <Header />
        <main>
          <section className="panel" role="alert">
            <h2>检验未完成</h2>
            <p>协调服务连接中断，正在重新连接。</p>
            <button onClick={() => refresh().catch(() => {})}>重新连接</button>
          </section>
        </main>
      </>
    );
  if (data?.role === "admin")
    return (
      <>
        <Header
          user={data.user}
          role="admin"
          exit={() => post("/api/logout", {}).then(() => setData(null))}
        />
        <Admin />
      </>
    );
  return data ? (
    <Workspace
      data={data}
      reload={refresh}
      exit={() => {
        post("/api/logout", {}).then(() => setData(null));
      }}
    />
  ) : (
    <Login done={() => refresh()} />
  );
}
createRoot(document.getElementById("root")!).render(<App />);
