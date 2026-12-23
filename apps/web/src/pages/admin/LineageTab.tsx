import { Link } from "react-router-dom";
import { api, LineageRun } from "../../api";
import Icon from "../../components/Icon";
import { Badge, ErrorBox, Spinner, Time, useAsync } from "../../components/ui";
import { Engines, nice } from "../jobs/shared";

/** Admin: how each run went: which worker ran which notebook version, what it read and what it wrote. */
export default function LineageTab() {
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
