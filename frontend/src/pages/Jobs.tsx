import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, Job, Me, QueueInfo, Run, TaskDef, WsObject } from '../api'
import { Badge, Confirm, Empty, errMsg, ErrorBox, fmtDuration, fmtTime, KeyValues, Modal, Spinner, useAsync } from '../components/ui'
import Icon from '../components/Icon'

const ACTIVE = ['PENDING', 'RUNNING']
const CRON_PRESETS: [string, string][] = [
  ['Every 15 minutes', '*/15 * * * *'], ['Hourly', '0 * * * *'], ['Daily at 02:00', '0 2 * * *'],
  ['Weekdays at 08:00', '0 8 * * 1-5'], ['Weekly (Mon 06:00)', '0 6 * * 1'],
]
const TIMEZONES = ['UTC', 'Asia/Ho_Chi_Minh', 'Asia/Singapore', 'Asia/Tokyo', 'Europe/London', 'Europe/Berlin', 'America/New_York', 'America/Chicago', 'America/Los_Angeles', 'Australia/Sydney']
const browserTz = () => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC' } catch { return 'UTC' } }

/** Collect .py files under the user's visible workspace (admin: everything; others: their home). */
async function listPyFiles(me: Me): Promise<string[]> {
  const out: string[] = []
  const queue: [string, number][] = [[me.is_admin ? '' : me.home, 0]]
  while (queue.length && out.length < 500) {
    const [dir, depth] = queue.shift()!
    let objs: WsObject[] = []
    try { objs = (await api.get<{ objects: WsObject[] }>('/api/2.0/workspace/list', { path: dir })).objects } catch { continue }
    for (const o of objs) {
      if (o.type === 'DIRECTORY') { if (depth < 5) queue.push([o.path, depth + 1]) }
      else if (o.name.endsWith('.py')) out.push(o.path)
    }
  }
  return out.sort()
}

// ================================================================ list
export function JobsPage({ me }: { me: Me }) {
  const nav = useNavigate()
  const jobs = useAsync(() => api.get<{ jobs: Job[] }>('/api/2.1/jobs'), [])
  const [edit, setEdit] = useState<Job | 'new' | null>(null)
  useEffect(() => {
    const t = setInterval(jobs.reload, 5000)
    return () => clearInterval(t)
  }, [jobs.reload])
  const runNow = async (id: string) => {
    try { const r = await api.post<Run>(`/api/2.1/jobs/${id}/run-now`, { parameters: {} }); nav(`/jobs/runs/${r.id}`) }
    catch (e) { alert(errMsg(e)) }
  }
  return (
    <div className="page">
      <header className="page-head"><h1>Jobs &amp; Pipelines</h1><button className="primary" onClick={() => setEdit('new')}><Icon name="plus" size={16} /> Create job</button></header>
      <p className="hint">A job runs one or more Python files from the workspace — on demand or on a cron schedule — with retries, timeouts and logs.</p>
      <ErrorBox error={jobs.error} />
      {jobs.loading && !jobs.data && <Spinner />}
      {jobs.data && (
        <table className="plain"><thead><tr><th>Name</th><th>Tasks</th><th>Schedule</th><th>Last run</th><th>Owner</th><th /></tr></thead><tbody>
          {jobs.data.jobs.map((j) => (
            <tr key={j.id}>
              <td><Link to={`/jobs/${j.id}`}>{j.name}</Link></td>
              <td>{j.tasks.length}</td>
              <td>{j.schedule ? <><code>{j.schedule.cron}</code> <small>{j.schedule.timezone}</small>{j.schedule.paused && <Badge status="CANCELED" />}</> : <span className="muted">manual</span>}</td>
              <td>{j.last_run ? <Link to={`/jobs/runs/${j.last_run.id}`}><Badge status={j.last_run.status} /> <small>{fmtTime(j.last_run.started_at)}</small></Link> : <span className="muted">never</span>}</td>
              <td>{j.owner}</td>
              <td className="actions"><button onClick={() => runNow(j.id)}><Icon name="play" size={13} /> Run now</button></td>
            </tr>
          ))}
          {!jobs.data.jobs.length && <tr><td colSpan={6}><Empty>No jobs yet. Create a Python file in the Workspace, then create a job that runs it.</Empty></td></tr>}
        </tbody></table>
      )}
      {edit && <JobEditor me={me} job={edit === 'new' ? null : edit} onClose={() => setEdit(null)} onSaved={(id) => { setEdit(null); jobs.reload(); nav(`/jobs/${id}`) }} />}
    </div>
  )
}

