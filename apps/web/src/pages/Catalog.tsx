import { useState } from "react";
import { Me } from "../api";
import CatalogTree, { Selection } from "../components/CatalogTree";
import Icon from "../components/Icon";
import { Empty } from "../components/ui";
import CatalogView from "./catalog/CatalogView";
import CreateDialog from "./catalog/CreateDialog";
import SchemaView from "./catalog/SchemaView";
import TableView from "./catalog/TableView";
import VolumeView from "./catalog/VolumeView";

export default function CatalogPage({ me }: { me: Me }) {
  const isAdmin = me.is_admin;
  const [sel, setSel] = useState<Selection | null>(isAdmin ? null : { kind: "catalog", name: me.database });
  const [refresh, setRefresh] = useState(0);
  const [create, setCreate] = useState<null | { kind: "catalog" | "schema" | "volume"; parent?: string }>(null);
  const bump = () => setRefresh((n) => n + 1);

  return (
    <div className="split">
      <aside className="pane tree-pane">
        <div className="pane-head">
          <strong>Catalog</strong>
          <span>
            <button className="icon-btn" title="Refresh" onClick={bump}>
              <Icon name="refresh" size={16} />
            </button>
            {isAdmin && (
              <button className="icon-btn" title="Create catalog" onClick={() => setCreate({ kind: "catalog" })}>
                <Icon name="plus" size={16} />
              </button>
            )}
          </span>
        </div>
        <CatalogTree selected={sel} onSelect={setSel} refreshKey={refresh} mine={isAdmin ? undefined : me.database} />
      </aside>
      <section className="pane main-pane">
        {!sel && <Empty>Select a catalog, schema, table or volume to see its details.</Empty>}
        {sel?.kind === "catalog" && (
          <CatalogView
            key={sel.name}
            name={sel.name}
            onSelect={setSel}
            onCreate={(k) => setCreate({ kind: k, parent: sel.name })}
            onDeleted={() => {
              setSel(null);
              bump();
            }}
          />
        )}
        {sel?.kind === "schema" && (
          <SchemaView
            key={sel.name}
            name={sel.name}
            onSelect={setSel}
            onCreate={(k) => setCreate({ kind: k, parent: sel.name })}
            onDeleted={() => {
              setSel(null);
              bump();
            }}
          />
        )}
        {sel?.kind === "table" && (
          <TableView
            key={sel.name}
            name={sel.name}
            onSelect={setSel}
            onDeleted={() => {
              setSel(null);
              bump();
            }}
          />
        )}
        {sel?.kind === "volume" && (
          <VolumeView
            key={sel.name}
            name={sel.name}
            onDeleted={() => {
              setSel(null);
              bump();
            }}
          />
        )}
      </section>
      {create && (
        <CreateDialog
          {...create}
          onClose={() => setCreate(null)}
          onDone={(s) => {
            setCreate(null);
            bump();
            s && setSel(s);
          }}
        />
      )}
    </div>
  );
}
