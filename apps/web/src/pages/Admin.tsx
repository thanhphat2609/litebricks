import { useState } from "react";
import { Link } from "react-router-dom";
import { api, LineageRun } from "../api";
import Icon from "../components/Icon";
import { Badge, errMsg, ErrorBox, fmtTime, Spinner, Tabs, Time, useAsync } from "../components/ui";
import { Engines, nice } from "./jobs/shared";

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

/** Admin: how each run went: which worker ran which notebook version, what it read and what it wrote. */
function LineageTab() {
  const runs = useAsync(() => api.get<{ runs: LineageRun[] }>("/api/2.0/lineage/runs", { limit: 50 }), []);
  return (
    <>
      <p className="hint">
        For every run: the notebook versions it used, the worker that ran each task, and the tables or external
        databases it read and wrote. Source databases appear as <em>(external database)</em>. Each task links to its
        log.
      </p>
      <div className="row">
        <button onClick={runs.reload}>
          <Icon name="refresh" size={15} /> Refresh
        </button>
      </div>
      <ErrorBox error={runs.error} />
      {runs.loading && !runs.data && <Spinner />}
      {(runs.data?.runs ?? []).map((r) => (
        <div className="card lineage-run" key={r.id}>
          <div className="row wrap">
            <strong>
              <Link to={`/jobs/${r.job_id}`}>{r.job_name}</Link>
            </strong>
            <Badge status={r.status} />
            <Link to={`/jobs/runs/${r.id}`}>run {r.id.slice(0, 8)}</Link>
            <span className="muted">
              {r.trigger.toLowerCase()} · as {r.run_as} · <Time at={r.started_at ?? r.created_at} />
            </span>
            {r.yaml_path && (
              <span className="muted">
                YAML <code>{r.yaml_path}</code> v{r.yaml_sha}
              </span>
            )}
          </div>
          <table className="plain">
            <thead>
              <tr>
                <th>Task</th>
                <th>Status</th>
                <th>Ran on</th>
                <th>Notebook</th>
                <th>Read</th>
                <th>Wrote</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {r.tasks.map((t) => (
                <tr key={t.task_key}>
                  <td>{t.task_key}</td>
                  <td>
                    <Badge status={t.status} />
                  </td>
                  <td>
                    {t.worker ?? "—"}
                    {t.queue && <small> · queue {t.queue}</small>}
                  </td>
                  <td>
                    {t.script_path ? (
                      <>
                        <code>{t.script_path}</code> <small>v{t.script_sha}</small> <Engines names={t.engines} />
                      </>
                    ) : (
                      "—"
                    )}
                  </td>
                  {t.cells.length ? (
                    <>
                      <td>
                        {t.cells.map((c) => (
                          <div key={c.cell}>
                            <small>cell {c.cell}:</small> {c.reads.map(nice).join(", ") || "—"}
                          </div>
                        ))}
                      </td>
                      <td>
                        {t.cells.map((c) => (
                          <div key={c.cell}>
                            <small>cell {c.cell}:</small> {c.writes.map(nice).join(", ") || "—"}
                          </div>
                        ))}
                      </td>
                    </>
                  ) : (
                    <>
                      <td>
                        {t.reads.length ? (
                          t.reads.map((n) => <div key={n}>{nice(n)}</div>)
                        ) : (
                          <span className="muted">—</span>
                        )}
                      </td>
                      <td>
                        {t.writes.length ? (
                          t.writes.map((n) => <div key={n}>{nice(n)}</div>)
                        ) : (
                          <span className="muted">—</span>
                        )}
                      </td>
                    </>
                  )}
                  <td>
                    <Link to={`/jobs/runs/${r.id}`}>log</Link>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
      {runs.data && !runs.data.runs.length && (
        <p className="muted">No runs yet. Run a job and its lineage appears here.</p>
      )}
    </>
  );
}

export default function AdminPage() {
  const [tab, setTab] = useState("Users & audit");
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
      <Tabs tabs={["Users & audit", "Lineage"]} active={tab} onChange={setTab} />
      {tab === "Lineage" ? (
        <LineageTab />
      ) : (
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
