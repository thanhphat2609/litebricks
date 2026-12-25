import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api } from "../../api";
import { Badge, ErrorBox, Spinner, Time, useAsync, usePoll } from "../../components/ui";
import Now from "./routing/Now";
import RunRoute from "./routing/RunRoute";
import Shares from "./routing/Shares";
import { RoutedRun, Routing } from "./routing/types";

const shares = (r: RoutedRun) =>
  Object.entries(r.machines)
    .map(([name, n]) => `${name}: ${n}`)
    .join(", ") + (r.moved ? ` (${r.moved} moved)` : "");

/** Admin: how tasks find a worker: now, over the last days, and in one run. */
export default function RoutingTab() {
  const [days, setDays] = useState(1);
  const [params, setParams] = useSearchParams();
  const data = useAsync(() => api.get<Routing>("/api/2.0/routing", { days }), [days]);
  usePoll(data.reload, 3000);
  if (!data.data) return data.error ? <ErrorBox error={data.error} /> : <Spinner />;
  const runs = data.data.runs;
  const chosen = params.get("run") ?? runs[0]?.id;
  return (
    <>
      <p className="hint">
        The master puts tasks in a queue. A worker with a free place takes the task that has waited longest, so a busy
        worker gets less, and the shares need not be equal.
      </p>
      <ErrorBox error={data.error} />
      <Now data={data.data} />
      <Shares machines={data.data.machines} days={days} onDays={setDays} />
      <h3>One run</h3>
      {!runs.length && <p className="muted">No run yet. Runs from before this page existed are not shown.</p>}
      {runs.length > 0 && (
        <div className="routed">
          <ul className="routed-runs" aria-label="Runs">
            {runs.map((r) => (
              <li key={r.id}>
                <button
                  type="button"
                  aria-pressed={r.id === chosen}
                  onClick={() => setParams({ tab: "Routing", run: r.id }, { replace: true })}
                >
                  <span className="row">
                    <strong>{r.job_name}</strong> <Badge status={r.status} />
                  </span>
                  <small>
                    <Time at={r.created_at} />
                  </small>
                  <small>{shares(r)}</small>
                </button>
              </li>
            ))}
          </ul>
          <div className="routed-run">{chosen && <RunRoute key={chosen} id={chosen} />}</div>
        </div>
      )}
    </>
  );
}
