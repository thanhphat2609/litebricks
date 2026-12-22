import { Fragment, ReactNode, useEffect } from "react";
import { api } from "../../api";
import Icon from "../Icon";
import { ErrorBox, Spinner, useAsync } from "../ui";
import CellView, { Connection } from "./CellView";
import { Kind, useNotebook } from "./useNotebook";

export const NB_SUFFIX = ".nb.py";
export const isNotebook = (path: string | null) => !!path && path.toLowerCase().endsWith(NB_SUFFIX);
const KINDS: [Kind, string][] = [
  ["sql", "SQL"],
  ["python", "Python"],
  ["check", "Check"],
  ["markdown", "Text"],
];
const STATUS = { QUEUED: "waiting for a free slot", RUNNING: "running", CLOSED: "not started" };

function AddCell({ onAdd, always }: { onAdd: (k: Kind) => void; always?: boolean }) {
  return (
    <div className={`nb-add ${always ? "always" : ""}`}>
      {KINDS.map(([k, label]) => (
        <button key={k} onClick={() => onAdd(k)}>
          <Icon name="plus" size={13} /> {label}
        </button>
      ))}
    </div>
  );
}

/** ``actions`` are the buttons that every file has (rename, delete, ...). */
export default function Notebook({
  path,
  actions,
  onDirty,
}: {
  path: string;
  actions: ReactNode;
  onDirty: (d: boolean) => void;
}) {
  const nb = useNotebook(path);
  const conns = useAsync(() => api.get<{ connections: Connection[] }>("/api/2.1/unity-catalog/connections"), []);
  useEffect(() => {
    onDirty(nb.dirty);
    return () => onDirty(false);
  }, [nb.dirty, onDirty]);
  if (!nb.cells)
    return (
      <>
        <ErrorBox error={nb.error} />
        {!nb.error && <Spinner />}
      </>
    );
  const status = nb.session?.status ?? "CLOSED";
  return (
    <>
      <div className="toolbar">
        <strong className="nb-title" title={path}>
          {path.split("/").pop()!.slice(0, -NB_SUFFIX.length)}
          {nb.dirty ? " ●" : ""}
        </strong>
        <span
          className={`nb-status ${status.toLowerCase()}`}
          title="The notebook's own process, which keeps the variables"
        >
          {STATUS[status]}
        </span>
        <span className="grow" />
        {nb.active ? (
          <button className="danger" onClick={nb.stop}>
            Stop
          </button>
        ) : (
          <button className="primary" onClick={() => nb.run()}>
            <Icon name="play" size={14} /> Run all
          </button>
        )}
        <button disabled={status === "CLOSED"} onClick={nb.restart} title="Forget all variables and start again">
          Restart
        </button>
        <button disabled={!nb.dirty} onClick={nb.save} title="Ctrl+S. Running a cell also saves.">
          Save
        </button>
        {actions}
      </div>
      <ErrorBox error={nb.error} />
      {status === "CLOSED" && nb.session?.message && <p className="hint pad">{nb.session.message}</p>}
      <div className="nb-cells">
        {nb.cells.map((c, i) => (
          <Fragment key={c.id}>
            <AddCell onAdd={(k) => nb.add(i, k)} />
            <CellView
              cell={c}
              run={nb.runs[c.id]}
              connections={conns.data?.connections ?? []}
              first={i === 0}
              last={i === nb.cells!.length - 1}
              onChange={(p) => nb.change(c.id, p)}
              onRun={() => nb.run([c.id])}
              onSave={nb.save}
              onMove={(by) => nb.move(c.id, by)}
              onRemove={() => nb.remove(c.id)}
            />
          </Fragment>
        ))}
        <AddCell always onAdd={(k) => nb.add(nb.cells!.length, k)} />
        <p className="hint">
          Give a SQL cell a result name to use it in later cells: in Python it is a Polars LazyFrame. SQL cells can read
          any Polars frame by its name. Read and write tables with SQL. A check is a query for bad rows: any row fails
          the notebook. <code>:run_date</code> in SQL and <code>params["run_date"]</code> in Python give the day of the
          run.
        </p>
      </div>
    </>
  );
}
