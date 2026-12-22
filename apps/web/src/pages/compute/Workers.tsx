import { WorkerInfo } from "../../api";
import { Time } from "../../components/ui";

export default function Workers({ workers }: { workers: WorkerInfo[] }) {
  return (
    <>
      <h3>Workers</h3>
      <table className="plain">
        <thead>
          <tr>
            <th>Worker</th>
            <th>Machine</th>
            <th>Queues</th>
            <th>Busy</th>
            <th>Started</th>
          </tr>
        </thead>
        <tbody>
          {workers.map((w) => (
            <tr key={w.id}>
              <td>
                <code>{w.id}</code>
              </td>
              <td>{w.host}</td>
              <td>{w.queues.join(", ")}</td>
              <td>
                {w.running} of {w.concurrency}
              </td>
              <td>{<Time at={w.started_at} />}</td>
            </tr>
          ))}
          {!workers.length && (
            <tr>
              <td colSpan={5} className="muted">
                No worker is running.
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </>
  );
}
