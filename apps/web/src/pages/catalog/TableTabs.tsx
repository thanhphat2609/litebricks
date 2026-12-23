import { api, ColumnInfo, QueryResult } from "../../api";
import ResultGrid from "../../components/ResultGrid";
import { Empty, ErrorBox, fmtTime, Spinner, useAsync } from "../../components/ui";

export function Columns({ cols }: { cols: ColumnInfo[] }) {
  return (
    <table className="plain">
      <thead>
        <tr>
          <th>#</th>
          <th>Column</th>
          <th>Type</th>
          <th>Nullable</th>
        </tr>
      </thead>
      <tbody>
        {cols.map((c) => (
          <tr key={c.name}>
            <td>{c.position + 1}</td>
            <td>{c.name}</td>
            <td>
              <code>{c.type}</code>
            </td>
            <td>{c.nullable ? "yes" : "no"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function Sample({ name }: { name: string }) {
  const r = useAsync(
    () => api.get<QueryResult>(`/api/2.1/unity-catalog/tables/${name}/preview`, { limit: 100 }),
    [name],
  );
  if (r.loading && !r.data) return <Spinner />;
  return (
    <>
      <ErrorBox error={r.error} />
      {r.data && <ResultGrid columns={r.data.columns} rows={r.data.rows} />}
      {r.data && !r.data.rows.length && <Empty>The table is empty.</Empty>}
    </>
  );
}

export function History({ name }: { name: string }) {
  const h = useAsync(
    () =>
      api.get<{
        history: { version: number; timestamp: string; operation: string; metrics: Record<string, unknown> | null }[];
      }>(`/api/2.1/unity-catalog/tables/${name}/history`),
    [name],
  );
  return (
    <>
      <ErrorBox error={h.error} />
      <table className="plain">
        <thead>
          <tr>
            <th>Version</th>
            <th>Time</th>
            <th>Operation</th>
            <th>Metrics</th>
          </tr>
        </thead>
        <tbody>
          {(h.data?.history ?? []).map((x) => (
            <tr key={x.version}>
              <td>{x.version}</td>
              <td>{fmtTime(x.timestamp)}</td>
              <td>{x.operation}</td>
              <td className="muted small">
                {x.metrics
                  ? Object.entries(x.metrics)
                      .slice(0, 4)
                      .map(([k, v]) => `${k}=${v}`)
                      .join(", ")
                  : ""}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="hint">
        Query an old version with <code>SELECT * FROM {name} VERSION AS OF 0</code>, or roll back with{" "}
        <code>RESTORE TABLE {name} TO VERSION AS OF 0</code>.
      </p>
    </>
  );
}
