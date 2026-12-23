import Icon from "../Icon";
import Menu, { MenuItem } from "../Menu";
import { Badge, Spinner } from "../ui";
import { Elapsed } from "./CellOutput";
import { CellRun, isActive, Kind, NbCell } from "./useNotebook";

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
export const DRAG = "text/lb-cell";

interface Props {
  cell: NbCell;
  run?: CellRun;
  engine: string;
  connections: Connection[];
  first: boolean;
  last: boolean;
  changed: boolean; // the code is not what ran
  editing: boolean;
  menu: MenuItem[];
  onChange: (patch: Partial<NbCell>) => void;
  onRun: (which?: "above" | "below") => void;
  onEdit: (editing: boolean) => void;
  onRemove: () => void;
}

/** The bar on top of a cell: move and run at the left; result, language, delete and more at the right. */
export default function CellHead(p: Props) {
  const { cell, run, engine, onChange, onRun } = p;
  const text = cell.kind === "markdown";
  const names = p.connections.map((c) => c.name);
  if (cell.connection && !names.includes(cell.connection)) names.push(cell.connection);
  return (
    <div className="nb-head">
      <span
        className="grip"
        draggable
        title="Drag to move the cell"
        onDragStart={(e) => {
          e.dataTransfer.setData(DRAG, cell.id);
          e.dataTransfer.effectAllowed = "move";
        }}
      >
        <Icon name="grip" size={14} />
      </span>
      {!text && (
        <span className="run-group">
          <button
            className="icon-btn"
            title="Run this cell (Ctrl+Enter)"
            aria-label="Run cell"
            disabled={isActive(run)}
            onClick={() => onRun()}
          >
            {run?.status === "RUNNING" ? <Spinner /> : <Icon name="play" size={16} />}
          </button>
          <Menu
            label="Run options"
            icon="chevronDown"
            items={[
              { label: "Run this cell", onClick: () => onRun() },
              ...(p.first ? [] : [{ label: "Run all above", onClick: () => onRun("above") }]),
              ...(p.last ? [] : [{ label: "Run this and all below", onClick: () => onRun("below") }]),
            ]}
          />
        </span>
      )}
      <span className={`engine ${engine.toLowerCase()}`} title={text ? "Notes" : `This cell runs on ${engine}`}>
        {engine}
      </span>
      {cell.kind === "check" && (
        <>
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
          {p.changed && (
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
          title={p.editing ? "Show" : "Edit"}
          aria-label={p.editing ? "Show text" : "Edit text"}
          onClick={() => p.onEdit(!p.editing)}
        >
          <Icon name={p.editing ? "check" : "edit"} size={15} />
        </button>
      )}
      <select
        aria-label="Language"
        title="Language of the cell"
        value={cell.kind}
        onChange={(e) => {
          const kind = e.target.value as Kind;
          // a Python cell has no name, and only SQL runs on a connection
          onChange({ kind, connection: null, name: kind === "sql" || kind === "check" ? cell.name : null });
        }}
      >
        {KINDS.map(([kind, label]) => (
          <option key={kind} value={kind}>
            {label}
          </option>
        ))}
      </select>
      <button className="icon-btn" title="Delete cell" aria-label="Delete cell" onClick={p.onRemove}>
        <Icon name="trash" size={15} />
      </button>
      <Menu label="More for this cell" items={p.menu} />
    </div>
  );
}
