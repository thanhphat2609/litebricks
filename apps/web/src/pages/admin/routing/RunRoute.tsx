import { useCallback, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../../api";
import { Badge, ErrorBox, Spinner, useAsync, usePoll } from "../../../components/ui";
import Timeline from "./Timeline";
import { endOf, Route, seconds, Step } from "./types";

const ACTIVE = ["PENDING", "RUNNING"];

function Words({ step: s, now }: { step: Step; now: number }) {
  const place = s.places ? ` (now ${s.busy} of ${s.places} places busy)` : "";
  return (
    <div>
      waited {seconds(s.taken_at - s.ready_at)} in <code>{s.queue}</code> → taken by{" "}
      <strong title={s.worker}>{s.host}</strong>
      {place} → {endOf(s, now)}
    </div>
  );
}

/** One run: the bars, and the route of every task in words. */
export default function RunRoute({ id }: { id: string }) {
  const route = useAsync(() => api.get<Route>(`/api/2.0/routing/runs/${id}`), [id]);
  const [task, setTask] = useState<string | null>(null);
  const r = route.data;
  const active = !!r && ACTIVE.includes(r.status);
  const reload = route.reload;
  usePoll(
    useCallback(() => {
      if (active) reload();
    }, [active, reload]),
    2000,
  );
  if (!r) return route.error ? <ErrorBox error={route.error} /> : <Spinner />;
  const order = [...new Set(r.steps.map((s) => s.task_key))]; // tasks that no worker took come last
  const place = (key: string) => (order.includes(key) ? order.indexOf(key) : order.length);
  const tasks = [...r.tasks].sort((a, b) => place(a.task_key) - place(b.task_key));
  return (
    <>
      <ErrorBox error={route.error} />
      {r.steps.length > 0 && <Timeline route={r} selected={task} onSelect={setTask} />}
      <div className="scroll-x">
        <table className="plain" aria-label="The route of each task">
          <thead>
            <tr>
              <th>Task</th>
              <th>Status</th>
              <th>Route</th>
            </tr>
          </thead>
          <tbody>
            {tasks.map((t) => {
              const steps = r.steps.filter((s) => s.task_key === t.task_key);
              return (
                <tr key={t.task_key} className={t.task_key === task ? "sel" : undefined}>
                  <td>{t.task_key}</td>
                  <td>
                    <Badge status={t.status} />
                  </td>
                  <td>
                    {steps.map((s) => (
                      <Words key={s.id} step={s} now={r.now} />
                    ))}
                    {t.status === "QUEUED" && (
                      <div className="muted">
                        waits in <code>{t.queue}</code> for a free worker
                      </div>
                    )}
                    {!steps.length && t.status !== "QUEUED" && (
                      <span className="muted">no worker took it{t.message ? `: ${t.message}` : ""}</span>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p>
        <Link to={`/jobs/runs/${r.id}`}>Open this run with its logs</Link>
      </p>
    </>
  );
}
