import { useEffect } from "react";
import { api, QueueInfo, WorkerInfo } from "../api";
import { Badge, ErrorBox, KeyValues, Spinner, Time, useAsync } from "../components/ui";

interface Engine {
  name: string;
  role: string;
  version: string;
  threads?: number;
  memory_limit?: string;
  query_timeout_seconds?: number;
  isolated?: boolean;
}
interface ComputeInfo {
  engines: Engine[];
  python: string;
  platform: string;
  execution: "local" | "queue";
  queues: QueueInfo[];
  workers: WorkerInfo[];
  active_runs: number;
  data_home: string | null;
}

export default function ComputePage() {
  const c = useAsync(() => api.get<ComputeInfo>("/api/2.0/compute"), []);
  useEffect(() => {
    const t = setInterval(c.reload, 5000);
    return () => clearInterval(t);
  }, [c.reload]);
  return (
    <div className="page">
      <header className="page-head">
        <h1>Compute</h1>
      </header>
      <p className="hint">
        SQL runs on <strong>DuckDB</strong> and Python data work on <strong>Polars</strong>. Job tasks wait in a{" "}
        <strong>queue</strong> until a worker that serves it has a free slot.
      </p>
      <ErrorBox error={c.error} />
      {c.loading && !c.data && <Spinner />}
      {c.data && (
        <>
          <div className="cards">
            {c.data.engines.map((e) => (
              <div className="card" key={e.name}>
                <h3>
                  {e.name} <small>{e.version}</small>
                </h3>
                <p className="muted">{e.role}</p>
                <KeyValues
                  items={[
                    ...(e.threads ? [["Threads", e.threads] as [string, React.ReactNode]] : []),
                    ...(e.memory_limit
                      ? [
                          [`Memory limit / ${e.isolated ? "notebook" : "query"}`, e.memory_limit] as [
                            string,
                            React.ReactNode,
                          ],
                        ]
                      : []),
                    ...(e.isolated !== undefined
                      ? [
                          ["Runs in", e.isolated ? "a container of its own" : "a process of the server"] as [
                            string,
                            React.ReactNode,
                          ],
                        ]
                      : []),
                    ...(e.query_timeout_seconds
                      ? [["Query timeout", `${e.query_timeout_seconds}s`] as [string, React.ReactNode]]
                      : []),
                    ["Status", <Badge status="SUCCESS" label="Ready" />],
                  ]}
                />
              </div>
            ))}
          </div>
          <h3>Queues</h3>
          <table className="plain">
            <thead>
              <tr>
                <th>Queue</th>
                <th>Waiting tasks</th>
                <th>Running tasks</th>
                <th>Slots</th>
              </tr>
            </thead>
            <tbody>
              {c.data.queues.map((q) => (
                <tr key={q.name}>
                  <td>{q.name}</td>
                  <td>{q.waiting}</td>
                  <td>{q.running}</td>
                  <td>
                    {q.slots || (
                      <span className="muted">
                        {c.data?.execution === "local"
                          ? "starts with the first job"
                          : "no worker is serving this queue"}
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <h3>Workers</h3>
          <table className="plain">
            <thead>
              <tr>
                <th>Worker</th>
                <th>Queues</th>
                <th>Busy</th>
                <th>Started</th>
              </tr>
            </thead>
            <tbody>
              {c.data.workers.map((w) => (
                <tr key={w.id}>
                  <td>
                    <code>{w.id}</code>
                  </td>
                  <td>{w.queues.join(", ")}</td>
                  <td>
                    {w.running} of {w.concurrency}
                  </td>
                  <td>{<Time at={w.started_at} />}</td>
                </tr>
              ))}
              {!c.data.workers.length && (
                <tr>
                  <td colSpan={4} className="muted">
                    No worker is running.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
          <KeyValues
            items={[
              ["Python", c.data.python],
              ["Platform", c.data.platform],
              ["Active runs now", c.data.active_runs],
              ["Data directory", c.data.data_home && <code>{c.data.data_home}</code>],
            ]}
          />
        </>
      )}
    </div>
  );
}
