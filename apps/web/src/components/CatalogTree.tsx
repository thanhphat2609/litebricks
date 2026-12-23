import { useCallback, useEffect, useState } from "react";
import { api, CatalogInfo, SchemaInfo, TableInfo, VolumeInfo } from "../api";
import { errMsg } from "./ui";
import Icon from "../components/Icon";

export type Selection =
  | { kind: "catalog"; name: string }
  | { kind: "schema"; name: string }
  | { kind: "table"; name: string; tableType: string }
  | { kind: "volume"; name: string };

interface Props {
  selected?: Selection | null;
  onSelect: (s: Selection) => void;
  refreshKey?: number;
  mine?: string;
  onTables?: (names: string[]) => void;
}

interface Children {
  schemas?: SchemaInfo[];
  tables?: TableInfo[];
  volumes?: VolumeInfo[];
}

const sel = (a: Selection | null | undefined, k: string, n: string) => !!a && a.kind === k && a.name === n;

/** Lazy-loading catalog -> schema -> table/volume tree. */
export default function CatalogTree({ selected, onSelect, refreshKey = 0, mine, onTables }: Props) {
  const [catalogs, setCatalogs] = useState<CatalogInfo[]>([]);
  const [open, setOpen] = useState<Record<string, boolean>>(mine ? { [mine]: true } : {});
  const [kids, setKids] = useState<Record<string, Children>>({});
  const [error, setError] = useState<string | null>(null);

  const loadCatalogs = useCallback(() => {
    api
      .get<{ catalogs: CatalogInfo[] }>("/api/2.1/unity-catalog/catalogs")
      .then((r) => {
        setCatalogs(r.catalogs);
        setError(null);
      })
      .catch((e) => setError(errMsg(e)));
  }, []);

  const loadChildren = useCallback((key: string, kind: "catalog" | "schema") => {
    const done = (patch: Children) => setKids((k) => ({ ...k, [key]: { ...k[key], ...patch } }));
    if (kind === "catalog") {
      api
        .get<{ schemas: SchemaInfo[] }>("/api/2.1/unity-catalog/schemas", { catalog_name: key })
        .then((r) => done({ schemas: r.schemas }))
        .catch((e) => setError(errMsg(e)));
    } else {
      const [c, s] = key.split(".");
      Promise.all([
        api.get<{ tables: TableInfo[] }>("/api/2.1/unity-catalog/tables", { catalog_name: c, schema_name: s }),
        api.get<{ volumes: VolumeInfo[] }>("/api/2.1/unity-catalog/volumes", { catalog_name: c, schema_name: s }),
      ])
        .then(([t, v]) => done({ tables: t.tables, volumes: v.volumes }))
        .catch((e) => setError(errMsg(e)));
    }
  }, []);

  useEffect(() => {
    loadCatalogs();
    // refresh everything that is expanded
    Object.entries(open).forEach(([k, v]) => v && loadChildren(k, k.includes(".") ? "schema" : "catalog"));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refreshKey]);

  useEffect(() => {
    onTables?.(Object.values(kids).flatMap((k) => (k.tables ?? []).map((t) => t.full_name)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kids]);

  const toggle = (key: string, kind: "catalog" | "schema") => {
    const next = !open[key];
    setOpen((o) => ({ ...o, [key]: next }));
    if (next) loadChildren(key, kind);
  };

  return (
    <div className="tree" role="tree">
      {error && <div className="error-box">{error}</div>}
      {[...catalogs]
        .sort((a, b) => Number(b.name === mine) - Number(a.name === mine))
        .map((c, i) => (
          <div key={c.name}>
            {mine && i === 0 && c.name === mine && <div className="tree-title">My data</div>}
            {mine && i === (catalogs.some((x) => x.name === mine) ? 1 : 0) && c.name !== mine && (
              <div className="tree-title">Shared with me</div>
            )}
            <div
              className={`node ${sel(selected, "catalog", c.name) ? "sel" : ""}`}
              role="treeitem"
              aria-expanded={!!open[c.name]}
            >
              <button className="chev" onClick={() => toggle(c.name, "catalog")} aria-label="expand">
                <Icon name={open[c.name] ? "chevronDown" : "chevronRight"} size={14} />
              </button>
              <button className="label" onClick={() => onSelect({ kind: "catalog", name: c.name })}>
                <Icon name="catalog" size={16} /> {c.name}
              </button>
            </div>
            {open[c.name] &&
              (kids[c.name]?.schemas ?? []).map((s) => (
                <div key={s.full_name} className="indent">
                  <div
                    className={`node ${sel(selected, "schema", s.full_name) ? "sel" : ""}`}
                    role="treeitem"
                    aria-expanded={!!open[s.full_name]}
                  >
                    <button className="chev" onClick={() => toggle(s.full_name, "schema")} aria-label="expand">
                      <Icon name={open[s.full_name] ? "chevronDown" : "chevronRight"} size={14} />
                    </button>
                    <button className="label" onClick={() => onSelect({ kind: "schema", name: s.full_name })}>
                      <Icon name="schema" size={16} /> {s.name}
                    </button>
                  </div>
                  {open[s.full_name] && (
                    <div className="indent">
                      {(kids[s.full_name]?.tables ?? []).map((t) => (
                        <div
                          key={t.full_name}
                          className={`node leaf ${sel(selected, "table", t.full_name) ? "sel" : ""}`}
                          role="treeitem"
                        >
                          <button
                            className="label"
                            onClick={() => onSelect({ kind: "table", name: t.full_name, tableType: t.table_type })}
                          >
                            <Icon name={t.table_type === "VIEW" ? "view" : "table"} size={16} /> {t.name}
                          </button>
                        </div>
                      ))}
                      {(kids[s.full_name]?.volumes ?? []).map((v) => (
                        <div
                          key={v.full_name}
                          className={`node leaf ${sel(selected, "volume", v.full_name) ? "sel" : ""}`}
                          role="treeitem"
                        >
                          <button className="label" onClick={() => onSelect({ kind: "volume", name: v.full_name })}>
                            <Icon name="volume" size={16} /> {v.name}
                          </button>
                        </div>
                      ))}
                      {kids[s.full_name] && !kids[s.full_name].tables?.length && !kids[s.full_name].volumes?.length && (
                        <div className="node leaf muted">empty</div>
                      )}
                    </div>
                  )}
                </div>
              ))}
            {open[c.name] && kids[c.name]?.schemas?.length === 0 && (
              <div className="indent node leaf muted">no schemas</div>
            )}
          </div>
        ))}
      {!catalogs.length && !error && <div className="node leaf muted">No catalogs visible to you</div>}
    </div>
  );
}