// ================================================================ editor
const blankTask = (n: number): TaskDef => ({ task_key: `task_${n}`, file_path: '', parameters: {}, depends_on: [], max_retries: 0, retry_delay_seconds: 0, timeout_seconds: null, queue: '' })

function JobEditor({ me, job, onClose, onSaved }: { me: Me; job: Job | null; onClose: () => void; onSaved: (id: string) => void }) {
  const files = useAsync(() => listPyFiles(me), [me.name])
  const compute = useAsync(() => api.get<{ queues: QueueInfo[]; default_queue: string }>('/api/2.0/compute'), [])
  const [name, setName] = useState(job?.name ?? '')
  const [description, setDescription] = useState(job?.description ?? '')
  const [tasks, setTasks] = useState<TaskDef[]>(job?.tasks.length ? job.tasks : [blankTask(1)])
  const [paramText, setParamText] = useState<string[]>((job?.tasks.length ? job.tasks : [blankTask(1)]).map((t) => JSON.stringify(t.parameters)))
  const [scheduled, setScheduled] = useState(!!job?.schedule)
  const [cron, setCron] = useState(job?.schedule?.cron ?? '0 2 * * *')
  const [tz, setTz] = useState(job?.schedule?.timezone ?? browserTz())
  const [paused, setPaused] = useState(job?.schedule?.paused ?? false)
  const [maxConc, setMaxConc] = useState(job?.max_concurrent_runs ?? 1)
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const patch = (i: number, p: Partial<TaskDef>) => setTasks((ts) => ts.map((t, k) => (k === i ? { ...t, ...p } : t)))
  const addTask = () => { setTasks((t) => [...t, blankTask(t.length + 1)]); setParamText((p) => [...p, '{}']) }
  const removeTask = (i: number) => {
    const key = tasks[i].task_key
    setTasks((ts) => ts.filter((_, k) => k !== i).map((t) => ({ ...t, depends_on: t.depends_on.filter((d) => d !== key) })))
    setParamText((p) => p.filter((_, k) => k !== i))
  }

  const save = async () => {
    setErr(null)
    let parsed: TaskDef[]
    try { parsed = tasks.map((t, i) => ({ ...t, parameters: paramText[i]?.trim() ? JSON.parse(paramText[i]) : {} })) }
    catch { setErr('Task parameters must be valid JSON, e.g. {"day": "2024-01-01"}'); return }
    const body = { name, description: description || null, tasks: parsed, schedule: scheduled ? { cron, timezone: tz, paused } : null, max_concurrent_runs: maxConc }
    setBusy(true)
    try {
      const r = job ? await api.patch<Job>(`/api/2.1/jobs/${job.id}`, body) : await api.post<Job>('/api/2.1/jobs', body)
      onSaved(r.id)
    } catch (e) { setErr(errMsg(e)) } finally { setBusy(false) }
  }

  return (
    <Modal wide title={job ? `Edit job: ${job.name}` : 'Create job'} onClose={onClose}>
      <ErrorBox error={err} />
      <label className="field">Job name<input autoFocus value={name} onChange={(e) => setName(e.target.value)} /></label>
      <label className="field">Description<input value={description} onChange={(e) => setDescription(e.target.value)} /></label>

      <h4>Tasks</h4>
      {tasks.map((t, i) => (
        <div className="task-card" key={i}>
          <div className="row wrap">
            <label className="field sm">Task key<input value={t.task_key} onChange={(e) => {
              const old = t.task_key, nk = e.target.value
              setTasks((ts) => ts.map((x, k) => (k === i ? { ...x, task_key: nk } : { ...x, depends_on: x.depends_on.map((d) => (d === old ? nk : d)) })))
            }} /></label>
            <label className="field grow">Python file (from workspace)
              <select value={t.file_path} onChange={(e) => patch(i, { file_path: e.target.value })}>
                <option value="">Select a .py file…</option>
                {t.file_path && !(files.data ?? []).includes(t.file_path) && <option value={t.file_path}>{t.file_path}</option>}
                {(files.data ?? []).map((f) => <option key={f}>{f}</option>)}
              </select></label>
            {tasks.length > 1 && <button className="icon-btn danger-text" title="Remove task" onClick={() => removeTask(i)}><Icon name="trash" size={16} /></button>}
          </div>
          <div className="row wrap">
            <label className="field sm">Queue
              <select value={t.queue || compute.data?.default_queue || ''} onChange={(e) => patch(i, { queue: e.target.value })}>
                {(compute.data?.queues ?? []).map((q) => <option key={q.name}>{q.name}</option>)}
              </select></label>
            <label className="field sm">Retries<input type="number" min={0} max={10} value={t.max_retries} onChange={(e) => patch(i, { max_retries: Number(e.target.value) })} /></label>
            <label className="field sm">Retry delay (s)<input type="number" min={0} value={t.retry_delay_seconds} onChange={(e) => patch(i, { retry_delay_seconds: Number(e.target.value) })} /></label>
            <label className="field sm">Timeout (s)<input type="number" min={1} value={t.timeout_seconds ?? ''} placeholder="none" onChange={(e) => patch(i, { timeout_seconds: e.target.value ? Number(e.target.value) : null })} /></label>
            <label className="field grow">Depends on
              <div className="checks">{tasks.filter((_, k) => k !== i).map((o) => (
                <label key={o.task_key}><input type="checkbox" checked={t.depends_on.includes(o.task_key)}
                  onChange={(e) => patch(i, { depends_on: e.target.checked ? [...t.depends_on, o.task_key] : t.depends_on.filter((d) => d !== o.task_key) })} /> {o.task_key}</label>
              ))}{tasks.length === 1 && <span className="muted">—</span>}</div></label>
          </div>
          <label className="field"><span>Parameters (JSON, read with <code>lb.param("name")</code>)</span>
            <input value={paramText[i] ?? ''} onChange={(e) => setParamText((p) => p.map((x, k) => (k === i ? e.target.value : x)))} placeholder='{"day": "2024-01-01"}' /></label>
        </div>
      ))}
      <button onClick={addTask}><Icon name="plus" size={16} /> Add task</button>

      <h4>Schedule</h4>
      <label className="check"><input type="checkbox" checked={scheduled} onChange={(e) => setScheduled(e.target.checked)} /> Run on a schedule</label>
      {scheduled && (
        <div className="row wrap">
          <label className="field">Cron (min hour day month weekday)<input value={cron} onChange={(e) => setCron(e.target.value)} /></label>
          <label className="field">Presets<select value="" onChange={(e) => e.target.value && setCron(e.target.value)}><option value="">Choose…</option>{CRON_PRESETS.map(([l, c]) => <option key={c} value={c}>{l}</option>)}</select></label>
          <label className="field">Timezone<input list="tzlist" value={tz} onChange={(e) => setTz(e.target.value)} /><datalist id="tzlist">{TIMEZONES.map((z) => <option key={z} value={z} />)}</datalist></label>
          <label className="check"><input type="checkbox" checked={paused} onChange={(e) => setPaused(e.target.checked)} /> Paused</label>
        </div>
      )}
      <label className="field sm">Max concurrent runs<input type="number" min={1} max={50} value={maxConc} onChange={(e) => setMaxConc(Number(e.target.value))} /></label>
      <div className="row end"><button onClick={onClose}>Cancel</button><button className="primary" disabled={!name || busy || tasks.some((t) => !t.file_path)} onClick={save}>{job ? 'Save' : 'Create'}</button></div>
    </Modal>
  )
}

