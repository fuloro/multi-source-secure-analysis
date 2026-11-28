import React, { useState, useRef } from "react";
import Papa from "papaparse";
export type Metric = "count" | "sum" | "avg";
export type Definition = {
  name: string;
  object_label: string;
  group_label: string;
  groups: string[];
  value_label: string;
  unit: string;
  precision: number;
  maximum: string;
  capacity: number;
  metrics: Metric[];
};
export type Template = Definition & {
  key: string;
  version: number;
  digest: string;
  legacy?: Record<string, string>;
};
export const metricNames: Record<Metric, string> = {
  count: "记录数达标",
  sum: "总量超限",
  avg: "均值超限",
};
const empty: Definition = {
  name: "",
  object_label: "对象",
  group_label: "",
  groups: [],
  value_label: "",
  unit: "",
  precision: 2,
  maximum: "1000",
  capacity: 4,
  metrics: ["count", "sum", "avg"],
};
export function Editor({
  catalog,
  capacities,
  publish,
}: {
  catalog: Template[];
  capacities: number[];
  publish: (definition: Definition, base: string | null) => Promise<void>;
}) {
  const [source, S] = useState(""),
    [form, F] = useState<Definition>(empty),
    [labels, L] = useState(""),
    [err, E] = useState(""),
    [busy, B] = useState(false);
  const field = <K extends keyof Definition>(key: K, value: Definition[K]) =>
    F((prev) => ({ ...prev, [key]: value }));
  const latest = catalog.filter(
    (t) => !catalog.some((x) => x.key === t.key && x.version > t.version),
  );
  function choose(id: string) {
    S(id);
    E("");
    const t = catalog.find((x) => x.digest === id) ?? empty;
    const {
      name,
      object_label,
      group_label,
      groups,
      value_label,
      unit,
      precision,
      maximum,
      capacity,
      metrics,
    } = t;
    F({
      name,
      object_label,
      group_label,
      groups,
      value_label,
      unit,
      precision,
      maximum,
      capacity,
      metrics,
    });
    L(groups.join("\n"));
  }
  const sourceTemplate = catalog.find((t) => t.digest === source);
  return (
    <details className="template-panel">
      <summary>任务模板 · 创建与发布</summary>
      <form
        className="template-form"
        onSubmit={async (e) => {
          e.preventDefault();
          E("");
          B(true);
          try {
            await publish(
              {
                ...form,
                groups: labels
                  .split(/\r?\n/)
                  .map((v) => v.trim())
                  .filter(Boolean),
              },
              sourceTemplate && !sourceTemplate.legacy ? source : null,
            );
            choose("");
            E("已发布，可用此版本创建批次。");
          } catch (x) {
            E((x as Error).message);
          } finally {
            B(false);
          }
        }}
      >
        <label>
          编辑起点
          <select value={source} onChange={(e) => choose(e.target.value)}>
            <option value="">创建新模板</option>
            {latest.map((t) => (
              <option key={t.digest} value={t.digest}>
                {t.name} · v{t.version}
                {t.legacy ? "（复制）" : "（发布新版）"}
              </option>
            ))}
          </select>
        </label>
        <div className="template-grid">
          {(
            [
              ["name", "任务名称", "设备维修时长"],
              ["object_label", "分析对象", "设备"],
              ["group_label", "分组名称", "设备型号"],
              ["value_label", "指标名称", "维修时长"],
              ["unit", "指标单位", "小时"],
              ["maximum", "单笔上限", "1000"],
            ] as const
          ).map(([k, title, example]) => (
            <label key={k}>
              {title}
              <input
                required
                maxLength={64}
                value={form[k]}
                placeholder={example}
                onChange={(e) => field(k, e.target.value)}
              />
            </label>
          ))}
          <label>
            小数位数
            <select
              value={form.precision}
              onChange={(e) => field("precision", Number(e.target.value))}
            >
              {[0, 1, 2].map((n) => (
                <option key={n}>{n}</option>
              ))}
            </select>
          </label>
          <label>
            每方公开容量
            <select
              value={form.capacity}
              onChange={(e) => field("capacity", Number(e.target.value))}
            >
              {capacities.map((n) => (
                <option key={n} value={n}>
                  {n} 行
                </option>
              ))}
            </select>
          </label>
        </div>
        <label>
          公开分组（每行一个）
          <textarea
            required
            rows={3}
            value={labels}
            onChange={(e) => L(e.target.value)}
            placeholder={"泵型 A\n泵型 B"}
          />
        </label>
        <fieldset>
          <legend>允许的检验</legend>
          {(Object.keys(metricNames) as Metric[]).map((k) => (
            <label key={k}>
              <input
                type="checkbox"
                checked={form.metrics.includes(k)}
                onChange={(e) =>
                  field(
                    "metrics",
                    e.target.checked
                      ? [...form.metrics, k]
                      : form.metrics.filter((m) => m !== k),
                  )
                }
              />
              {metricNames[k]}
            </label>
          ))}
        </fieldset>
        <button disabled={busy} className="primary">
          发布模板版本
        </button>
        <span role="status">{err}</span>
      </form>
    </details>
  );
}
export function Mapping({
  template: t,
  left,
  send,
}: {
  template: Template;
  left: boolean;
  send: (csv: string, mapping: Record<string, string>) => Promise<void>;
}) {
  const fields = left ? ["subject", "group"] : ["record", "subject", "value"];
  const names: Record<string, string> = {
    subject: t.object_label + " ID",
    record: "记录 ID",
    group: t.group_label,
    value: t.value_label,
  };
  const [rows, R] = useState<string[][]>([]),
    [mapping, M] = useState<Record<string, string>>({}),
    [msg, S] = useState(""),
    [busy, B] = useState(false);
  const sequence = useRef(0);
  async function select(file?: File) {
    const seq = ++sequence.current;
    R([]);
    M({});
    S("");
    if (!file) return;
    try {
      if (file.size > 65536) throw Error("文件上限 64 KiB");
      const text = new TextDecoder("utf-8", { fatal: true }).decode(
        await file.arrayBuffer(),
      );
      if (seq !== sequence.current) return;
      const parsed = Papa.parse<string[]>(text, {
        delimiter: ",",
        skipEmptyLines: false,
      });
      if (parsed.errors.length) throw Error("CSV 引号或分隔格式无效");
      const data = parsed.data,
        header = data[0] ?? [];
      if (
        !header.length ||
        header.some((h) => !h.trim()) ||
        new Set(header).size !== header.length
      )
        throw Error("表头为空或列名重复");
      if (
        data.length > 1 &&
        data[data.length - 1]?.length === 1 &&
        data[data.length - 1]?.[0] === ""
      )
        data.pop();
      data.slice(1).forEach((r, i) => {
        if (r.length !== header.length)
          throw Error("第 " + (i + 2) + " 行列数错误");
      });
      const defaults: Record<string, string> = {};
      fields.forEach((k) => {
        const guess = t.legacy?.[k] ?? names[k];
        if (header.includes(guess)) defaults[k] = guess;
      });
      R(data);
      M(defaults);
    } catch (e) {
      if (seq === sequence.current) S((e as Error).message);
    }
  }
  return (
    <div>
      <label>
        选择本机构的合成 CSV（UTF-8，最多 {t.capacity} 行）
        <input
          disabled={busy}
          type="file"
          accept=".csv,text/csv"
          onChange={(e) => select(e.target.files?.[0])}
        />
      </label>
      <small>
        {left
          ? "对象 ID 唯一；双方使用同一对象编号。公开分组：" +
            t.groups.join("、")
          : "记录 ID 唯一；指标输入单位：" +
            (t.legacy
              ? "分（整数）"
              : t.unit + "，最多 " + t.precision + " 位小数")}
      </small>
      {rows.length > 0 && (
        <div className="template-grid">
          {fields.map((k) => (
            <label key={k}>
              {names[k]} 对应列
              <select
                disabled={busy}
                value={mapping[k] ?? ""}
                onChange={(e) => {
                  M({ ...mapping, [k]: e.target.value });
                  S("");
                }}
              >
                <option value="">请选择 CSV 列</option>
                {rows[0].map((h) => (
                  <option key={h}>{h}</option>
                ))}
              </select>
            </label>
          ))}
        </div>
      )}
      <button
        className="primary"
        disabled={
          busy ||
          !fields.every((k) => mapping[k]) ||
          new Set(Object.values(mapping)).size !== fields.length
        }
        onClick={async () => {
          B(true);
          S("");
          try {
            const indexes = fields.map((k) => rows[0].indexOf(mapping[k]));
            const csv = Papa.unparse(
              rows.map((row) => indexes.map((i) => row[i])),
            );
            await send(csv, mapping);
            S("三个节点已收到本方份额");
          } catch (e) {
            S((e as Error).message);
          } finally {
            B(false);
          }
        }}
      >
        校验并分发 ↗
      </button>
      <p role="status">{msg}</p>
    </div>
  );
}
