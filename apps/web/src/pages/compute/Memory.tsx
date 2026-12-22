import { Link } from "react-router-dom";
import { fmtBytes, fmtDuration, Time } from "../../components/ui";

export interface HeavyTask {
  run_id: string;
  task_key: string;
  job_name: string;
  queue: string;
  sql_memory: number | null;
  python_memory: number | null;
  started_at: string;
  ended_at: string | null;
}

/** Which tasks need the most memory: it is what a machine runs out of first. */
export default function Memory({ heaviest }: { heaviest: HeavyTask[] }) {
  return (
    <>
      <h3>Memory</h3>
      <div className="scroll-x">
        <table className="plain">
          <thead>
            <tr>
              <th>Tasks that used the most, last 7 days</th>
              <th>Queue</th>
              <th>SQL (DuckDB)</th>
              <th>Python (Polars)</th>
              <th>Started</th>
              <th>Duration</th>
            </tr>
          </thead>
          <tbody>
            {heaviest.map((t) => (
              <tr key={t.run_id + t.task_key}>
                <td>
                  <Link to={`/jobs/runs/${t.run_id}`}>{t.job_name}</Link> <span className="muted">{t.task_key}</span>
                </td>
                <td>{t.queue}</td>
                <td>{t.sql_memory ? fmtBytes(t.sql_memory) : "—"}</td>
                <td>{t.python_memory ? fmtBytes(t.python_memory) : "—"}</td>
                <td>
                  <Time at={t.started_at} />
                </td>
                <td>{fmtDuration(t.started_at, t.ended_at)}</td>
              </tr>
            ))}
            {!heaviest.length && (
              <tr>
                <td colSpan={6} className="muted">
                  No job has run yet.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </>
  );
}
