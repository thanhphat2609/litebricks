import Icon from "../../components/Icon";
import { DataGrid, downloadText, ErrorBox, Spinner, toCsv } from "../../components/ui";
import { Run } from "./useRuns";

/** Below the editor: the result of the query, its error, or what to do first. */
export default function Results({ run }: { run?: Run }) {
  const result = run?.result;
  return (
    <div className="result-box">
      <ErrorBox error={run?.error ?? null} />
      {run?.running && !result && (
        <div className="empty">
          <Spinner /> Running query…
        </div>
      )}
      {!run && (
        <div className="empty">
          Run a query to see results here. Try <code>SHOW CATALOGS</code> or <code>SHOW TABLES IN main.default</code>.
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
            {run.running && <span>result of the run before</span>}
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
  );
}
