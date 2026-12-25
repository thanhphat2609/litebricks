import { endOf, Route, seconds, Step } from "./types";

/** Tasks that ran at the same time get a line each. */
function lanes(steps: Step[], now: number): Step[][] {
  const out: Step[][] = [];
  for (const s of steps) {
    const free = out.find((lane) => (lane[lane.length - 1].ended_at ?? now) <= s.taken_at);
    if (free) free.push(s);
    else out.push([s]);
  }
  return out;
}

/** One band per machine, with its tasks as bars from left (start of the run) to right. */
export default function Timeline({
  route,
  selected,
  onSelect,
}: {
  route: Route;
  selected: string | null;
  onSelect: (task: string) => void;
}) {
  const { steps, now } = route;
  const from = Math.min(...steps.map((s) => s.ready_at));
  const until = Math.max(...steps.map((s) => s.ended_at ?? now));
  const length = Math.max(until - from, 0.1);
  const hosts = [...new Set(steps.map((s) => s.host))].sort();
  return (
    <div className="timeline" role="group" aria-label="Which machine ran what, and when">
      {hosts.map((host) => {
        const mine = steps.filter((s) => s.host === host);
        return (
          <div className="timeline-host" key={host}>
            <div className="timeline-name">
              <strong>{host}</strong>
              <small className="muted">
                {mine.length} {mine.length === 1 ? "task" : "tasks"}
              </small>
            </div>
            <div className="timeline-lanes">
              {lanes(mine, now).map((lane, i) => (
                <div className="timeline-lane" key={i}>
                  {lane.map((s) => (
                    <button
                      key={s.id}
                      type="button"
                      className={["bar", (s.outcome ?? "running").toLowerCase(), s.task_key === selected && "sel"]
                        .filter(Boolean)
                        .join(" ")}
                      style={{
                        left: `${(100 * (s.taken_at - from)) / length}%`,
                        width: `${(100 * ((s.ended_at ?? now) - s.taken_at)) / length}%`,
                      }}
                      title={`${s.task_key}: ${endOf(s, now)}`}
                      aria-pressed={s.task_key === selected}
                      onClick={() => onSelect(s.task_key)}
                    >
                      {s.task_key}
                    </button>
                  ))}
                </div>
              ))}
            </div>
          </div>
        );
      })}
      <div className="timeline-scale muted" aria-hidden="true">
        <span>0 s</span>
        <span>{seconds(length)}</span>
      </div>
    </div>
  );
}
