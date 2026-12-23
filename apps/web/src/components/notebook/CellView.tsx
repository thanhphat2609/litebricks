import { useEffect, useState } from "react";
import CodeEditor from "../CodeEditor";
import { errorLine } from "../errorLine";
import Icon from "../Icon";
import Menu, { MenuItem } from "../Menu";
import { Badge, DataGrid, Spinner } from "../ui";
import Markdown from "./Markdown";
import { CellRun, isActive, Kind, NbCell, Output } from "./useNotebook";

export interface Connection {
  name: string;
  connection_type: string;
}
export const KINDS: [Kind, string][] = [
  ["sql", "SQL"],
  ["python", "Python"],
  ["check", "Check"],
  ["markdown", "Text"],
];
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

function OutputView({ out }: { out: Output }) {
  if (out.type === "table") {
    return (
      <div className="nb-table">
        <DataGrid columns={out.columns} rows={out.rows} maxRows={200} />
        <p className="hint">
          {out.rows.length.toLocaleString()} row{out.rows.length === 1 ? "" : "s"}
          {out.truncated ? " shown; there are more" : ""}
        </p>
      </div>
    );
  }
  return <pre className={`nb-text ${out.type}`}>{out.text}</pre>;
}

function Elapsed({ run }: { run: CellRun }) {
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
  onCopy: () => void;
  onSave: () => void;
  onMove: (by: number) => void;
  onRemove: () => void;
}

export default function CellView({
  cell,
  run,
  connections,
  first,
  last,
  focus,
  onChange,
  onRun,
  onNext,
  onCopy,
  onSave,
  onMove,
  onRemove,
}: Props) {
  const text = cell.kind === "markdown";
  const [editing, setEditing] = useState(!text || !cell.source);
  const engine = engineOf(cell, connections);
  const names = connections.map((c) => c.name);
  if (cell.connection && !names.includes(cell.connection)) names.push(cell.connection);
  const ran = run?.cell;
  const changed = !!ran && !isActive(run) && (ran.source !== cell.source || ran.connection !== cell.connection);
  const failure = !changed && run?.outputs.find((o) => o.type === "error");
  const wrong =
    failure && failure.type === "error" ? errorLine(failure.text, cell.source, cell.kind === "python") : null;
  const menu: MenuItem[] = [
    ...(text || first ? [] : [{ label: "Run all above", onClick: () => onRun("above") }]),
    ...(text || last ? [] : [{ label: "Run this and all below", onClick: () => onRun("below") }]),
    { label: "Duplicate", onClick: onCopy },
    ...KINDS.filter(([k]) => k !== cell.kind).map(([kind, label]) => ({
      label: `Change to ${label}`,
      // a Python cell has no name, and only SQL runs on a connection
      onClick: () => onChange({ kind, connection: null, name: kind === "sql" || kind === "check" ? cell.name : null }),
    })),
    ...(first ? [] : [{ label: "Move up", onClick: () => onMove(-1) }]),
    ...(last ? [] : [{ label: "Move down", onClick: () => onMove(1) }]),
    { label: "Delete cell", danger: true, onClick: onRemove },
  ];
  return (
    <section className="nb-cell" aria-label={`${engine} cell`}>
      <div className="nb-head">
        {!text && (
          <button
            className="icon-btn"
            title="Run this cell (Ctrl+Enter). Shift+Enter also goes to the next cell"
            aria-label="Run cell"
            disabled={isActive(run)}
            onClick={() => onRun()}
          >
            {run?.status === "RUNNING" ? <Spinner /> : <Icon name="play" size={16} />}
          </button>
        )}
        <span className={`engine ${engine.toLowerCase()}`} title={text ? "Notes" : `This cell runs on ${engine}`}>
          {engine}
        </span>
        {cell.kind === "check" && (
          <>
            <strong className="small">Check</strong>
            <input
              aria-label="Check name"
              placeholder="no_bad_rows"
              value={cell.name ?? ""}
              onChange={(e) => onChange({ name: e.target.value.trim() || null })}
            />
            <span className="muted small">lists bad rows; passes when there are none</span>
          </>
        )}
        {cell.kind === "sql" && (
          <>
            <input
              aria-label="Result name"
              placeholder="result name"
              value={cell.name ?? ""}
              title="Later cells can use the result by this name"
              onChange={(e) => onChange({ name: e.target.value.trim() || null })}
            />
            {names.length > 0 && (
              <select
                aria-label="Run in"
                value={cell.connection ?? ""}
                onChange={(e) => onChange({ connection: e.target.value || null })}
                title="Where the query runs"
              >
                <option value="">LiteBricks</option>
                {names.map((n) => (
                  <option key={n} value={n}>
                    {n}
                  </option>
                ))}
              </select>
            )}
          </>
        )}
        <span className="grow" />
        {run && (
          <>
            {changed && (
              <span className="muted small" title="The result below is from an older version of this code">
                changed since it ran
              </span>
            )}
            <Elapsed run={run} />
            <Badge status={run.status} />
          </>
        )}
        {text && (
          <button
            className="icon-btn"
            title={editing ? "Show" : "Edit"}
            aria-label={editing ? "Show text" : "Edit text"}
            onClick={() => setEditing(!editing)}
          >
            <Icon name={editing ? "check" : "edit"} size={15} />
          </button>
        )}
        <Menu label="More for this cell" items={menu} />
      </div>
      {editing ? (
        <CodeEditor
          autoHeight
          value={cell.source}
          onChange={(source) => onChange({ source })}
          language={cell.kind === "check" ? "sql" : cell.kind}
          onRun={text ? () => setEditing(false) : () => onRun()}
          onRunNext={() => {
            if (text) setEditing(false);
            onNext();
          }}
          errorLine={wrong}
          focus={focus}
          onSave={onSave}
        />
      ) : (
        <div className="nb-markdown" onDoubleClick={() => setEditing(true)}>
          <Markdown text={cell.source} />
        </div>
      )}
      {!!run?.outputs.length && (
        <div className="nb-out">
          {run.outputs.map((o, i) => (
            <OutputView key={i} out={o} />
          ))}
        </div>
      )}
    </section>
  );
}
