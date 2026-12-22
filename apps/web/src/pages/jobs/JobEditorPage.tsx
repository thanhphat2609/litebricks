import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api, Job, Me, QueueInfo, TaskDef } from "../../api";
import Graph from "../../components/Graph";
import Icon from "../../components/Icon";
import { errMsg, ErrorBox, Spinner, useAsync } from "../../components/ui";
import ParamRows, { fromParams, Param, toParams } from "./ParamRows";
import Schedule, { browserTz, ScheduleValue } from "./Schedule";
import { fileLabel, listPyFiles } from "./shared";
import TaskBox from "./TaskBox";
import TaskPanel from "./TaskPanel";

export interface EditTask extends Omit<TaskDef, "parameters"> {
  params: Param[];
}

/** A free task name made from the notebook's name. */
function nameFor(file: string, tasks: EditTask[], self: string): string {
  const base =
    fileLabel(file)
      .replace(/\.py$/, "")
      .replace(/[^A-Za-z0-9_-]/g, "_")
      .slice(0, 60) || "task";
  const taken = tasks.filter((t) => t.task_key !== self).map((t) => t.task_key);
  let name = base;
  for (let n = 2; taken.includes(name); n++) name = `${base}_${n}`;
  return name;
}

export default function JobEditorPage({ me }: { me: Me }) {
  const { id } = useParams();
  const nav = useNavigate();
  const files = useAsync(() => listPyFiles(me), [me.name]);
  const compute = useAsync(() => api.get<{ queues: QueueInfo[]; default_queue: string }>("/api/2.0/compute"), []);
  const job = useAsync(() => (id ? api.get<Job>(`/api/2.1/jobs/${id}`) : Promise.resolve(null)), [id]);
  const [name, setName] = useState("");
  const [tasks, setTasks] = useState<EditTask[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [params, setParams] = useState<Param[]>([]);
  const [schedule, setSchedule] = useState<ScheduleValue | null>(null);
  const [maxRuns, setMaxRuns] = useState(1);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const j = job.data;
    if (!j) return;
    setName(j.name);
    setTasks(j.tasks.map(({ parameters, ...t }) => ({ ...t, params: toParams(parameters) })));
    setSelected(j.tasks[0]?.task_key ?? null);
    setParams(toParams(j.parameters));
    setSchedule(j.schedule);
    setMaxRuns(j.max_concurrent_runs);
  }, [job.data]);

  const add = (after?: string) => {
    let n = tasks.length + 1;
    while (tasks.some((t) => t.task_key === `task_${n}`)) n++;
    const key = `task_${n}`;
    setTasks([
      ...tasks,
      {
        task_key: key,
        file_path: "",
        params: [],
        depends_on: after ? [after] : [],
        max_retries: 0,
        retry_delay_seconds: 0,
        timeout_seconds: null,
        queue: compute.data?.default_queue ?? "",
      },
    ]);
    setSelected(key);
  };
  const change = (key: string, patch: Partial<EditTask>) => {
    const old = tasks.find((t) => t.task_key === key)!;
    // a task that still has its automatic name takes the name of the notebook
    const auto = /^task_\d+$/.test(key) || (old.file_path !== "" && key === nameFor(old.file_path, tasks, key));
    if (patch.file_path && auto) patch = { ...patch, task_key: nameFor(patch.file_path, tasks, key) };
    const to = patch.task_key ?? key;
    setTasks(
      tasks.map((t) =>
        t.task_key === key ? { ...t, ...patch } : { ...t, depends_on: t.depends_on.map((d) => (d === key ? to : d)) },
      ),
    );
    if (to !== key) setSelected(to);
  };
  const remove = (key: string) => {
    setTasks(
      tasks.filter((t) => t.task_key !== key).map((t) => ({ ...t, depends_on: t.depends_on.filter((d) => d !== key) })),
    );
    setSelected(null);
  };
  const save = async () => {
    setErr(null);
    setBusy(true);
    const body = {
      name,
      tasks: tasks.map(({ params: p, ...t }) => ({ ...t, parameters: fromParams(p) })),
      parameters: fromParams(params),
      schedule,
      max_concurrent_runs: maxRuns,
    };
    try {
      const r = id ? await api.patch<Job>(`/api/2.1/jobs/${id}`, body) : await api.post<Job>("/api/2.1/jobs", body);
      nav(`/jobs/${r.id}`);
    } catch (e) {
      setErr(errMsg(e));
    } finally {
      setBusy(false);
    }
  };

  if (id && !job.data)
    return (
      <div className="page">
        <ErrorBox error={job.error} />
        {!job.error && <Spinner />}
      </div>
    );
  const task = tasks.find((t) => t.task_key === selected);
  const missing = tasks.find((t) => !t.file_path);
  return (
    <div className="page">
      <header className="page-head">
        <h1>{id ? "Edit job" : "Create job"}</h1>
        <div className="row">
          <button onClick={() => nav(id ? `/jobs/${id}` : "/jobs")}>Cancel</button>
          <button
            className="primary"
            disabled={!name.trim() || !tasks.length || !!missing || busy}
            onClick={save}
            title={
              !name.trim()
                ? "Give the job a name"
                : !tasks.length
                  ? "Add a task"
                  : missing
                    ? `Choose a notebook for ${missing.task_key}`
                    : ""
            }
          >
            {id ? "Save job" : "Create job"}
          </button>
        </div>
      </header>
      <ErrorBox error={err ?? files.error} />
      <label className="field job-name">
        Job name
        <input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="nightly_sales" />
      </label>
      <div className="row between">
        <h3>Tasks</h3>
      </div>
      <div className="job-editor">
        <div className="job-graph">
          {tasks.length > 0 && (
            <Graph
              tasks={tasks}
              selected={selected}
              onSelect={setSelected}
              render={(t) => <TaskBox task={t} defaultQueue={compute.data?.default_queue} />}
            />
          )}
          <div className="row">
            <button onClick={() => add()}>
              <Icon name="plus" size={14} /> Add task
            </button>
            {task && (
              <button onClick={() => add(task.task_key)}>
                <Icon name="plus" size={14} /> Add task after {task.task_key}
              </button>
            )}
          </div>
          {!tasks.length && (
            <p className="hint">
              Each task runs one notebook. A task can wait for other tasks; tasks that do not wait for each other run at
              the same time.
            </p>
          )}
        </div>
        {task && (
          <TaskPanel
            key={selected}
            task={task}
            tasks={tasks}
            files={files.data ?? []}
            queues={(compute.data?.queues ?? []).map((q) => q.name).filter((q) => q !== "interactive")}
            onChange={(p) => change(task.task_key, p)}
            onRemove={() => remove(task.task_key)}
          />
        )}
      </div>
      <h3>Schedule</h3>
      <Schedule
        value={schedule}
        onChange={setSchedule}
        fallback={{ cron: "0 2 * * *", timezone: browserTz(), paused: false }}
      />
      <h3>Parameters</h3>
      <p className="hint">
        Every notebook can read them: <code>:country</code> in SQL, <code>params["country"]</code> in Python.{" "}
        <code>run_date</code> (the day of the run) is always there.
      </p>
      <ParamRows value={params} onChange={setParams} />
      <h3>Runs at the same time</h3>
      <label className="field sm">
        At most
        <input type="number" min={1} max={50} value={maxRuns} onChange={(e) => setMaxRuns(Number(e.target.value))} />
      </label>
    </div>
  );
}
