import React, { useEffect, useState } from "react";

export const roleNames = {
  analyst: "授权分析者",
  owner_a: "机构 A",
  owner_b: "机构 B",
  admin: "管理员",
};
export type Role = keyof typeof roleNames;

export async function api(url: string, options: RequestInit = {}) {
  const response = await fetch(url, { credentials: "include", ...options });
  const data = await response.json();
  if (!response.ok) throw new Error(data.detail || "请求失败");
  return data;
}
export function post(url: string, data: unknown) {
  return api(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
}

export function AccessForm({ done }: { done: () => void }) {
  const [mode, setMode] = useState<"login" | "register" | "reset">("login");
  const [username, setUsername] = useState(""),
    [password, setPassword] = useState(""),
    [confirm, setConfirm] = useState("");
  const [code, setCode] = useState(""),
    [role, setRole] = useState<Role | null>(null);
  const [busy, setBusy] = useState(false),
    [message, setMessage] = useState("");
  function change(next: typeof mode) {
    setMode(next);
    setPassword("");
    setConfirm("");
    setCode("");
    setRole(null);
    setMessage("");
  }
  const preview = mode === "register" && !role;
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setMessage("");
    try {
      if (preview) {
        setRole(
          (await post("/api/invitations/preview", { code: code.trim() })).role,
        );
        return;
      }
      if (mode === "login") {
        await post("/api/login", { username, password });
        await done();
        return;
      }
      if (password !== confirm) throw Error("两次输入的密码不一致");
      await post(
        mode === "register" ? "/api/register" : "/api/reset-password",
        { username, password, confirm, code: code.trim() },
      );
      const notice =
        mode === "register"
          ? "注册成功，请登录。"
          : "密码已重设，请用新密码登录。";
      change("login");
      setMessage(notice);
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <form onSubmit={submit}>
      <div className="label">ACCESS CONTROL</div>
      <h2>
        {
          {
            login: "登录工作台",
            register: "使用邀请码注册",
            reset: "重设密码",
          }[mode]
        }
      </h2>
      {mode !== "login" && (
        <label>
          {mode === "register" ? "邀请码" : "管理员提供的重置码"}
          <input
            required
            value={code}
            readOnly={!!role}
            disabled={busy}
            autoComplete="one-time-code"
            onChange={(e) => setCode(e.target.value)}
          />
        </label>
      )}
      {role && (
        <p>
          邀请角色　<strong>{roleNames[role]}</strong>{" "}
          <button
            type="button"
            disabled={busy}
            onClick={() => change("register")}
          >
            更换邀请码
          </button>
        </p>
      )}
      {!preview && (
        <>
          <label>
            用户名
            <input
              name="username"
              autoComplete="username"
              required
              maxLength={40}
              value={username}
              onChange={(e) => setUsername(e.target.value)}
            />
          </label>
          <label>
            {mode === "reset" ? "新密码" : "密码"}
            <input
              name="password"
              type="password"
              autoComplete={
                mode === "login" ? "current-password" : "new-password"
              }
              required
              minLength={mode === "login" ? undefined : 10}
              maxLength={256}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </label>
          {mode !== "login" && (
            <label>
              确认密码
              <input
                type="password"
                autoComplete="new-password"
                required
                value={confirm}
                onChange={(e) => setConfirm(e.target.value)}
              />
              <small>密码至少 10 个字符，可保存到浏览器密码管理器。</small>
            </label>
          )}
        </>
      )}
      <button className="primary" disabled={busy}>
        {preview
          ? "验证邀请码"
          : mode === "login"
            ? "进入工作台 ↗"
            : mode === "register"
              ? "创建账号"
              : "保存新密码"}
      </button>
      <p role="status">{message}</p>
      <div className="actions">
        {mode === "login" ? (
          <>
            <button
              type="button"
              disabled={busy}
              onClick={() => change("register")}
            >
              使用邀请码注册
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => change("reset")}
            >
              忘记密码
            </button>
          </>
        ) : (
          <button type="button" disabled={busy} onClick={() => change("login")}>
            返回登录
          </button>
        )}
      </div>
    </form>
  );
}