// ================================================================ all runs
export function RunsPage() {
  const runs = useAsync(() => api.get<{ runs: Run[] }>('/api/2.1/jobs/runs', { limit: 100 }), [])
  const active = (runs.data?.runs ?? []).some((r) => ACTIVE.includes(r.status))
  useEffect(() => {
    const t = setInterval(runs.reload, active ? 2000 : 8000)
    return () => clearInterval(t)
  }, [active, runs.reload])
  return (
    <div className="page">
      <header className="page-head"><h1>Job runs</h1><button onClick={runs.reload}><Icon name="refresh" size={15} /> Refresh</button></header>
      <ErrorBox error={runs.error} />
      {runs.loading && !runs.data && <Spinner />}
      {runs.data && (
        <table className="plain"><thead><tr><th>Run</th><th>Job</th><th>Status</th><th>Trigger</th><th>Run as</th><th>Started</th><th>Duration</th></tr></thead><tbody>
          {runs.data.runs.map((r) => (
            <tr key={r.id}>
              <td><Link to={`/jobs/runs/${r.id}`}>{r.id.slice(0, 8)}</Link></td>
              <td><Link to={`/jobs/${r.job_id}`}>{r.job_name}</Link></td>
              <td><Badge status={r.status} /></td><td>{r.trigger}</td><td>{r.run_as}</td>
              <td>{fmtTime(r.started_at ?? r.created_at)}</td><td>{fmtDuration(r.started_at, r.ended_at)}</td>
            </tr>
          ))}
          {!runs.data.runs.length && <tr><td colSpan={7}><Empty>No runs yet. Run a job from Jobs &amp; Pipelines.</Empty></td></tr>}
        </tbody></table>
      )}
    </div>
  )
}

