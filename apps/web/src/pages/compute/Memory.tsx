import { Link } from "react-router-dom";
import { fmtBytes, fmtDuration, Time } from "../../components/ui";

export interface Machine {
  cpus: number;
  memory_total: number | null;
  memory_available: number | null;
}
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

/** Memory is what one VM runs out of first: how much is left, and which tasks need the most. */
export default function Memory({ machine: m, heaviest }: { machine: Machine; heaviest: HeavyTask[] }) {
  const used = m.memory_total && m.memory_available != null ? m.memory_total - m.memory_available : null;
  return (
    <>
      <h3>Memory</h3>
      {used != null && (
        <p className="load">
          {fmtBytes(used)} of {fmtBytes(m.memory_total!)} in use on this machine ({m.cpus} CPUs)
          <meter min={0} max={m.memory_total!} high={m.memory_total! * 0.85} value={used} aria-label="memory in use" />
        </p>
      )}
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
