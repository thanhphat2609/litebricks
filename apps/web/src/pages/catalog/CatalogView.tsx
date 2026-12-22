import { useState } from "react";
import { api, CatalogInfo, SchemaInfo } from "../../api";
import { Selection } from "../../components/CatalogTree";
import Icon from "../../components/Icon";
import Permissions from "../../components/Permissions";
import { Confirm, errMsg, ErrorBox, fmtTime, KeyValues, Tabs, useAsync } from "../../components/ui";

export default function CatalogView({
  name,
  onSelect,
  onCreate,
  onDeleted,
}: {
  name: string;
  onSelect: (s: Selection) => void;
  onCreate: (k: "schema") => void;
  onDeleted: () => void;
}) {
  const [tab, setTab] = useState("Schemas");
  const info = useAsync(() => api.get<CatalogInfo>(`/api/2.1/unity-catalog/catalogs/${name}`), [name]);
  const schemas = useAsync(
    () => api.get<{ schemas: SchemaInfo[] }>("/api/2.1/unity-catalog/schemas", { catalog_name: name }),
    [name],
  );
  const [del, setDel] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const remove = async () => {
    try {
      await api.del(`/api/2.1/unity-catalog/catalogs/${name}`, { force: true });
      onDeleted();
    } catch (e) {
      setErr(errMsg(e));
      setDel(false);
    }
  };
  return (
    <div className="detail">
      <header className="detail-head">
        <h2>
          <Icon name="catalog" size={20} /> {name}
        </h2>
        <div className="row">
          <button onClick={() => onCreate("schema")}>Create schema</button>
          <button className="danger" onClick={() => setDel(true)}>
            Delete
          </button>
        </div>
      </header>
      <ErrorBox error={info.error ?? err} />
      <Tabs tabs={["Schemas", "Overview", "Permissions"]} active={tab} onChange={setTab} />
      {tab === "Overview" && info.data && (
        <KeyValues
          items={[
            ["Owner", info.data.owner],
            ["Comment", info.data.comment],
            ["Created", fmtTime(info.data.created_at)],
            ["Updated", fmtTime(info.data.updated_at)],
          ]}
        />
      )}
      {tab === "Schemas" && (
        <table className="plain">
          <thead>
            <tr>
              <th>Schema</th>
              <th>Owner</th>
              <th>Comment</th>
            </tr>
          </thead>
          <tbody>
            {(schemas.data?.schemas ?? []).map((s) => (
              <tr key={s.full_name} className="click" onClick={() => onSelect({ kind: "schema", name: s.full_name })}>
                <td>{s.name}</td>
                <td>{s.owner}</td>
                <td>{s.comment}</td>
              </tr>
            ))}
            {schemas.data && !schemas.data.schemas.length && (
              <tr>
                <td colSpan={3} className="muted">
                  No schemas yet.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      )}
      {tab === "Permissions" && <Permissions type="catalog" name={name} />}
      {del && (
        <Confirm
          danger
          title="Delete catalog"
          message={`Delete catalog "${name}" and everything inside it (tables, volumes, data)? This cannot be undone.`}
          onYes={remove}
          onNo={() => setDel(false)}
        />
      )}
    </div>
  );
}
