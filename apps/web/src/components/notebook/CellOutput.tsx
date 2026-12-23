import { useEffect, useState } from "react";
import ResultGrid from "../ResultGrid";
import { CellRun, Output } from "./useNotebook";

function One({ out, name }: { out: Output; name: string }) {
  if (out.type === "table")
    return (
      <div className="nb-table">
        <ResultGrid columns={out.columns} rows={out.rows} maxRows={200} truncated={out.truncated} fileName={name} />
      </div>
    );
  return <pre className={`nb-text ${out.type}`}>{out.text}</pre>;
}

/** What a cell printed and returned. */
export default function CellOutput({ run, name }: { run: CellRun; name: string | null }) {
  return (
    <div className="nb-out">
      {run.outputs.map((o, i) => (
        <One key={i} out={o} name={name ?? "result"} />
      ))}
    </div>
  );
}

/** How long the cell ran, or runs until now. */
export function Elapsed({ run }: { run: CellRun }) {
  const [, tick] = useState(0);
  const running = run.status === "RUNNING";
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => tick((n) => n + 1), 500);
    return () => clearInterval(t);
  }, [running]);
  if (!run.started_at) return null;
  const ms = (run.ended_at ? Date.parse(run.ended_at) : Date.now()) - Date.parse(run.started_at);
  return <span className="muted small">{(Math.max(0, ms) / 1000).toFixed(1)} s</span>;
}
