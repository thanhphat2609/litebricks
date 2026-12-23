import { useState } from "react";
import { QueryResult } from "../../api";
import Icon from "../../components/Icon";
import ResultGrid from "../../components/ResultGrid";
import { ErrorBox, Spinner } from "../../components/ui";
import { Run } from "./useRuns";

const label = (r: QueryResult, i: number) => `${i + 1} ${r.statement_type}`;

function Result({ result, old }: { result: QueryResult; old: boolean }) {
  return (
    <>
      <div className="result-bar">
        <span className="ok-text">
          <Icon name="check" size={14} /> {result.statement_type}
        </span>
        {result.rows_affected != null && <span>{result.rows_affected.toLocaleString()} rows affected</span>}
        <span>{result.duration_ms} ms</span>
        {old && <span>result of the run before</span>}
      </div>
      {result.message && <div className="message">{result.message}</div>}
      <ResultGrid columns={result.columns} rows={result.rows} truncated={result.truncated} />
    </>
  );
}

/** Below the editor: the result of every statement, the error, or what to do first. */
export default function Results({ run }: { run?: Run }) {
  const all = run?.result ? [...run.result.earlier, run.result] : [];
  // the last statement first; the choice belongs to one run
  const [chosen, setChosen] = useState<{ id: string; no: number } | null>(null);
  const last = run?.result;
  const no = chosen && last && chosen.id === last.query_id ? chosen.no : all.length - 1;
  return (
    <div className="result-box">
      <ErrorBox error={run?.error ?? null} />
      {run?.running && !last && (
        <div className="empty">
          <Spinner /> Running query…
        </div>
      )}
      {!run && (
        <div className="empty">
          Run a query to see results here. Try <code>SHOW CATALOGS</code> or <code>SHOW TABLES IN main.default</code>.
        </div>
      )}
      {all.length > 1 && (
        <div className="result-tabs" role="tablist" aria-label="Results">
          {all.map((r, i) => (
            <button
              key={i}
              role="tab"
              aria-selected={i === no}
              className={i === no ? "active" : ""}
              onClick={() => setChosen({ id: last!.query_id, no: i })}
            >
              {label(r, i)}
            </button>
          ))}
        </div>
      )}
      {last && <Result key={`${last.query_id}-${no}`} result={all[no]} old={!!run?.running} />}
    </div>
  );
}
