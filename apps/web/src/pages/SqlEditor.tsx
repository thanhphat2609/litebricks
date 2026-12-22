import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, CatalogInfo, Me, QueryResult, SchemaInfo } from "../api";
import CatalogTree from "../components/CatalogTree";
import CodeEditor, { CodeEditorHandle } from "../components/CodeEditor";
import { DataGrid, downloadText, errMsg, ErrorBox, Spinner, toCsv } from "../components/ui";
import { sqlSuggestions } from "../monaco-setup";
import Icon from "../components/Icon";

const LS = {
  get: (k: string, d: string) => {
    try {
      return localStorage.getItem(k) ?? d;
    } catch {
      return d;
    }
  },
  set: (k: string, v: string) => {
    try {
      localStorage.setItem(k, v);
    } catch {
      /* ignore */
    }
  },
};

const SAMPLE = `-- Ctrl+Enter runs the selection (or the whole editor)
SELECT 'hello lakehouse' AS greeting, 42 AS answer;`;

export default function SqlEditorPage({ me }: { me: Me }) {
  const ctx = `lb_ctx:${me.name}`; // per user: two people may share a browser
  const [params] = useSearchParams();
  const [sql, setSql] = useState(() => params.get("q") ?? LS.get("lb_sql", SAMPLE));
  const [catalog, setCatalog] = useState(LS.get(`${ctx}:catalog`, me.database));
  const [schema, setSchema] = useState(LS.get(`${ctx}:schema`, me.is_admin ? "default" : "raw"));
  const [catalogs, setCatalogs] = useState<CatalogInfo[]>([]);
  const [schemas, setSchemas] = useState<SchemaInfo[]>([]);
  const [limit, setLimit] = useState(1000);
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<QueryResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showTree, setShowTree] = useState(true);
  const handle = useRef<CodeEditorHandle | null>(null);
  const insert = useRef<((t: string) => void) | null>(null);
  const runId = useRef(0);

  useEffect(() => {
    LS.set("lb_sql", sql);
  }, [sql]);
  useEffect(() => {
    LS.set(`${ctx}:catalog`, catalog);
    LS.set(`${ctx}:schema`, schema);
  }, [ctx, catalog, schema]);
  useEffect(() => {
    api
      .get<{ catalogs: CatalogInfo[] }>("/api/2.1/unity-catalog/catalogs")
      .then((r) => setCatalogs(r.catalogs))
      .catch(() => setCatalogs([]));
  }, []);
  useEffect(() => {
    if (!catalog) {
      setSchemas([]);
      return;
    }
    api
      .get<{ schemas: SchemaInfo[] }>("/api/2.1/unity-catalog/schemas", { catalog_name: catalog })
      .then((r) => setSchemas(r.schemas))
      .catch(() => setSchemas([]));
  }, [catalog]);

  const run = async () => {
    const text = (handle.current?.getSelection() || sql).trim();
    if (!text) return;
    const id = ++runId.current;
    setRunning(true);
    setError(null);
    try {
      const r = await api.post<QueryResult>("/api/2.0/sql/statements", {
        statement: text,
        catalog: catalog || null,
        schema: schema || null,
        row_limit: limit,
      });
      if (id !== runId.current) return;
      setResult(r);
      if (r.session) {
        setCatalog(r.session.catalog ?? "");
        setSchema(r.session.schema ?? "");
      }
    } catch (e) {
      if (id === runId.current) {
        setError(errMsg(e));
        setResult(null);
      }
    } finally {
      if (id === runId.current) setRunning(false);
    }
  };

  return (
    <div className="sql-page">
      <div className="toolbar">
        <button className="primary" onClick={run} disabled={running} title="Ctrl+Enter">
          {running ? (
            <>
              <Spinner /> Running…
            </>
          ) : (
            <>
              <Icon name="play" size={13} /> Run
            </>
          )}
        </button>
        <label className="inline">
          Catalog
          <select
            value={catalog}
            onChange={(e) => {
              setCatalog(e.target.value);
              setSchema("");
            }}
          >
            <option value="">(none)</option>
            {catalogs.map((c) => (
              <option key={c.name}>{c.name}</option>
            ))}
          </select>
        </label>
        <label className="inline">
          Schema
          <select value={schema} onChange={(e) => setSchema(e.target.value)}>
            <option value="">(none)</option>
            {schemas.map((s) => (
              <option key={s.name} value={s.name}>
                {s.name}
              </option>
            ))}
          </select>
        </label>
        <label className="inline">
          Limit
          <select value={limit} onChange={(e) => setLimit(Number(e.target.value))}>
            {[100, 1000, 10000].map((n) => (
              <option key={n} value={n}>
                {n.toLocaleString()}
              </option>
            ))}
          </select>
        </label>
        <span className="grow" />
        <button onClick={() => setShowTree((v) => !v)}>{showTree ? "Hide" : "Show"} schema browser</button>
      </div>
      <div className="sql-body">
        {showTree && (
          <aside className="pane tree-pane slim">
            <div className="pane-head">
              <strong>Browse</strong>
            </div>
            <CatalogTree
              mine={me.is_admin ? undefined : me.database}
              onSelect={(s) =>
                (s.kind === "table" || s.kind === "schema" || s.kind === "catalog") && insert.current?.(s.name)
              }
              onTables={(t) => {
                sqlSuggestions.tables = t;
              }}
            />
            <p className="hint pad">Click a name to insert it at the cursor.</p>
          </aside>
        )}
        <div className="sql-main">
          <div className="editor-box">
            <CodeEditor
              value={sql}
              onChange={setSql}
              language="sql"
              onRun={run}
              handleRef={handle}
              insertRef={insert}
            />
          </div>
          <div className="result-box">
            <ErrorBox error={error} />
            {running && !result && (
              <div className="empty">
                <Spinner /> Running query…
              </div>
            )}
            {!result && !error && !running && (
              <div className="empty">
                Run a query to see results here. Try <code>SHOW CATALOGS</code> or{" "}
                <code>SHOW TABLES IN main.default</code>.
              </div>
            )}
            {result && (
              <>
                <div className="result-bar">
                  <span className="ok-text">
                    <Icon name="check" size={14} /> {result.statement_type}
                  </span>
                  <span>
                    {result.row_count.toLocaleString()} row{result.row_count === 1 ? "" : "s"}
                    {result.truncated ? " (truncated — raise the limit)" : ""}
                  </span>
                  {result.rows_affected != null && <span>{result.rows_affected.toLocaleString()} affected</span>}
                  <span>{result.duration_ms} ms</span>
                  <span className="grow" />
                  {result.columns.length > 0 && (
                    <button onClick={() => downloadText("result.csv", toCsv(result.columns, result.rows))}>
                      Download CSV
                    </button>
                  )}
                </div>
                {result.message && <div className="message">{result.message}</div>}
                <DataGrid columns={result.columns} rows={result.rows} />
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
