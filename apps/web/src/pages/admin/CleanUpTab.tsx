import { useEffect, useState } from "react";
import { api } from "../../api";
import { refreshAttention } from "../../attention";
import { Confirm, errMsg, ErrorBox, Spinner, Time, useAsync } from "../../components/ui";

interface Request {
  id: string;
  found_at: string;
  status: "WAITING" | "LATER" | "RUNNING" | "DONE" | "FAILED";
  found: {
    days: number;
    runs: number;
    queries: number;
    tables: { name: string; owner: string; files: number }[];
  };
  approved_by: string | null;
  result: { runs: number; queries: number; files: number; problems: string[] } | null;
}
interface State {
  request: Request | null;
  keep_days: number;
  choices: number[];
  keep_runs: number;
}
const URL = "/api/2.0/cleanup";
const many = (n: number, one: string, more = `${one}s`) => `${n.toLocaleString()} ${n === 1 ? one : more}`;

function Result({ r }: { r: Request }) {
  if (!r.result) return null;
  const { runs, queries, files, problems } = r.result;
  return (
    <>
      <p className={problems.length ? "" : "ok-text"}>
        Deleted: {many(runs, "run")}, {many(queries, "query", "queries")} from the history, {many(files, "old file")} of
        tables. Approved by {r.approved_by}.
      </p>
      {problems.length > 0 && <ErrorBox error={problems.join("\n")} />}
    </>
  );
}

/** What was found, with a tick for each part. Nothing is ticked at first: the admin chooses. */
function Choose({ r, keepRuns, act }: { r: Request; keepRuns: number; act: (url: string, body?: unknown) => void }) {
  const { runs, queries, tables, days } = r.found;
  const [pick, setPick] = useState({ runs: false, queries: false, tables: [] as string[] });
  const [sure, setSure] = useState(false);
  if (!runs && !queries && !tables.length) return <p>Nothing old was found. There is nothing to delete.</p>;
  const files = tables.filter((t) => pick.tables.includes(t.name)).reduce((n, t) => n + t.files, 0);
  const chosen = [
    pick.runs && many(runs, "old run"),
    pick.queries && many(queries, "old query", "old queries"),
    files > 0 && `${many(files, "old file")} of ${many(pick.tables.length, "table")}`,
  ].filter(Boolean);
  const all = pick.tables.length === tables.length;
  const tick = (name: string) =>
    setPick((p) => ({
      ...p,
      tables: p.tables.includes(name) ? p.tables.filter((t) => t !== name) : [...p.tables, name],
    }));
  return (
    <div className="clean-up">
      <p>Tick what may go. Nothing is deleted before you approve it.</p>
      {runs > 0 && (
        <label className="check">
          <input type="checkbox" checked={pick.runs} onChange={() => setPick({ ...pick, runs: !pick.runs })} />
          <span>
            <strong>{many(runs, "run")}</strong> older than {days} days, with their logs. The newest {keepRuns} of each
            job stay.
          </span>
        </label>
      )}
      {queries > 0 && (
        <label className="check">
          <input type="checkbox" checked={pick.queries} onChange={() => setPick({ ...pick, queries: !pick.queries })} />
          <span>
            <strong>{many(queries, "query", "queries")}</strong> older than {days} days in the query history
          </span>
        </label>
      )}
      {tables.length > 0 && (
        <>
          <label className="check">
            <input
              type="checkbox"
              checked={all}
              onChange={() => setPick({ ...pick, tables: all ? [] : tables.map((t) => t.name) })}
            />
            <span>
              <strong>Old files of {many(tables.length, "table")}</strong>. The data of today stays; a table can no
              longer be read or restored as it was more than 7 days ago.
            </span>
          </label>
          <div className="clean-list">
            <table className="plain">
              <tbody>
                {tables.map((t) => (
                  <tr key={t.name}>
                    <td>
                      <label className="check">
                        <input type="checkbox" checked={pick.tables.includes(t.name)} onChange={() => tick(t.name)} />
                        {t.name}
                      </label>
                    </td>
                    <td>{t.owner}</td>
                    <td className="num">{many(t.files, "file")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      <div className="row">
        <button className="danger" disabled={!chosen.length} onClick={() => setSure(true)}>
          Approve and delete…
        </button>
        {r.status === "WAITING" && <button onClick={() => act(`${URL}/${r.id}/later`)}>Not now</button>}
      </div>
      {sure && (
        <Confirm
          danger
          title="Delete these for good?"
          message={`This deletes ${chosen.join(", ")}. It cannot be undone.`}
          onNo={() => setSure(false)}
          onYes={() => {
            setSure(false);
            act(`${URL}/${r.id}/approve`, pick);
          }}
        />
      )}
    </div>
  );
}

/** Admin: old things that LiteBricks found, and the yes or no to delete them. */
export default function CleanUpTab() {
  const state = useAsync(() => api.get<State>(URL), []);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const s = state.data;
  const r = s?.request;
  const running = r?.status === "RUNNING";
  useEffect(() => {
    if (!running) return;
    const t = setInterval(state.reload, 1000);
    return () => clearInterval(t);
  }, [running, state.reload]);
  const act = async (url: string, body: unknown = {}) => {
    setErr(null);
    setBusy(true);
    try {
      await api.post(url, body);
    } catch (e) {
      setErr(errMsg(e));
    }
    setBusy(false);
    state.reload();
    refreshAttention();
  };
  return (
    <>
      <p>
        Once a day LiteBricks looks for old things. <strong>It never deletes by itself.</strong> Notebooks, volumes,
        current data and the audit log are never on the list.
      </p>
      <ErrorBox error={err ?? state.error} />
      {!s && !state.error && <Spinner />}
      {s && (
        <>
          <div className="row wrap clean-bar">
            <label className="inline">
              Old means more than
              <select
                value={s.keep_days}
                disabled={busy || running}
                onChange={(e) => act(`${URL}/look`, { keep_days: Number(e.target.value) })}
              >
                {s.choices.map((d) => (
                  <option key={d} value={d}>
                    {d} days
                  </option>
                ))}
              </select>
            </label>
            <button disabled={busy || running} onClick={() => act(`${URL}/look`)}>
              Look now
            </button>
            {busy && <Spinner />}
            {r && (
              <span className="muted">
                Last look: <Time at={r.found_at} />
              </span>
            )}
          </div>
          {running && (
            <p>
              <Spinner /> Deleting what {r.approved_by} approved…
            </p>
          )}
          {r && (r.status === "DONE" || r.status === "FAILED") && <Result r={r} />}
          {r?.status === "LATER" && <p className="muted">You chose “Not now”. The next look is in a week.</p>}
          {r?.status === "WAITING" && <Choose key={r.id} r={r} keepRuns={s.keep_runs} act={act} />}
        </>
      )}
    </>
  );
}
