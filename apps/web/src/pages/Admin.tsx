import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api } from "../api";
import { errMsg, ErrorBox, fmtTime, Tabs, Time, useAsync } from "../components/ui";
import AlertsTab from "./admin/AlertsTab";
import CleanUpTab from "./admin/CleanUpTab";
import LineageTab from "./admin/LineageTab";

const TABS = ["Users & audit", "Lineage", "Alerts", "Clean-up"];

interface Principal {
  name: string;
  kind: string;
  is_admin: number;
  created_at: string;
}
interface Audit {
  id: number;
  ts: string;
  principal: string;
  action: string;
  securable: string | null;
  status: string;
}

export default function AdminPage() {
  const [params, setParams] = useSearchParams(); // Home links to a tab
  const tab = TABS.find((t) => t === params.get("tab")) ?? TABS[0];
  const people = useAsync(() => api.get<{ principals: Principal[] }>("/api/2.0/principals"), []);
  const audit = useAsync(() => api.get<{ events: Audit[] }>("/api/2.0/audit", { limit: 100 }), []);
  const [name, setName] = useState("");
  const [admin, setAdmin] = useState(false);
  const [group, setGroup] = useState("");
  const [minted, setMinted] = useState<{ user: string; token: string } | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const act = async (fn: () => Promise<unknown>) => {
    setErr(null);
    try {
      await fn();
      people.reload();
      audit.reload();
    } catch (e) {
      setErr(errMsg(e));
    }
  };
  return (
    <div className="page">
      <header className="page-head">
        <h1>Admin</h1>
      </header>
      <Tabs tabs={TABS} active={tab} onChange={(t) => setParams({ tab: t }, { replace: true })} />
      {tab === "Lineage" && <LineageTab />}
      {tab === "Alerts" && <AlertsTab />}
      {tab === "Clean-up" && <CleanUpTab />}
      {tab === TABS[0] && (
        <>
          <ErrorBox error={err ?? people.error} />
          {minted && (
            <div className="notice">
              <strong>Token for {minted.user}</strong> — copy it now, it is shown only once:
              <pre className="code">{minted.token}</pre>
              <button onClick={() => navigator.clipboard?.writeText(minted.token)}>Copy</button>{" "}
              <button onClick={() => setMinted(null)}>Dismiss</button>
            </div>
          )}
          <h3>Users &amp; groups</h3>
          <div className="row wrap">
            <input
              placeholder="new user (e.g. alice or alice@corp.com)"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
            <label className="check">
              <input type="checkbox" checked={admin} onChange={(e) => setAdmin(e.target.checked)} /> admin
            </label>
            <button
              className="primary"
              disabled={!name}
              onClick={() =>
                act(async () => {
                  await api.post("/api/2.0/users", { name, is_admin: admin });
                  setName("");
                })
              }
            >
              Create user
            </button>
            <span className="sep" />
            <input placeholder="new group" value={group} onChange={(e) => setGroup(e.target.value)} />
            <button
              disabled={!group}
              onClick={() =>
                act(async () => {
                  await api.post("/api/2.0/groups", { name: group });
                  setGroup("");
                })
              }
            >
              Create group
            </button>
          </div>
          <table className="plain">
            <thead>
              <tr>
                <th>Name</th>
                <th>Kind</th>
                <th>Admin</th>
                <th>Created</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {(people.data?.principals ?? []).map((p) => (
                <tr key={p.name}>
                  <td>{p.name}</td>
                  <td>{p.kind.toLowerCase()}</td>
                  <td>{p.is_admin ? "yes" : ""}</td>
                  <td>
                    <Time at={p.created_at} />
                  </td>
                  <td className="actions">
                    {p.kind === "USER" && (
                      <button
                        className="link"
                        onClick={() =>
                          act(async () => {
                            const r = await api.post<{ token: string }>("/api/2.0/tokens", {
                              user: p.name,
                              comment: "created in UI",
                            });
                            setMinted({ user: p.name, token: r.token });
                          })
                        }
                      >
                        Create token
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <h3>Audit log</h3>
          <table className="plain">
            <thead>
              <tr>
                <th>Time</th>
                <th>User</th>
                <th>Action</th>
                <th>Object</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {(audit.data?.events ?? []).map((a) => (
                <tr key={a.id}>
                  <td className="nowrap">{fmtTime(a.ts)}</td>
                  <td>{a.principal}</td>
                  <td>{a.action}</td>
                  <td>{a.securable}</td>
                  <td>{a.status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </div>
  );
}
