import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, CatalogInfo, Me, SchemaInfo } from "../api";
import CatalogTree from "../components/CatalogTree";
import CodeEditor, { CodeEditorHandle } from "../components/CodeEditor";
import { Spinner } from "../components/ui";
import { errorLine } from "../components/errorLine";
import { known, learnTables } from "../suggestions";
import Icon from "../components/Icon";
import Results from "./sql/Results";
import TabBar from "./sql/TabBar";
import useRuns from "./sql/useRuns";
import useTabs from "./sql/useTabs";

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

export default function SqlEditorPage({ me }: { me: Me }) {
  const ctx = `lb_ctx:${me.name}`; // per user: two people may share a browser
  const [params, setParams] = useSearchParams();
  const { tabs, active, change, select, open, close } = useTabs(me.name, params.get("q"));
  const { runs, start, stop } = useRuns();
  const { id: tab, sql } = active;
  const run = runs[tab];
  const [catalog, setCatalog] = useState(LS.get(`${ctx}:catalog`, me.database));
  const [schema, setSchema] = useState(LS.get(`${ctx}:schema`, me.is_admin ? "default" : "raw"));
  const [catalogs, setCatalogs] = useState<CatalogInfo[]>([]);
  const [schemas, setSchemas] = useState<SchemaInfo[]>([]);
  const [limit, setLimit] = useState(1000);
  const [showTree, setShowTree] = useState(true);
  const handle = useRef<CodeEditorHandle | null>(null);
  const insert = useRef<((t: string) => void) | null>(null);

  useEffect(() => {
    known.results = [];
    learnTables(catalog || me.database);
  }, [catalog, me.database]);
  useEffect(() => {
    if (params.has("q")) setParams({}, { replace: true }); // it is in a tab now; a reload must not bring it back
  }, [params, setParams]);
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

  const runQuery = async () => {
    const text = (handle.current?.getSelection() || sql).trim();
    if (!text) return;
    const body = { statement: text, catalog: catalog || null, schema: schema || null, row_limit: limit };
    const r = await start(tab, sql, body);
    if (r?.session) {
      setCatalog(r.session.catalog ?? "");
      setSchema(r.session.schema ?? "");
    }
    if (r && r.statement_type !== "SELECT") learnTables(catalog || me.database); // it may have made a table
  };

  return (
    <div className="sql-page">
      <TabBar
        tabs={tabs}
        active={tab}
        running={(id) => !!runs[id]?.running}
        onSelect={select}
        onOpen={open}
        onClose={(id) => {
          stop(id);
          close(id);
        }}
        onRename={(id, name) => change(id, { name })}
      />
      <div className="toolbar">
        {run?.running ? (
          <button className="danger" onClick={() => stop(tab)} disabled={run.stopping}>
            <Spinner /> {run.stopping ? "Stopping…" : "Stop"}
          </button>
        ) : (
          <button className="primary" onClick={runQuery} title="Ctrl+Enter">
            <Icon name="play" size={13} /> Run
          </button>
        )}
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
                t.forEach((name) => known.tables.add(name));
              }}
            />
            <p className="hint pad">Click a name to insert it at the cursor.</p>
          </aside>
        )}
        <div className="sql-main">
          <div className="editor-box">
            <CodeEditor
              path={`query-${tab}.sql`}
              value={sql}
              onChange={(text) => change(tab, { sql: text })}
              language="sql"
              onRun={runQuery}
              errorLine={run?.error && run.text === sql ? errorLine(run.error, sql) : null}
              handleRef={handle}
              insertRef={insert}
            />
          </div>
          <Results run={run} />
        </div>
      </div>
    </div>
  );
}
