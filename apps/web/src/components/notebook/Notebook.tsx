import { Fragment, MutableRefObject, ReactNode, useEffect, useState } from "react";
import { api } from "../../api";
import { known, learnTables } from "../../suggestions";
import Icon from "../Icon";
import { Confirm, ErrorBox, Modal, Spinner, useAsync } from "../ui";
import { Connection, KINDS } from "./CellHead";
import { KEYS, selectCell } from "./cellKeys";
import CellView from "./CellView";
import { Kind, useNotebook } from "./useNotebook";

export const NB_SUFFIX = ".nb.py";
export const isNotebook = (path: string | null) => !!path && path.toLowerCase().endsWith(NB_SUFFIX);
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

function Undo({ onUndo, onClose }: { onUndo: () => void; onClose: () => void }) {
  return (
    <div className="nb-undo" role="status">
      Cell deleted
      <button onClick={onUndo}>Undo</button>
      <span className="grow" />
      <button className="icon-btn" title="Close" aria-label="Close" onClick={onClose}>
        <Icon name="x" size={14} />
      </button>
    </div>
  );
}

/** ``actions`` are the buttons that every file has (rename, delete, ...). ``saveRef`` saves what is not saved yet. */
export default function Notebook({
  path,
  database,
  actions,
  saveRef,
}: {
  path: string;
  database: string;
  actions: ReactNode;
  saveRef: MutableRefObject<(() => Promise<boolean>) | null>;
}) {
  const nb = useNotebook(path);
  const conns = useAsync(() => api.get<{ connections: Connection[] }>("/api/2.1/unity-catalog/connections"), []);
  const { save, active, cells, runs } = nb;
  useEffect(() => {
    saveRef.current = save;
    return () => {
      saveRef.current = null;
    };
  }, [save, saveRef]);
  // for the suggestions: a cell that ran may have made a table
  useEffect(() => {
    if (!active) learnTables(database);
  }, [active, database]);
  useEffect(() => {
    known.results = (cells ?? []).flatMap((c) => {
      const table = runs[c.id]?.outputs.find((o) => o.type === "table");
      const columns = table?.type === "table" ? table.columns.map((x) => x.name) : [];
      return c.kind === "sql" && c.name ? [{ name: c.name, columns }] : [];
    });
  }, [cells, runs]);
  // which editor gets the cursor; the number makes every request a new one
  const [focus, setFocus] = useState({ id: "", no: 0 });
  const goTo = (id: string) => setFocus((f) => ({ id, no: f.no + 1 }));
  const [deleting, setDeleting] = useState<string | null>(null);
  const [keys, setKeys] = useState(false);
  const undo = () => {
    const id = nb.undo();
    if (id) setTimeout(() => selectCell(id));
  };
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
        </strong>
        <span
          className={`nb-status ${status.toLowerCase()}`}
          title="The notebook's own process, which keeps the variables"
        >
          {STATUS[status]}
        </span>
        <span className={`nb-saved ${nb.saving}`} role="status" title="Changes are saved by themselves">
          {nb.saving === "failed" ? "Not saved" : nb.dirty ? "Saving…" : "Saved"}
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
        {nb.saving === "failed" && <button onClick={nb.save}>Save again</button>}
        {actions}
      </div>
      <ErrorBox error={nb.error} />
      {status === "CLOSED" && nb.session?.message && <p className="hint pad">{nb.session.message}</p>}
      <div className="nb-cells">
        {nb.cells.map((c, i) => (
          <Fragment key={c.id}>
            {nb.removed?.at === i && <Undo onUndo={undo} onClose={nb.forget} />}
            <AddCell onAdd={(k) => goTo(nb.add(i, k))} />
            <CellView
              cell={c}
              run={nb.runs[c.id]}
              connections={conns.data?.connections ?? []}
              first={i === 0}
              last={i === nb.cells!.length - 1}
              onChange={(p) => nb.change(c.id, p)}
              focus={focus.id === c.id ? focus.no : 0}
              onRun={(which) => {
                const part = { above: nb.cells!.slice(0, i), below: nb.cells!.slice(i) };
                nb.run((which ? part[which] : [c]).map((x) => x.id));
              }}
              onNext={() => {
                if (c.kind !== "markdown") nb.run([c.id]);
                goTo(nb.cells![i + 1]?.id ?? nb.add(i + 1, c.kind));
              }}
              onEdit={() => goTo(c.id)}
              onAdd={(by, kind) => goTo(nb.add(i + by, kind))}
              onCopy={() => goTo(nb.add(i + 1, c.kind, c))}
              onSave={nb.save}
              onMove={(by) => nb.move(c.id, by)}
              onDrop={(id) => nb.move(id, i - nb.cells!.findIndex((x) => x.id === id))}
              onRemove={() => setDeleting(c.id)}
              onUndo={undo}
            />
          </Fragment>
        ))}
        {nb.removed && nb.removed.at >= nb.cells.length && <Undo onUndo={undo} onClose={nb.forget} />}
        <AddCell always onAdd={(k) => goTo(nb.add(nb.cells!.length, k))} />
        <p className="hint">
          <button className="link" onClick={() => setKeys(true)}>
            Keyboard shortcuts
          </button>
          {". "}
          Give a SQL cell a result name to use it in later cells: in Python it is a Polars LazyFrame. SQL cells can read
          any Polars frame by its name. Read and write tables with SQL. A check is a query for bad rows: any row fails
          the notebook. <code>:run_date</code> in SQL and <code>params["run_date"]</code> in Python give the day of the
          run.
        </p>
      </div>
      {deleting && (
        <Confirm
          danger
          title="Delete this cell?"
          message="Its code and its result go away. Undo brings it back until you leave the notebook."
          onNo={() => {
            setDeleting(null);
            selectCell(deleting);
          }}
          onYes={() => {
            const at = nb.cells!.findIndex((c) => c.id === deleting);
            const next = nb.cells![at + 1] ?? nb.cells![at - 1];
            nb.remove(deleting);
            setDeleting(null);
            if (next) setTimeout(() => selectCell(next.id));
          }}
        />
      )}
      {keys && (
        <Modal title="Shortcuts" onClose={() => setKeys(false)}>
          <table className="plain">
            <tbody>
              {KEYS.map(([key, what]) => (
                <tr key={key}>
                  <td className="nowrap">
                    <kbd>{key}</kbd>
                  </td>
                  <td>{what}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="hint">On a Mac, use Cmd in place of Ctrl.</p>
        </Modal>
      )}
    </>
  );
}
