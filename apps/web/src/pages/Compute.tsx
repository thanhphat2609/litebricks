import { useEffect } from "react";
import { api, QueueInfo, WorkerInfo } from "../api";
import { ErrorBox, KeyValues, Spinner, useAsync } from "../components/ui";
import Engines, { Engine } from "./compute/Engines";
import Machines, { Machine } from "./compute/Machines";
import Memory, { HeavyTask } from "./compute/Memory";
import Queues from "./compute/Queues";
import Workers from "./compute/Workers";

interface ComputeInfo {
  engines: Engine[];
  python: string;
  platform: string;
  execution: "local" | "queue";
  queues: QueueInfo[];
  workers: WorkerInfo[];
  machines: Machine[];
  heaviest: HeavyTask[];
  active_runs: number;
  data_home: string | null;
}

export default function ComputePage() {
  const c = useAsync(() => api.get<ComputeInfo>("/api/2.0/compute"), []);
  useEffect(() => {
    const t = setInterval(c.reload, 5000);
    return () => clearInterval(t);
  }, [c.reload]);
  return (
    <div className="page">
      <header className="page-head">
        <h1>Compute</h1>
      </header>
      <p className="hint">
        SQL runs on <strong>DuckDB</strong> and Python data work on <strong>Polars</strong>. Job tasks wait in a{" "}
        <strong>queue</strong> until a worker that serves it has a free slot.
      </p>
      <ErrorBox error={c.error} />
      {c.loading && !c.data && <Spinner />}
      {c.data && (
        <>
          <Queues queues={c.data.queues} local={c.data.execution === "local"} />
          <Machines machines={c.data.machines} workers={c.data.workers} />
          <Memory heaviest={c.data.heaviest} />
          <Workers workers={c.data.workers} />
          <h3>Engines</h3>
          <Engines engines={c.data.engines} />
          <KeyValues
            items={[
              ["Python", c.data.python],
              ["Platform", c.data.platform],
              ["Active runs now", c.data.active_runs],
              ["Data directory", c.data.data_home && <code>{c.data.data_home}</code>],
            ]}
          />
        </>
      )}
    </div>
  );
}
