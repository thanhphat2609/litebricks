import { fmtSeconds } from "../../../components/ui";
import { MachineWork, seconds } from "./types";

const PERIODS = [
  [1, "Last 24 hours"],
  [7, "Last 7 days"],
  [30, "Last 30 days"],
] as const;

/** How many tasks each machine took, and what became of them. */
export default function Shares({
  machines,
  days,
  onDays,
}: {
  machines: MachineWork[];
  days: number;
  onDays: (n: number) => void;
}) {
  const all = machines.reduce((n, m) => n + m.tasks, 0);
  return (
    <>
      <div className="row routing-head">
        <h3>Tasks per machine</h3>
        <select aria-label="Period" value={days} onChange={(e) => onDays(Number(e.target.value))}>
          {PERIODS.map(([n, text]) => (
            <option key={n} value={n}>
              {text}
            </option>
          ))}
        </select>
      </div>
      <div className="scroll-x">
        <table className="plain" aria-label="Tasks per machine">
          <thead>
            <tr>
              <th>Machine</th>
              <th>Tasks taken</th>
              <th>From queue</th>
              <th>Failed</th>
              <th title="Its worker died or was stopped, and the task went back to the queue">Moved away</th>
              <th>Time at work</th>
              <th>Average wait</th>
            </tr>
          </thead>
          <tbody>
            {machines.map((m) => (
              <tr key={m.name}>
                <td>
                  {m.name} {!m.online && <small className="muted">not running now</small>}
                </td>
                <td>
                  <span className="load">
                    <meter min={0} max={all || 1} value={m.tasks} aria-label={`${m.name}: share of all tasks`} />
                    {m.tasks}
                    {all > 0 && <span className="muted">{Math.round((100 * m.tasks) / all)}%</span>}
                  </span>
                </td>
                <td>
                  {Object.entries(m.queues)
                    .map(([q, n]) => `${q} ${n}`)
                    .join(", ") || "—"}
                </td>
                <td className={m.failed ? "bad-text" : undefined}>{m.failed}</td>
                <td>{m.moved}</td>
                <td>{m.tasks ? fmtSeconds(m.busy_seconds) : "—"}</td>
                <td>{m.mean_wait_seconds == null ? "—" : seconds(m.mean_wait_seconds)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
