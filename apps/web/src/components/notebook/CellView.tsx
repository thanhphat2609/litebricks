import { useEffect, useState } from "react";
import CodeEditor from "../CodeEditor";
import { errorLine } from "../errorLine";
import { MenuItem } from "../Menu";
import CellHead, { Connection, DRAG } from "./CellHead";
import { cellKeys, selectCell } from "./cellKeys";
import CellOutput from "./CellOutput";
import Markdown from "./Markdown";
import { CellRun, isActive, Kind, NbCell } from "./useNotebook";

const DATABASES: Record<string, string> = {
  mysql: "MySQL",
  postgres: "PostgreSQL",
  sqlserver: "SQL Server",
  sqlite: "SQLite",
};

/** Which engine runs the cell; shown on every cell. */
export function engineOf(cell: NbCell, connections: Connection[]): string {
  if (cell.kind === "python") return "Polars";
  if (cell.kind === "markdown") return "Text";
  if (!cell.connection) return "DuckDB";
  return DATABASES[connections.find((c) => c.name === cell.connection)?.connection_type ?? ""] ?? "Database";
}

interface Props {
  cell: NbCell;
  run?: CellRun;
  connections: Connection[];
  first: boolean;
  last: boolean;
  focus: number;
  onChange: (patch: Partial<NbCell>) => void;
  onRun: (which?: "above" | "below") => void;
  onNext: () => void;
  onEdit: () => void;
  onAdd: (by: 0 | 1, kind: Kind) => void;
  onCopy: () => void;
  onSave: () => void;
  onMove: (by: number) => void;
  onDrop: (id: string) => void;
  onRemove: () => void;
  onUndo: () => void;
}

export default function CellView(p: Props) {
  const { cell, run } = p;
  const text = cell.kind === "markdown";
  const [editing, setEditing] = useState(!cell.source);
  const [hidden, setHidden] = useState({ code: false, result: false });
  const [over, setOver] = useState(false);
  useEffect(() => {
    if (!p.focus) return;
    setEditing(true); // the cursor cannot go into shown text, nor into hidden code
    setHidden((h) => ({ ...h, code: false }));
  }, [p.focus]);
  const engine = engineOf(cell, p.connections);
  const ran = run?.cell;
  const changed = !!ran && !isActive(run) && (ran.source !== cell.source || ran.connection !== cell.connection);
  const failure = !changed && run?.outputs.find((o) => o.type === "error");
  const wrong =
    failure && failure.type === "error" ? errorLine(failure.text, cell.source, cell.kind === "python") : null;
  const hasResult = !!run?.outputs.length;
  const next = () => {
    setEditing(false);
    p.onNext();
  };
  const toggle = (part: "code" | "result") => setHidden((h) => ({ ...h, [part]: !h[part] }));
  const menu: MenuItem[] = [
    ...(text ? [] : [{ label: hidden.code ? "Show code" : "Hide code", onClick: () => toggle("code") }]),
    ...(hasResult ? [{ label: hidden.result ? "Show result" : "Hide result", onClick: () => toggle("result") }] : []),
    { label: "Duplicate", onClick: p.onCopy },
    ...(p.first ? [] : [{ label: "Move up", onClick: () => p.onMove(-1) }]),
    ...(p.last ? [] : [{ label: "Move down", onClick: () => p.onMove(1) }]),
  ];
  return (
    <section
      className={`nb-cell ${over ? "drop" : ""}`}
      aria-label={`${engine} cell`}
      data-cell={cell.id}
      tabIndex={-1}
      onKeyDown={(e) =>
        cellKeys(e, {
          run: () => (text ? setEditing(false) : p.onRun()),
          next,
          edit: p.onEdit,
          addAbove: () => p.onAdd(0, "sql"),
          addBelow: () => p.onAdd(1, "sql"),
          remove: p.onRemove,
          undo: p.onUndo,
        })
      }
      onDragOver={(e) => {
        if (!e.dataTransfer.types.includes(DRAG)) return;
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        setOver(false);
        const id = e.dataTransfer.getData(DRAG);
        if (!id) return;
        e.preventDefault();
        p.onDrop(id);
      }}
    >
      <CellHead
        {...{ cell, run, engine, changed, editing, menu }}
        connections={p.connections}
        first={p.first}
        last={p.last}
        onChange={p.onChange}
        onRun={p.onRun}
        onEdit={setEditing}
        onRemove={p.onRemove}
      />
      {hidden.code && !text ? (
        <button className="nb-hidden" onClick={() => toggle("code")}>
          Code is hidden. Show it
        </button>
      ) : !text || editing ? (
        <CodeEditor
          autoHeight
          value={cell.source}
          onChange={(source) => p.onChange({ source })}
          language={cell.kind === "check" ? "sql" : cell.kind}
          onRun={text ? () => setEditing(false) : () => p.onRun()}
          onRunNext={next}
          onEscape={() => selectCell(cell.id)}
          errorLine={wrong}
          focus={p.focus}
          onSave={p.onSave}
        />
      ) : (
        <div className="nb-markdown" onDoubleClick={() => setEditing(true)}>
          <Markdown text={cell.source} />
        </div>
      )}
      {hasResult &&
        (hidden.result ? (
          <button className="nb-hidden" onClick={() => toggle("result")}>
            Result is hidden. Show it
          </button>
        ) : (
          <CellOutput run={run!} name={cell.name} />
        ))}
    </section>
  );
}