// ================================================================ job detail
export function JobDetailPage({ me }: { me: Me }) {
  const { id = '' } = useParams()
  const nav = useNavigate()
  const job = useAsync(() => api.get<Job>(`/api/2.1/jobs/${id}`), [id])
  const runs = useAsync(() => api.get<{ runs: Run[] }>('/api/2.1/jobs/runs', { job_id: id, limit: 50 }), [id])
  const [edit, setEdit] = useState(false)
  const [del, setDel] = useState(false)
  const [params, setParams] = useState<string | null>(null)
  const [yamlText, setYamlText] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const active = (runs.data?.runs ?? []).some((r) => ACTIVE.includes(r.status))
  useEffect(() => {
    const t = setInterval(runs.reload, active ? 1500 : 6000)
    return () => clearInterval(t)
  }, [active, runs.reload])

  const run = async (parameters: Record<string, unknown>) => {
    try { const r = await api.post<Run>(`/api/2.1/jobs/${id}/run-now`, { parameters }); nav(`/jobs/runs/${r.id}`) } catch (e) { setErr(errMsg(e)) }
  }
  const remove = async () => { try { await api.del(`/api/2.1/jobs/${id}`); nav('/jobs') } catch (e) { setErr(errMsg(e)); setDel(false) } }
  const togglePause = async () => {
    if (!job.data?.schedule) return
    try { await api.patch(`/api/2.1/jobs/${id}`, { schedule: { ...job.data.schedule, paused: !job.data.schedule.paused } }); job.reload() } catch (e) { setErr(errMsg(e)) }
  }
  const j = job.data
  return (
    <div className="page">
      <header className="page-head"><div><Link to="/jobs" className="crumb"><Icon name="arrowLeft" size={14} /> Jobs</Link><h1>{j?.name ?? '…'}</h1></div>
        <div className="row">
          <button className="primary" onClick={() => run({})}><Icon name="play" size={13} /> Run now</button>
          <button onClick={() => setParams('{}')}>Run with parameters…</button>
          {j?.schedule && <button onClick={togglePause}>{j.schedule.paused ? 'Resume schedule' : 'Pause schedule'}</button>}
          {j?.yaml_path ? <button disabled title={`Defined by ${j.yaml_path}: edit that file in the Workspace and sync it`}>Edit (YAML)</button>
            : <><button onClick={() => setEdit(true)}>Edit</button>
              <button onClick={async () => { try { setYamlText((await api.get<{ content: string }>(`/api/2.1/jobs/${id}/yaml`)).content) } catch (e) { setErr(errMsg(e)) } }}>Export YAML</button></>}
          <button className="danger" onClick={() => setDel(true)}>Delete</button>
        </div></header>
      <ErrorBox error={job.error ?? err} />
      {j && <>
        <KeyValues items={[['Owner', j.owner], ['Schedule', j.schedule ? <><code>{j.schedule.cron}</code> ({j.schedule.timezone}){j.schedule.paused ? ' — paused' : ''}</> : 'manual only'],
          ['Max concurrent runs', j.max_concurrent_runs], ['Created', fmtTime(j.created_at)],
          ['Defined by', j.yaml_path ? <><Link to={`/workspace`}><code>{j.yaml_path}</code></Link> <small>version {j.yaml_sha}</small></> : 'the UI (Export YAML to move it into a file)']]} />
        <h3>Tasks</h3>
        <table className="plain"><thead><tr><th>Key</th><th>File</th><th>Depends on</th><th>Queue</th><th>Retries</th><th>Timeout</th></tr></thead><tbody>
          {j.tasks.map((t) => <tr key={t.task_key}><td>{t.task_key}</td><td><code>{t.file_path}</code></td><td>{t.depends_on.join(', ') || '—'}</td><td>{t.queue}</td><td>{t.max_retries}</td><td>{t.timeout_seconds ? `${t.timeout_seconds}s` : '—'}</td></tr>)}
        </tbody></table>
      </>}
      <h3>Runs</h3>
      <table className="plain"><thead><tr><th>Run</th><th>Status</th><th>Trigger</th><th>Started</th><th>Duration</th></tr></thead><tbody>
        {(runs.data?.runs ?? []).map((r) => (
          <tr key={r.id}><td><Link to={`/jobs/runs/${r.id}`}>{r.id.slice(0, 8)}</Link></td><td><Badge status={r.status} /></td><td>{r.trigger}</td><td>{fmtTime(r.started_at ?? r.created_at)}</td><td>{fmtDuration(r.started_at, r.ended_at)}</td></tr>
        ))}
        {runs.data && !runs.data.runs.length && <tr><td colSpan={5} className="muted">No runs yet.</td></tr>}
      </tbody></table>
      {edit && j && <JobEditor me={me} job={j} onClose={() => setEdit(false)} onSaved={() => { setEdit(false); job.reload() }} />}
      {yamlText !== null && (
        <Modal wide title="Pipeline YAML" onClose={() => setYamlText(null)}>
          <p className="hint">Save this as <code>jobs/{j?.name}.yaml</code> in the Workspace and press "Sync as job" to manage the job from the file. Delete this job first.</p>
          <pre className="code">{yamlText}</pre>
          <div className="row end"><button onClick={() => navigator.clipboard?.writeText(yamlText)}>Copy</button><button className="primary" onClick={() => setYamlText(null)}>Close</button></div>
        </Modal>
      )}
      {del && <Confirm danger title="Delete job" message={`Delete job "${j?.name}" and its run history?`} onYes={remove} onNo={() => setDel(false)} />}
      {params !== null && (
        <Modal title="Run with parameters" onClose={() => setParams(null)}>
          <label className="field">Parameters (JSON object)<textarea rows={5} value={params} onChange={(e) => setParams(e.target.value)} /></label>
          <div className="row end"><button onClick={() => setParams(null)}>Cancel</button>
            <button className="primary" onClick={() => { try { const p = JSON.parse(params); setParams(null); run(p) } catch { setErr('Parameters must be valid JSON'); setParams(null) } }}>Run</button></div>
        </Modal>
      )}
    </div>
  )
}

