import { useState } from "react";
import { api, SchemaInfo, TableInfo, VolumeInfo } from "../../api";
import { Selection } from "../../components/CatalogTree";
import Icon from "../../components/Icon";
import Permissions from "../../components/Permissions";
import { Badge, Confirm, errMsg, ErrorBox, fmtTime, KeyValues, Tabs, useAsync } from "../../components/ui";

export default function SchemaView({
  name,
  onSelect,
  onCreate,
  onDeleted,
}: {
  name: string;
  onSelect: (s: Selection) => void;
  onCreate: (k: "volume") => void;
  onDeleted: () => void;
}) {
  const [c, s] = name.split(".");
  const [tab, setTab] = useState("Tables");
  const info = useAsync(() => api.get<SchemaInfo>(`/api/2.1/unity-catalog/schemas/${name}`), [name]);
  const tables = useAsync(
    () => api.get<{ tables: TableInfo[] }>("/api/2.1/unity-catalog/tables", { catalog_name: c, schema_name: s }),
    [name],
  );
  const vols = useAsync(
    () => api.get<{ volumes: VolumeInfo[] }>("/api/2.1/unity-catalog/volumes", { catalog_name: c, schema_name: s }),
    [name],
  );
  const [del, setDel] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const remove = async () => {
    try {
      await api.del(`/api/2.1/unity-catalog/schemas/${name}`, { force: true });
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
          <Icon name="schema" size={20} /> {name}
        </h2>
        <div className="row">
          <button onClick={() => onCreate("volume")}>Create volume</button>
          <button className="danger" onClick={() => setDel(true)}>
            Delete
          </button>
        </div>
      </header>
      <ErrorBox error={info.error ?? err} />
      {info.data && (
        <KeyValues
          items={[
            ["Owner", info.data.owner],
            ["Comment", info.data.comment],
            ["Created", fmtTime(info.data.created_at)],
          ]}
        />
      )}
      <Tabs tabs={["Tables", "Volumes", "Permissions"]} active={tab} onChange={setTab} />
      {tab === "Tables" && (
        <table className="plain">
          <thead>
            <tr>
              <th>Name</th>
              <th>Type</th>
              <th>Owner</th>
              <th>Updated</th>
            </tr>
          </thead>
          <tbody>
            {(tables.data?.tables ?? []).map((t) => (
              <tr
                key={t.full_name}
                className="click"
                onClick={() => onSelect({ kind: "table", name: t.full_name, tableType: t.table_type })}
              >
                <td>{t.name}</td>
                <td>
                  <Badge status={t.table_type} />
                </td>
                <td>{t.owner}</td>
                <td>{fmtTime(t.updated_at)}</td>
              </tr>
            ))}
            {tables.data && !tables.data.tables.length && (
              <tr>
                <td colSpan={4} className="muted">
                  No tables. Create one in the SQL editor: <code>CREATE TABLE {name}.my_table AS SELECT …</code>
                </td>
              </tr>
            )}
          </tbody>
        </table>
      )}
      {tab === "Volumes" && (
        <table className="plain">
          <thead>
            <tr>
              <th>Name</th>
              <th>Type</th>
              <th>Owner</th>
            </tr>
          </thead>
          <tbody>
            {(vols.data?.volumes ?? []).map((v) => (
              <tr key={v.full_name} className="click" onClick={() => onSelect({ kind: "volume", name: v.full_name })}>
                <td>{v.name}</td>
                <td>
                  <Badge status={v.volume_type} />
                </td>
                <td>{v.owner}</td>
              </tr>
            ))}
            {vols.data && !vols.data.volumes.length && (
              <tr>
                <td colSpan={3} className="muted">
                  No volumes.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      )}
      {tab === "Permissions" && <Permissions type="schema" name={name} />}
      {del && (
        <Confirm
          danger
          title="Delete schema"
          message={`Delete schema "${name}" and all its tables and volumes? This cannot be undone.`}
          onYes={remove}
          onNo={() => setDel(false)}
        />
      )}
    </div>
  );
}
