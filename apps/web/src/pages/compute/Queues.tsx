import { QueueInfo } from "../../api";
import { fmtSeconds } from "../../components/ui";

/** How full each queue is now, and how long tasks waited in the last day. */
export default function Queues({ queues, local }: { queues: QueueInfo[]; local: boolean }) {
  return (
    <>
      <h3>Queues</h3>
      <div className="scroll-x">
        <table className="plain">
          <thead>
            <tr>
              <th>Queue</th>
              <th>Running now</th>
              <th>Waiting now</th>
              <th>Longest wait now</th>
              <th>Tasks, last 24 hours</th>
              <th>They waited</th>
            </tr>
          </thead>
          <tbody>
            {queues.map((q) => (
              <tr key={q.name}>
                <td>{q.name}</td>
                <td>
                  {q.slots ? (
                    <span className="load">
                      {q.running} of {q.slots}
                      <meter min={0} max={q.slots} value={q.running} aria-label={`${q.name}: slots in use`} />
                    </span>
                  ) : (
                    <span className="muted">
                      {local ? "starts with the first job" : "no worker is serving this queue"}
                    </span>
                  )}
                </td>
                <td>{q.waiting}</td>
                <td>{q.waiting_seconds == null ? "—" : fmtSeconds(q.waiting_seconds)}</td>
                <td>{q.day?.tasks ?? "—"}</td>
                <td>
                  {q.day &&
                    `${fmtSeconds(q.day.mean_wait_seconds)} on average, ` +
                      `${fmtSeconds(q.day.longest_wait_seconds)} at most`}
                  {!q.day && "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
