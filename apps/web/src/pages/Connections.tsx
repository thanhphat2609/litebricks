import { useState } from "react";
import { api } from "../api";
import Icon from "../components/Icon";
import { Empty, ErrorBox, Spinner, useAsync } from "../components/ui";
import ConnectionForm from "./connections/ConnectionForm";
import ConnectionView from "./connections/ConnectionView";
import { Conn, TypeInfo } from "./connections/types";

export default function ConnectionsPage({ isAdmin }: { isAdmin: boolean }) {
  const list = useAsync(() => api.get<{ connections: Conn[] }>("/api/2.1/unity-catalog/connections"), []);
  const types = useAsync(() => api.get<{ types: TypeInfo[] }>("/api/2.1/unity-catalog/connection-types"), []);
  const [selected, setSelected] = useState<string | null>(null);
  const [form, setForm] = useState<null | "new" | Conn>(null);
  const conn = list.data?.connections.find((c) => c.name === selected) ?? list.data?.connections[0] ?? null;

  return (
    <div className="split">
      <aside className="pane tree-pane">
        <div className="pane-head">
          <strong>Connections</strong>
          <button className="icon-btn" title="Create connection" onClick={() => setForm("new")}>
            <Icon name="plus" size={16} />
          </button>
        </div>
        {list.loading && !list.data && <Spinner />}
        <div className="tree">
          {(list.data?.connections ?? []).map((c) => (
            <div key={c.name} className={`node leaf ${conn?.name === c.name ? "sel" : ""}`}>
              <span className="label" onClick={() => setSelected(c.name)}>
                <Icon name="connection" size={16} /> {c.name} <small>{c.connection_type}</small>
              </span>
            </div>
          ))}
          {list.data && !list.data.connections.length && (
            <div className="node leaf muted">No connections you can use</div>
          )}
        </div>
        <p className="hint pad">
          A connection stores how to reach an external database. The password is encrypted and never shown again.
        </p>
      </aside>
      <section className="pane main-pane">
        <ErrorBox error={list.error} />
        {list.data && !conn && (
          <Empty>Create a connection to read from MySQL, SQL Server, PostgreSQL or SQLite in your jobs.</Empty>
        )}
        {conn && (
          <ConnectionView
            key={conn.name}
            conn={conn}
            onEdit={() => setForm(conn)}
            onDeleted={() => {
              setSelected(null);
              list.reload();
            }}
          />
        )}
      </section>
      {form && types.data && (
        <ConnectionForm
          types={types.data.types}
          isAdmin={isAdmin}
          existing={form === "new" ? null : form}
          onClose={() => setForm(null)}
          onSaved={(n) => {
            setForm(null);
            setSelected(n);
            list.reload();
          }}
        />
      )}
    </div>
  );
}