// ================================================================ run detail
function layers(tasks: { task_key: string }[], deps: Record<string, string[]>): string[][] {
  const depth: Record<string, number> = {}
  const d = (k: string, seen: string[] = []): number => {
    if (depth[k] !== undefined) return depth[k]
    if (seen.includes(k)) return 0
    depth[k] = Math.max(-1, ...(deps[k] ?? []).map((x) => d(x, [...seen, k]))) + 1
    return depth[k]
  }
  tasks.forEach((t) => d(t.task_key))
  const out: string[][] = []
  tasks.forEach((t) => { (out[depth[t.task_key]] ??= []).push(t.task_key) })
  return out.filter(Boolean)
}

export function RunDetailPage() {
  const { rid = '' } = useParams()
  const run = useAsync(() => api.get<Run>(`/api/2.1/jobs/runs/${rid}`), [rid])
  const job = useAsync(() => (run.data ? api.get<Job>(`/api/2.1/jobs/${run.data.job_id}`) : Promise.resolve(null)), [run.data?.job_id])
  const [task, setTask] = useState<string | null>(null)
  const [log, setLog] = useState('')
  const offset = useRef(0)
  const logEnd = useRef<HTMLDivElement>(null)
  const [err, setErr] = useState<string | null>(null)
  const r = run.data
  const active = !!r && ACTIVE.includes(r.status)

  useEffect(() => {
    const t = setInterval(run.reload, active || !r ? 1000 : 10000)
    return () => clearInterval(t)
  }, [active, r === null, run.reload])

  useEffect(() => { if (!task && r?.tasks.length) setTask((r.tasks.find((t) => !['PENDING', 'QUEUED'].includes(t.status)) ?? r.tasks[0]).task_key) }, [r, task])
  useEffect(() => { offset.current = 0; setLog('') }, [task, rid])
  useEffect(() => {
    if (!task) return
    let stop = false
    const pull = async () => {
      try {
        const c = await api.get<{ offset: number; text: string }>(`/api/2.1/jobs/runs/${rid}/tasks/${task}/log`, { offset: offset.current })
        if (!stop && c.text) { offset.current = c.offset; setLog((l) => l + c.text) }
      } catch { /* log not there yet */ }
    }
    pull()
    const t = setInterval(pull, active ? 1000 : 4000)
    return () => { stop = true; clearInterval(t) }
  }, [task, rid, active])
  useEffect(() => { logEnd.current?.scrollIntoView({ block: 'end' }) }, [log])

  const deps = useMemo(() => Object.fromEntries((job.data?.tasks ?? []).map((t) => [t.task_key, t.depends_on])), [job.data])
  const cancel = async () => { try { await api.post(`/api/2.1/jobs/runs/${rid}/cancel`); run.reload() } catch (e) { setErr(errMsg(e)) } }
  const cols = r ? layers(r.tasks, deps) : []
  const byKey = Object.fromEntries((r?.tasks ?? []).map((t) => [t.task_key, t]))

  return (
    <div className="page">
      <header className="page-head"><div><Link to={r ? `/jobs/${r.job_id}` : '/jobs'} className="crumb"><Icon name="arrowLeft" size={14} /> {r?.job_name ?? 'Jobs'}</Link>
        <h1>Run {rid.slice(0, 8)} {r && <Badge status={r.status} />}</h1></div>
        {active && <button className="danger" onClick={cancel}>Cancel run</button>}</header>
      <ErrorBox error={run.error ?? err} />
      {r && <>
        <KeyValues items={[['Trigger', r.trigger], ['Run as', r.run_as], ['Started', fmtTime(r.started_at)], ['Duration', fmtDuration(r.started_at, r.ended_at)],
          ['Parameters', Object.keys(r.parameters).length ? <code>{JSON.stringify(r.parameters)}</code> : '—'], ['Message', r.message]]} />
        <h3>Tasks</h3>
        <div className="dag">
          {cols.map((col, i) => (
            <div className="dag-col" key={i}>{col.map((k) => {
              const t = byKey[k]
              return (
                <div key={k} className={`dag-node ${task === k ? 'sel' : ''}`} onClick={() => setTask(k)} role="button">
                  <div className="row between"><strong>{k}</strong><Badge status={t.status} /></div>
                  <small>{fmtDuration(t.started_at, t.ended_at)}{t.attempt > 1 ? ` · attempt ${t.attempt}` : ''}{t.exit_code != null && t.exit_code !== 0 ? ` · exit ${t.exit_code}` : ''}</small>
                  {(deps[k] ?? []).length > 0 && <small className="muted">after {(deps[k] ?? []).join(', ')}</small>}
                  {t.status === 'QUEUED' && !t.message && <small className="muted">waiting for a worker on queue {t.queue}</small>}
                  {t.message && <small className="muted">{t.message}</small>}
                </div>
              )
            })}</div>
          ))}
        </div>
        <h3>Logs {task && <small>— {task}</small>}</h3>
        <pre className="log" aria-label="task log">{log || (task ? 'No output yet…' : 'Select a task')}<div ref={logEnd} /></pre>
      </>}
    </div>
  )
}
