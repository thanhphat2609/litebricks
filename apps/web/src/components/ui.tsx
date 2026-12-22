import { ReactNode, useCallback, useEffect, useRef, useState } from "react";
import Icon from "./Icon";

// ---------------------------------------------------------------- helpers
export const fmtTime = (s: string | null | undefined) => {
  if (!s) return "—";
  const d = new Date(s);
  return isNaN(d.getTime()) ? s : d.toLocaleString();
};
/** "5 min ago", "in 3 h"; a plain date when it is more than a week away. */
export const fmtAgo = (s: string, now = Date.now()) => {
  const ms = new Date(s).getTime() - now,
    min = Math.abs(ms) / 60000;
  if (isNaN(ms)) return s;
  if (min < 1) return ms > 0 ? "in a moment" : "just now";
  if (min >= 7 * 24 * 60)
    return new Date(s).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
  const text =
    min < 60
      ? `${Math.floor(min)} min`
      : min < 48 * 60
        ? `${Math.floor(min / 60)} h`
        : `${Math.floor(min / 1440)} days`;
  return ms > 0 ? `in ${text}` : `${text} ago`;
};
export const fmtBytes = (n: number | null | undefined) => {
  if (n == null) return "—";
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  let v = n;
  while (v >= 1024 && i < u.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v.toFixed(i && v < 100 ? 1 : 0)} ${u[i]}`;
};
export const fmtSeconds = (s: number) =>
  s < 1 ? "under 1s" : s < 60 ? `${Math.round(s)}s` : `${Math.floor(s / 60)}m ${Math.round(s % 60)}s`;
export const fmtDuration = (a: string | null, b: string | null) => {
  if (!a) return "—";
  const ms = (b ? new Date(b).getTime() : Date.now()) - new Date(a).getTime();
  if (ms < 1000) return `${Math.max(ms, 0)} ms`;
  const s = Math.floor(ms / 1000);
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`;
};
export const errMsg = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** Run an async loader, track loading/error, expose reload. Ignores results from stale calls. */
export function useAsync<T>(fn: () => Promise<T>, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const seq = useRef(0);
  const run = useCallback(() => {
    const id = ++seq.current;
    setLoading(true);
    fn()
      .then((d) => {
        if (id === seq.current) {
          setData(d);
          setError(null);
        }
      })
      .catch((e) => {
        if (id === seq.current) setError(errMsg(e));
      })
      .finally(() => {
        if (id === seq.current) setLoading(false);
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  useEffect(() => {
    run();
  }, [run]);
  return { data, error, loading, reload: run, setData };
}

// ---------------------------------------------------------------- small components
/** A time in words; the exact time shows on hover. */
export function Time({ at }: { at: string | null | undefined }) {
  return at ? (
    <time className="nowrap" dateTime={at} title={fmtTime(at)}>
      {fmtAgo(at)}
    </time>
  ) : (
    <>—</>
  );
}

export function Badge({ status, label }: { status: string; label?: string }) {
  const cls =
    (
      {
        SUCCESS: "ok",
        FINISHED: "ok",
        RUNNING: "run",
        PENDING: "pend",
        QUEUED: "pend",
        FAILED: "bad",
        TIMED_OUT: "bad",
        CANCELED: "warn",
        PAUSED: "warn",
        SKIPPED: "muted",
        MANAGED: "muted",
        EXTERNAL: "muted",
        VIEW: "run",
      } as Record<string, string>
    )[status] ?? "muted";
  return <span className={`badge ${cls}`}>{label ?? status.replace("_", " ")}</span>;
}

export function ErrorBox({ error }: { error: string | null }) {
  return error ? (
    <div className="error-box" role="alert">
      {error}
    </div>
  ) : null;
}

export function Spinner() {
  return <span className="spinner" aria-label="loading" />;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>;
}

export function Tabs({ tabs, active, onChange }: { tabs: string[]; active: string; onChange: (t: string) => void }) {
  return (
    <div className="tabs" role="tablist">
      {tabs.map((t) => (
        <button
          key={t}
          role="tab"
          aria-selected={t === active}
          className={t === active ? "tab active" : "tab"}
          onClick={() => onChange(t)}
        >
          {t}
        </button>
      ))}
    </div>
  );
}

export function Modal({
  title,
  onClose,
  children,
  wide,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
  wide?: boolean;
}) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);
  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={wide ? "modal wide" : "modal"} role="dialog" aria-label={title}>
        <div className="modal-head">
          <h3>{title}</h3>
          <button className="icon-btn" onClick={onClose} aria-label="Close">
            <Icon name="x" size={16} />
          </button>
        </div>
        <div className="modal-body">{children}</div>
      </div>
    </div>
  );
}

export function Confirm({
  title,
  message,
  onYes,
  onNo,
  danger,
}: {
  title: string;
  message: string;
  onYes: () => void;
  onNo: () => void;
  danger?: boolean;
}) {
  return (
    <Modal title={title} onClose={onNo}>
      <p>{message}</p>
      <div className="row end">
        <button onClick={onNo}>Cancel</button>
        <button className={danger ? "danger" : "primary"} onClick={onYes}>
          {danger ? "Delete" : "Confirm"}
        </button>
      </div>
    </Modal>
  );
}

// ---------------------------------------------------------------- data grid
const cell = (v: unknown): ReactNode => {
  if (v === null || v === undefined) return <span className="null">NULL</span>;
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
};

const isNumeric = (type?: string) =>
  /^(u?(tiny|small|big|huge)?int(eger|\d+)?|long|short|byte|decimal|numeric|double|float\d*|real)\s*(\(.*\))?$/i.test(
    type ?? "",
  );

export function DataGrid({
  columns,
  rows,
  maxRows = 1000,
}: {
  columns: { name: string; type?: string }[];
  rows: unknown[][];
  maxRows?: number;
}) {
  const [all, setAll] = useState(false);
  const shown = all ? rows : rows.slice(0, maxRows);
  if (!columns.length) return null;
  const num = columns.map((c) => isNumeric(c.type));
  return (
    <div className="grid-wrap">
      <table className="grid">
        <thead>
          <tr>
            <th className="rownum">#</th>
            {columns.map((c, i) => (
              <th key={i} title={c.type} className={num[i] ? "num" : ""}>
                {c.name}
                <small>{c.type}</small>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {shown.map((r, i) => (
            <tr key={i}>
              <td className="rownum">{i + 1}</td>
              {r.map((v, j) => (
                <td key={j} className={num[j] || typeof v === "number" ? "num" : ""}>
                  {cell(v)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {!all && rows.length > maxRows && (
        <div className="grid-more">
          Showing first {maxRows.toLocaleString()} of {rows.length.toLocaleString()} rows.{" "}
          <button className="link" onClick={() => setAll(true)}>
            Show all
          </button>
        </div>
      )}
    </div>
  );
}

export function toCsv(columns: { name: string }[], rows: unknown[][]): string {
  const esc = (v: unknown) => {
    if (v === null || v === undefined) return "";
    const s = typeof v === "object" ? JSON.stringify(v) : String(v);
    return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  return [columns.map((c) => esc(c.name)).join(","), ...rows.map((r) => r.map(esc).join(","))].join("\n");
}

export function downloadText(name: string, text: string, mime = "text/csv") {
  const url = URL.createObjectURL(new Blob([text], { type: mime }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

export function KeyValues({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="kv">
      {items.map(([k, v]) => (
        <div key={k}>
          <dt>{k}</dt>
          <dd>{v ?? "—"}</dd>
        </div>
      ))}
    </dl>
  );
}
