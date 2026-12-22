import { useEffect } from "react";
import { Link } from "react-router-dom";
import { api, Run } from "../../api";
import { Badge, Empty, ErrorBox, fmtDuration, Spinner, Time, useAsync } from "../../components/ui";
import JobsHead from "./JobsHead";
import { ACTIVE, triggerLabel } from "./shared";

export default function RunsPage() {
  const runs = useAsync(() => api.get<{ runs: Run[] }>("/api/2.1/jobs/runs", { limit: 100 }), []);
  const active = (runs.data?.runs ?? []).some((r) => ACTIVE.includes(r.status));
  useEffect(() => {
    const t = setInterval(runs.reload, active ? 2000 : 8000);
    return () => clearInterval(t);
  }, [active, runs.reload]);
  return (
    <div className="page">
      <JobsHead active="Runs" />
      <ErrorBox error={runs.error} />
      {runs.loading && !runs.data && <Spinner />}
      {runs.data && (
        <table className="plain">
          <thead>
            <tr>
              <th>Run</th>
              <th>Job</th>
              <th>Status</th>
              <th>Trigger</th>
              <th>Run as</th>
              <th>Started</th>
              <th>Duration</th>
            </tr>
          </thead>
          <tbody>
            {runs.data.runs.map((r) => (
              <tr key={r.id}>
                <td>
                  <Link to={`/jobs/runs/${r.id}`}>{r.id.slice(0, 8)}</Link>
                </td>
                <td>
                  <Link to={`/jobs/${r.job_id}`}>{r.job_name}</Link>
                </td>
                <td>
                  <Badge status={r.status} />
                </td>
                <td>{triggerLabel(r.trigger)}</td>
                <td>{r.run_as}</td>
                <td>
                  <Time at={r.started_at ?? r.created_at} />
                </td>
                <td>{fmtDuration(r.started_at, r.ended_at)}</td>
              </tr>
            ))}
            {!runs.data.runs.length && (
              <tr>
                <td colSpan={7}>
                  <Empty>No runs yet. Run a job from the Jobs tab.</Empty>
                </td>
              </tr>
            )}
          </tbody>
        </table>
      )}
    </div>
  );
}
