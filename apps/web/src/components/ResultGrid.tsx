import { ReactNode, useMemo, useState } from "react";
import Icon from "./Icon";

const show = (v: unknown): ReactNode => {
  if (v === null || v === undefined) return <span className="null">NULL</span>;
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
};
const plain = (v: unknown) =>
  v === null || v === undefined ? "" : typeof v === "object" ? JSON.stringify(v) : String(v);

const isNumeric = (type?: string) =>
  /^(u?(tiny|small|big|huge)?int(eger|\d+)?|long|short|byte|decimal|numeric|double|float\d*|real)\s*(\(.*\))?$/i.test(
    type ?? "",
  );

function table(columns: { name: string }[], rows: unknown[][], separator: string): string {
  const esc = (v: unknown) => {
    const s = plain(v);
    return s.includes(separator) || /["\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  return [columns.map((c) => c.name), ...rows].map((r) => r.map(esc).join(separator)).join("\n");
}

function download(name: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

/** Browsers give the clipboard only to https pages and localhost; the old way works everywhere. */
async function copy(text: string) {
  if (navigator.clipboard) return navigator.clipboard.writeText(text);
  const box = document.createElement("textarea");
  box.value = text;
  document.body.append(box);
  box.select();
  document.execCommand("copy");
  box.remove();
}

function compare(a: unknown, b: unknown, numeric: boolean): number {
  if (numeric) return Number(a) - Number(b);
  return plain(a).localeCompare(plain(b), undefined, { numeric: true });
}

interface Props {
  columns: { name: string; type?: string }[];
  rows: unknown[][];
  maxRows?: number;
  truncated?: boolean; // the query found more rows than these
  fileName?: string;
}

/** A result: search in it, sort it by a column, copy or download it. All of this works on the rows that are here. */
export default function ResultGrid({ columns, rows, maxRows = 1000, truncated, fileName = "result" }: Props) {
  const [all, setAll] = useState(false);
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<{ column: number; down: boolean } | null>(null);
  const [copied, setCopied] = useState(false);
  const numeric = useMemo(() => columns.map((c) => isNumeric(c.type)), [columns]);
  const found = useMemo(() => {
    const words = search.trim().toLowerCase();
    let list = rows.map((row, i) => ({ row, no: i + 1 }));
    if (words) list = list.filter(({ row }) => row.some((v) => plain(v).toLowerCase().includes(words)));
    if (!sort) return list;
    const { column, down } = sort;
    return [...list].sort((x, y) => {
      const [a, b] = [x.row[column], y.row[column]];
      if (a == null || b == null) return Number(a == null) - Number(b == null); // empty values last, both ways
      return compare(a, b, numeric[column]) * (down ? -1 : 1);
    });
  }, [rows, search, sort, numeric]);
  if (!columns.length) return null;
  const shown = all ? found : found.slice(0, maxRows);
  // a click sorts up, the next one down, the third one puts the order of the query back
  const sortBy = (column: number) =>
    setSort((s) => (s?.column !== column ? { column, down: false } : s.down ? null : { column, down: true }));
  const count = search ? `${found.length.toLocaleString()} of ${rows.length.toLocaleString()}` : null;
  return (
    <div className="result-grid">
      <div className="grid-bar">
        <span className="muted small">
          {count ?? rows.length.toLocaleString()} row{rows.length === 1 ? "" : "s"}
          {truncated ? "; there are more, not loaded" : ""}
        </span>
        <span className="grow" />
        <input
          type="search"
          aria-label="Search in the result"
          placeholder="Search"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <button
          onClick={async () => {
            await copy(
              table(
                columns,
                found.map((f) => f.row),
                "\t",
              ),
            );
            setCopied(true);
            setTimeout(() => setCopied(false), 1500);
          }}
          title="Copy these rows, ready for a spreadsheet"
        >
          {copied ? "Copied" : "Copy"}
        </button>
        <button
          onClick={() =>
            download(
              `${fileName}.csv`,
              table(
                columns,
                found.map((f) => f.row),
                ",",
              ),
            )
          }
          title="Download these rows"
        >
          <Icon name="download" size={14} /> CSV
        </button>
      </div>
      <div className="grid-wrap">
        <table className="grid">
          <thead>
            <tr>
              <th className="rownum">#</th>
              {columns.map((c, i) => {
                const mine = sort?.column === i ? sort : null;
                return (
                  <th
                    key={i}
                    className={numeric[i] ? "num" : ""}
                    aria-sort={mine ? (mine.down ? "descending" : "ascending") : "none"}
                  >
                    <button className="sort" onClick={() => sortBy(i)} title={`Sort by ${c.name}`}>
                      {c.name}
                      {mine && <Icon name="arrowUp" size={12} className={mine.down ? "flip" : ""} />}
                    </button>
                    <small>{c.type}</small>
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {shown.map(({ row, no }) => (
              <tr key={no}>
                <td className="rownum">{no}</td>
                {row.map((v, j) => (
                  <td key={j} className={numeric[j] || typeof v === "number" ? "num" : ""}>
                    {show(v)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        {!all && found.length > maxRows && (
          <div className="grid-more">
            Showing first {maxRows.toLocaleString()} of {found.length.toLocaleString()} rows.{" "}
            <button className="link" onClick={() => setAll(true)}>
              Show all
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
