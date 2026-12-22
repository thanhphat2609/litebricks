import { useNavigate } from "react-router-dom";
import { api, HistoryRow } from "../api";
import Icon from "../components/Icon";
import { Badge, ErrorBox, Spinner, Time, useAsync } from "../components/ui";

export default function HistoryPage() {
  const nav = useNavigate();
  const h = useAsync(() => api.get<{ queries: HistoryRow[] }>("/api/2.0/sql/history", { limit: 200 }), []);
  return (
    <div className="page">
      <header className="page-head">
        <h1>Query history</h1>
        <button onClick={h.reload}>
          <Icon name="refresh" size={15} /> Refresh
        </button>
      </header>
      <ErrorBox error={h.error} />
      {h.loading && !h.data && <Spinner />}
      {h.data && (
        <table className="plain">
          <thead>
            <tr>
              <th>Status</th>
              <th>Statement</th>
              <th>User</th>
              <th>Rows</th>
              <th>Duration</th>
              <th>Started</th>
            </tr>
          </thead>
          <tbody>
            {h.data.queries.map((q) => (
              <tr
                key={q.id}
                className="click"
                onClick={() => nav(`/sql?q=${encodeURIComponent(q.statement)}`)}
                title="Open in SQL editor"
              >
                <td>
                  <Badge status={q.status} />
                </td>
                <td className="stmt">
                  <code>{q.statement.length > 140 ? q.statement.slice(0, 140) + "…" : q.statement}</code>
                  {q.error && <div className="err-line">{q.error}</div>}
                </td>
                <td>{q.principal}</td>
                <td>{q.row_count ?? "—"}</td>
                <td className="nowrap">{q.duration_ms != null ? `${q.duration_ms} ms` : "—"}</td>
                <td>{<Time at={q.started_at} />}</td>
              </tr>
            ))}
            {!h.data.queries.length && (
              <tr>
                <td colSpan={6} className="muted">
                  No queries yet.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      )}
    </div>
  );
}
