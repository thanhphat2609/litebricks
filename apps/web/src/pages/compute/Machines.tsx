import { WorkerInfo } from "../../api";
import { fmtBytes } from "../../components/ui";

export interface Machine {
  name: string;
  cpus: number | null;
  memory_total: number | null;
  memory_available: number | null;
  server: boolean;
}

/** One row per VM: what it does and how much memory is left. */
export default function Machines({ machines, workers }: { machines: Machine[]; workers: WorkerInfo[] }) {
  return (
    <>
      <h3>Machines</h3>
      <div className="scroll-x">
        <table className="plain">
          <thead>
            <tr>
              <th>Machine</th>
              <th>What runs here</th>
              <th>CPUs</th>
              <th>Memory in use</th>
            </tr>
          </thead>
          <tbody>
            {machines.map((m) => {
              const queues = workers.filter((w) => w.host === m.name).flatMap((w) => w.queues);
              const total = m.memory_total;
              const used = total && m.memory_available != null ? total - m.memory_available : null;
              return (
                <tr key={m.name}>
                  <td>{m.name}</td>
                  <td>{[...(m.server ? ["web app"] : []), ...new Set(queues)].join(", ")}</td>
                  <td>{m.cpus ?? "—"}</td>
                  <td>
                    {used == null || !total ? (
                      "—"
                    ) : (
                      <span className="load">
                        {fmtBytes(used)} of {fmtBytes(total)}
                        <meter min={0} max={total} high={total * 0.85} value={used} aria-label={`${m.name}: memory`} />
                      </span>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </>
  );
}