type Entry = {
  id: string;
  role: Role;
  status: "active" | "used" | "revoked" | "expired";
  expires: number;
  used_by: string | null;
};
type Directory = { users: { name: string; role: Role }[]; invites: Entry[] };
export function Admin() {
  const [data, setData] = useState<Directory>({ users: [], invites: [] }),
    [role, setRole] = useState<Role>("analyst");
  const [target, setTarget] = useState(""),
    [secret, setSecret] = useState(""),
    [message, setMessage] = useState(""),
    [busy, setBusy] = useState(false);
  async function refresh() {
    setData(await api("/api/admin/accounts"));
  }
  useEffect(() => {
    refresh().catch((e) => setMessage(e.message));
  }, []);
  async function action(url: string, body: unknown, label: string) {
    setBusy(true);
    setSecret("");
    setMessage("");
    try {
      const r = await post(url, body);
      if (r.code) setSecret(r.code);
      setMessage(label);
      await refresh();
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const statuses = {
    active: "可使用",
    used: "已使用",
    revoked: "已撤销",
    expired: "已过期",
  };
  return (
    <main className="account-admin">
      <div className="top">
        <div>
          <div className="label">ACCESS CONTROL</div>
          <h1>账号管理</h1>
        </div>
      </div>
      <section className="panel">
        <h2>发放邀请码</h2>
        <label>
          邀请角色
          <select
            value={role}
            onChange={(e) => setRole(e.target.value as Role)}
          >
            {(["analyst", "owner_a", "owner_b"] as Role[]).map((r) => (
              <option key={r} value={r}>
                {roleNames[r]}
              </option>
            ))}
          </select>
        </label>
        <button
          disabled={busy}
          onClick={() =>
            action(
              "/api/admin/invitations",
              { role },
              "邀请码有效期 7 天。请复制并私下交给受邀人。",
            )
          }
        >
          生成邀请码
        </button>
      </section>
      <section className="panel">
        <h2>协助重设密码</h2>
        <label>
          用户账号
          <select value={target} onChange={(e) => setTarget(e.target.value)}>
            <option value="">请选择用户</option>
            {data.users
              .filter((u) => u.role !== "admin")
              .map((u) => (
                <option key={u.name} value={u.name}>
                  {u.name} · {roleNames[u.role]}
                </option>
              ))}
          </select>
        </label>
        <button
          disabled={busy || !target}
          onClick={() =>
            action(
              "/api/admin/reset-codes",
              { username: target },
              "已为 " +
                target +
                " 生成重置码，有效期 15 分钟。请核对身份后交给本人。",
            )
          }
        >
          生成重置码
        </button>
      </section>
      <div role="status">{message}</div>
      {secret && (
        <div className="panel">
          <label>
            仅此次显示的凭证
            <input readOnly value={secret} onFocus={(e) => e.target.select()} />
          </label>
          <button onClick={() => setSecret("")}>已保存，隐藏</button>
        </div>
      )}
      <section className="panel">
        <div className="paneltitle">
          <h2>邀请码记录</h2>
          <button onClick={() => refresh().catch((e) => setMessage(e.message))}>
            刷新记录
          </button>
        </div>
        {data.invites.length === 0 ? (
          <p>暂无邀请码</p>
        ) : (
          <div className="invite-table">
            <table>
              <thead>
                <tr>
                  <th>编号</th>
                  <th>角色</th>
                  <th>有效期至</th>
                  <th>状态</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {data.invites.map((i) => (
                  <tr key={i.id}>
                    <td>{i.id.slice(0, 8)}</td>
                    <td>{roleNames[i.role]}</td>
                    <td>{new Date(i.expires * 1000).toLocaleString()}</td>
                    <td>
                      {statuses[i.status]} {i.used_by}
                    </td>
                    <td>
                      {i.status === "active" && (
                        <button
                          disabled={busy}
                          onClick={() =>
                            action(
                              "/api/admin/invitations/" + i.id + "/revoke",
                              {},
                              "邀请码已撤销",
                            )
                          }
                        >
                          撤销
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </main>
  );
}
