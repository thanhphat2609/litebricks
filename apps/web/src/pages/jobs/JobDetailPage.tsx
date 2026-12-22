import { ReactNode, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, Job, Run } from "../../api";
import Graph from "../../components/Graph";
import Icon from "../../components/Icon";
import Menu from "../../components/Menu";
import { Badge, Confirm, errMsg, ErrorBox, fmtDuration, KeyValues, Modal, Time, useAsync } from "../../components/ui";
import ParamRows, { fromParams, Param, today, toParams } from "./ParamRows";
import { cronText } from "./cron";
import { ACTIVE, triggerLabel } from "./shared";
import TaskBox from "./TaskBox";

export default function JobDetailPage() {
  const { id = "" } = useParams();
  const nav = useNavigate();
  const job = useAsync(() => api.get<Job>(`/api/2.1/jobs/${id}`), [id]);
  const runs = useAsync(() => api.get<{ runs: Run[] }>("/api/2.1/jobs/runs", { job_id: id, limit: 50 }), [id]);
  const compute = useAsync(() => api.get<{ default_queue: string }>("/api/2.0/compute"), []);
  const [del, setDel] = useState(false);
  const [params, setParams] = useState<Param[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const active = (runs.data?.runs ?? []).some((r) => ACTIVE.includes(r.status));
  useEffect(() => {
    const t = setInterval(runs.reload, active ? 1500 : 6000);
    return () => clearInterval(t);
  }, [active, runs.reload]);

  const run = async (parameters: Record<string, unknown>) => {
    try {
      const r = await api.post<Run>(`/api/2.1/jobs/${id}/run-now`, { parameters });
      nav(`/jobs/runs/${r.id}`);
    } catch (e) {
      setErr(errMsg(e));
    }
  };
  const remove = async () => {
    try {
      await api.del(`/api/2.1/jobs/${id}`);
      nav("/jobs");
    } catch (e) {
      setErr(errMsg(e));
      setDel(false);
    }
  };
  const togglePause = async () => {
    if (!job.data?.schedule) return;
    try {
      await api.patch(`/api/2.1/jobs/${id}`, { schedule: { ...job.data.schedule, paused: !job.data.schedule.paused } });
      job.reload();
    } catch (e) {
      setErr(errMsg(e));
    }
  };
  const j = job.data;
  return (
    <div className="page">
      <header className="page-head">
        <div>
          <Link to="/jobs" className="crumb">
            <Icon name="arrowLeft" size={14} /> Jobs
          </Link>
          <h1>{j?.name ?? "…"}</h1>
        </div>
        <div className="row">
          <button className="primary" onClick={() => run({})}>
            <Icon name="play" size={13} /> Run now
          </button>
          <button onClick={() => setParams([["run_date", today()], ...toParams(j?.parameters ?? {})])}>
            Run with parameters…
          </button>
          {j?.schedule && (
            <button onClick={togglePause}>{j.schedule.paused ? "Resume schedule" : "Pause schedule"}</button>
          )}
          {j?.yaml_path ? (
            <button disabled title={`Defined by ${j.yaml_path}: edit that file in the Workspace and sync it`}>
              Edit (YAML)
            </button>
          ) : (
            <button onClick={() => nav(`/jobs/${id}/edit`)}>Edit</button>
          )}
          <Menu items={[{ label: "Delete job", danger: true, onClick: () => setDel(true) }]} />
        </div>
      </header>
      <ErrorBox error={job.error ?? err} />
      {j && (
        <>
          <KeyValues
            items={[
              [
                "Schedule",
                j.schedule ? (
                  <>
                    <span title={j.schedule.cron}>{cronText(j.schedule.cron)}</span>{" "}
                    <small>{j.schedule.timezone}</small>
                  </>
                ) : (
                  "By hand"
                ),
              ],
              ["Next run", j.schedule?.paused ? <Badge status="PAUSED" /> : <Time at={j.next_run_at} />],
              ["Owner", j.owner],
              ["Created", <Time at={j.created_at} />],
              ...(Object.keys(j.parameters).length
                ? [["Parameters", <code>{JSON.stringify(j.parameters)}</code>] as [string, ReactNode]]
                : []),
              ...(j.max_concurrent_runs > 1
                ? [["Runs at the same time", j.max_concurrent_runs] as [string, ReactNode]]
                : []),
              ...(j.yaml_path
                ? [
                    [
                      "Defined by",
                      <>
                        <code>{j.yaml_path}</code> <small>version {j.yaml_sha}</small>
                      </>,
                    ] as [string, ReactNode],
                  ]
                : []),
            ]}
          />
          <h3>Tasks</h3>
          <Graph tasks={j.tasks} render={(t) => <TaskBox task={t} defaultQueue={compute.data?.default_queue} />} />
        </>
      )}
      <h3>Runs</h3>
      <table className="plain">
        <thead>
          <tr>
            <th>Run</th>
            <th>Status</th>
            <th>Trigger</th>
            <th>Started</th>
            <th>Duration</th>
          </tr>
        </thead>
        <tbody>
          {(runs.data?.runs ?? []).map((r) => (
            <tr key={r.id}>
              <td>
                <Link to={`/jobs/runs/${r.id}`}>{r.id.slice(0, 8)}</Link>
              </td>
              <td>
                <Badge status={r.status} />
              </td>
              <td>{triggerLabel(r.trigger)}</td>
              <td>
                <Time at={r.started_at ?? r.created_at} />
              </td>
              <td>{fmtDuration(r.started_at, r.ended_at)}</td>
            </tr>
          ))}
          {runs.data && !runs.data.runs.length && (
            <tr>
              <td colSpan={5} className="muted">
                No runs yet.
              </td>
            </tr>
          )}
        </tbody>
      </table>
      {del && (
        <Confirm
          danger
          title="Delete job"
          message={`Delete job "${j?.name}" and its run history?`}
          onYes={remove}
          onNo={() => setDel(false)}
        />
      )}
      {params !== null && (
        <Modal title="Run with parameters" onClose={() => setParams(null)}>
          <p className="hint">
            To load an old day again, change <code>run_date</code>.
          </p>
          <ParamRows value={params} onChange={setParams} />
          <div className="row end">
            <button onClick={() => setParams(null)}>Cancel</button>
            <button
              className="primary"
              onClick={() => {
                const p = fromParams(params);
                setParams(null);
                run(p);
              }}
            >
              Run
            </button>
          </div>
        </Modal>
      )}
    </div>
  );
}
