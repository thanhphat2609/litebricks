import { useState } from "react";
import Icon from "../../components/Icon";
import type { EditTask } from "./JobEditorPage";
import ParamRows from "./ParamRows";

interface Props {
  task: EditTask;
  tasks: EditTask[];
  files: string[];
  queues: string[];
  onChange: (patch: Partial<EditTask>) => void;
  onRemove: () => void;
}

/** Every task that ``key`` leads to; depending on one of them would make a circle. */
function following(key: string, tasks: EditTask[]): Set<string> {
  const out = new Set<string>();
  const visit = (k: string) =>
    tasks
      .filter((t) => t.depends_on.includes(k) && !out.has(t.task_key))
      .forEach((t) => {
        out.add(t.task_key);
        visit(t.task_key);
      });
  visit(key);
  return out;
}

export default function TaskPanel({ task, tasks, files, queues, onChange, onRemove }: Props) {
  const [name, setName] = useState(task.task_key);
  const [more, setMore] = useState(task.max_retries > 0 || !!task.timeout_seconds || task.params.length > 0);
  const notebooks = files.filter((f) => f.endsWith(".nb.py")),
    scripts = files.filter((f) => !f.endsWith(".nb.py"));
  const after = following(task.task_key, tasks);
  const others = tasks.filter((t) => t.task_key !== task.task_key && !after.has(t.task_key));
  const rename = () => {
    const ok =
      /^[A-Za-z0-9_-]{1,64}$/.test(name) && !tasks.some((t) => t.task_key === name && t.task_key !== task.task_key);
    if (!ok) setName(task.task_key);
    else if (name !== task.task_key) onChange({ task_key: name });
  };
  return (
    <aside className="task-panel" aria-label={`Task ${task.task_key}`}>
      <label className="field">
        Notebook
        <select value={task.file_path} onChange={(e) => onChange({ file_path: e.target.value })}>
          <option value="">Choose a notebook…</option>
          {task.file_path && !files.includes(task.file_path) && (
            <option value={task.file_path}>{task.file_path}</option>
          )}
          {notebooks.map((f) => (
            <option key={f} value={f}>
              {f.replace(/\.nb\.py$/, "")}
            </option>
          ))}
          {scripts.length > 0 && (
            <optgroup label="Python files">
              {scripts.map((f) => (
                <option key={f}>{f}</option>
              ))}
            </optgroup>
          )}
        </select>
      </label>
      <div className="row">
        <label className="field grow">
          Task name
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            onBlur={rename}
            onKeyDown={(e) => e.key === "Enter" && rename()}
          />
        </label>
        <label className="field sm">
          Queue
          <select value={task.queue} onChange={(e) => onChange({ queue: e.target.value })}>
            {queues.map((q) => (
              <option key={q}>{q}</option>
            ))}
          </select>
        </label>
      </div>
      <div className="field">
        Runs after
        <div className="checks">
          {others.map((o) => (
            <label key={o.task_key}>
              <input
                type="checkbox"
                checked={task.depends_on.includes(o.task_key)}
                onChange={(e) =>
                  onChange({
                    depends_on: e.target.checked
                      ? [...task.depends_on, o.task_key]
                      : task.depends_on.filter((d) => d !== o.task_key),
                  })
                }
              />{" "}
              {o.task_key}
            </label>
          ))}
          {!others.length && <span className="muted">nothing, it starts first</span>}
        </div>
      </div>
      {!more ? (
        <button className="link" onClick={() => setMore(true)}>
          Retries, timeout, own parameters
        </button>
      ) : (
        <>
          <div className="row">
            <label className="field sm">
              Retries
              <input
                type="number"
                min={0}
                max={10}
                value={task.max_retries}
                onChange={(e) => onChange({ max_retries: Number(e.target.value) })}
              />
            </label>
            <label className="field sm">
              Wait (s)
              <input
                type="number"
                min={0}
                value={task.retry_delay_seconds}
                onChange={(e) => onChange({ retry_delay_seconds: Number(e.target.value) })}
              />
            </label>
            <label className="field sm">
              Timeout (s)
              <input
                type="number"
                min={1}
                placeholder="none"
                value={task.timeout_seconds ?? ""}
                onChange={(e) => onChange({ timeout_seconds: e.target.value ? Number(e.target.value) : null })}
              />
            </label>
          </div>
          <div className="field">
            Parameters of this task only
            <ParamRows value={task.params} onChange={(params) => onChange({ params })} />
          </div>
        </>
      )}
      <div className="row end">
        <button className="danger" onClick={onRemove}>
          <Icon name="trash" size={14} /> Remove task
        </button>
      </div>
    </aside>
  );
}
