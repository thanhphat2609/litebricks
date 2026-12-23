import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, Run, TaskRun } from "../../api";
import { markSeen } from "../../attention";
import Graph from "../../components/Graph";
import Icon from "../../components/Icon";
import { Badge, errMsg, ErrorBox, fmtDuration, KeyValues, Time, useAsync } from "../../components/ui";
import { ACTIVE, Engines, fileLabel, TaskMemory, triggerLabel } from "./shared";
import { Name } from "./TaskBox";

const bad = (t: TaskRun) => t.checks.filter((c) => c.bad_rows > 0).length;

export default function RunDetailPage() {
  const { rid = "" } = useParams();
  const run = useAsync(() => api.get<Run>(`/api/2.1/jobs/runs/${rid}`), [rid]);
  const [task, setTask] = useState<string | null>(null);
  const [log, setLog] = useState("");
  const offset = useRef(0);
  const logBox = useRef<HTMLPreElement>(null);
  const [err, setErr] = useState<string | null>(null);
  const r = run.data;
  const active = !!r && ACTIVE.includes(r.status);

  useEffect(() => {
    const t = setInterval(run.reload, active || !r ? 1000 : 10000);
    return () => clearInterval(t);
  }, [active, r === null, run.reload]);

  const failed = r?.status === "FAILED" ? r.ended_at : null;
  useEffect(() => {
    if (failed) markSeen(rid);
  }, [rid, failed]);

  // show the task that matters (failed, else running, else the first) until the user picks one
  const picking = useRef(false);
  useEffect(() => {
    if (picking.current || !r?.tasks.length) return;
    const by = (...st: string[]) => r.tasks.find((t) => st.includes(t.status));
    setTask(
      (now) => (by("FAILED", "TIMED_OUT") ?? (now ? null : (by("RUNNING", "SUCCESS") ?? r.tasks[0])))?.task_key ?? now,
    );
  }, [r]);
  const pick = (k: string) => {
    picking.current = true;
    setTask(k);
  };
  useEffect(() => {
    offset.current = 0;
    setLog("");
  }, [task, rid]);
  useEffect(() => {
    if (!task) return;
    let stop = false;
    const pull = async () => {
      try {
        const c = await api.get<{ offset: number; text: string }>(`/api/2.1/jobs/runs/${rid}/tasks/${task}/log`, {
          offset: offset.current,
        });
        if (!stop && c.text) {
          offset.current = c.offset;
          setLog((l) => l + c.text);
        }
      } catch {
        /* log not there yet */
      }
    };
    pull();
    const t = setInterval(pull, active ? 1000 : 4000);
    return () => {
      stop = true;
      clearInterval(t);
    };
  }, [task, rid, active]);
  // show the newest lines; only the box moves, never the page
  useEffect(() => {
    if (logBox.current) logBox.current.scrollTop = logBox.current.scrollHeight;
  }, [log]);

  const cancel = async () => {
    try {
      await api.post(`/api/2.1/jobs/runs/${rid}/cancel`);
      run.reload();
    } catch (e) {
      setErr(errMsg(e));
    }
  };
  const repair = async () => {
    try {
      setErr(null);
      await api.post(`/api/2.1/jobs/runs/${rid}/repair`);
      picking.current = false;
      setTask(null);
      setLog("");
      run.reload();
    } catch (e) {
      setErr(errMsg(e));
    }
  };
  const nodes = (r?.tasks ?? []).map((t) => ({
    task_key: t.task_key,
    depends_on: r!.definition.find((d) => d.task_key === t.task_key)?.depends_on ?? [],
  }));
  const left = (r?.tasks ?? []).filter((t) => t.status !== "SUCCESS").length;
  const byKey = Object.fromEntries((r?.tasks ?? []).map((t) => [t.task_key, t]));
  const picked = task ? byKey[task] : null;
  const file = r?.definition.find((d) => d.task_key === task)?.file_path;

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <Link to={r ? `/jobs/${r.job_id}` : "/jobs"} className="crumb">
            <Icon name="arrowLeft" size={14} /> {r?.job_name ?? "Jobs"}
          </Link>
          <h1>
            Run {rid.slice(0, 8)} {r && <Badge status={r.status} />}
          </h1>
        </div>
        {active && (
          <button className="danger" onClick={cancel}>
            Cancel run
          </button>
        )}
        {r && !active && left > 0 && (
          <button
            className="primary"
            onClick={repair}
            title="Runs only the tasks that failed or were skipped. The others keep their results."
          >
            Repair run ({left} task{left === 1 ? "" : "s"})
          </button>
        )}
      </header>
      <ErrorBox error={run.error ?? err} />
      {r && (
        <>
          <KeyValues
            items={[
              ["Trigger", triggerLabel(r.trigger)],
              ["Run as", r.run_as],
              ["Started", <Time at={r.started_at} />],
              ["Duration", fmtDuration(r.started_at, r.ended_at)],
              ["Parameters", Object.keys(r.parameters).length ? <code>{JSON.stringify(r.parameters)}</code> : "—"],
              ...(r.repairs
                ? [["Repaired", `${r.repairs} time${r.repairs === 1 ? "" : "s"}`] as [string, string]]
                : []),
              ...(r.message ? [["Message", r.message] as [string, string]] : []),
            ]}
          />
          <h3>Tasks</h3>
          <Graph
            tasks={nodes}
            height={126}
            selected={task}
            onSelect={pick}
            statusOf={(k) => byKey[k]?.status}
            render={({ task_key: k }) => {
              const t = byKey[k];
              return (
                <>
                  <Name text={k} />
                  <div className="row">
                    <Badge status={t.status} />
                    <small>
                      {fmtDuration(t.started_at, t.ended_at)}
                      {t.attempt > 1 ? ` · attempt ${t.attempt}` : ""}
                    </small>
                  </div>
                  <Engines names={t.engines} />
                  <TaskMemory task={t} />
                  {t.checks.length > 0 && (
                    <small className={bad(t) ? "bad-text" : "ok-text"}>
                      {t.checks.length - bad(t)} of {t.checks.length} checks passed
                    </small>
                  )}
                  {t.status === "QUEUED" && !t.message && (
                    <small className="muted">waiting for a worker on queue {t.queue}</small>
                  )}
                  {t.message && (
                    <small className="muted" title={t.message}>
                      {t.message}
                    </small>
                  )}
                </>
              );
            }}
          />
          {picked && picked.checks.length > 0 && (
            <>
              <h3>
                Data checks <small>— {picked.task_key}</small>
              </h3>
              <table className="plain">
                <thead>
                  <tr>
                    <th>Check</th>
                    <th>Result</th>
                    <th>Bad rows</th>
                  </tr>
                </thead>
                <tbody>
                  {picked.checks.map((c) => (
                    <tr key={c.name}>
                      <td>{c.name}</td>
                      <td>
                        <Badge status={c.bad_rows ? "FAILED" : "SUCCESS"} />
                      </td>
                      <td>{c.bad_rows.toLocaleString()}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
          <h3>
            Log {task && <small>— {task}</small>}
            {file && (
              <Link className="open-file" to={`/workspace?file=${encodeURIComponent(file)}`}>
                Open {fileLabel(file)}
              </Link>
            )}
          </h3>
          <pre className="log" aria-label="task log" ref={logBox}>
            {log || (task ? "No output yet…" : "Select a task")}
          </pre>
        </>
      )}
    </div>
  );
}
