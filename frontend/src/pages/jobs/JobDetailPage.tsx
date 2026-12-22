import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, Job, Run } from '../../api'
import Icon from '../../components/Icon'
import { Badge, Confirm, errMsg, ErrorBox, fmtDuration, fmtTime, KeyValues, Modal, useAsync } from '../../components/ui'
import ParamRows, { fromParams, Param, today, toParams } from './ParamRows'
import { ACTIVE, fileLabel } from './shared'
import TaskGraph from './TaskGraph'

export default function JobDetailPage() {
  const { id = '' } = useParams()
  const nav = useNavigate()
  const job = useAsync(() => api.get<Job>(`/api/2.1/jobs/${id}`), [id])
  const runs = useAsync(() => api.get<{ runs: Run[] }>('/api/2.1/jobs/runs', { job_id: id, limit: 50 }), [id])
  const [del, setDel] = useState(false)
  const [params, setParams] = useState<Param[] | null>(null)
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
          <button onClick={() => setParams([['run_date', today()], ...toParams(j?.parameters ?? {})])}>Run with parameters…</button>
          {j?.schedule && <button onClick={togglePause}>{j.schedule.paused ? 'Resume schedule' : 'Pause schedule'}</button>}
          {j?.yaml_path ? <button disabled title={`Defined by ${j.yaml_path}: edit that file in the Workspace and sync it`}>Edit (YAML)</button>
            : <><button onClick={() => nav(`/jobs/${id}/edit`)}>Edit</button>
              <button onClick={async () => { try { setYamlText((await api.get<{ content: string }>(`/api/2.1/jobs/${id}/yaml`)).content) } catch (e) { setErr(errMsg(e)) } }}>Export YAML</button></>}
          <button className="danger" onClick={() => setDel(true)}>Delete</button>
        </div></header>
      <ErrorBox error={job.error ?? err} />
      {j && <>
        <KeyValues items={[['Owner', j.owner], ['Schedule', j.schedule ? <><code>{j.schedule.cron}</code> ({j.schedule.timezone}){j.schedule.paused ? ' — paused' : ''}</> : 'manual only'],
          ['Parameters', Object.keys(j.parameters).length ? <code>{JSON.stringify(j.parameters)}</code> : '—'], ['Max concurrent runs', j.max_concurrent_runs], ['Created', fmtTime(j.created_at)],
          ['Defined by', j.yaml_path ? <><Link to={`/workspace`}><code>{j.yaml_path}</code></Link> <small>version {j.yaml_sha}</small></> : 'the UI']]} />
        <h3>Tasks</h3>
        <TaskGraph tasks={j.tasks} render={(t) => <>
          <strong>{t.task_key}</strong>
          <small title={t.file_path}>{fileLabel(t.file_path)}</small>
          <small>queue {t.queue}{t.max_retries ? ` · ${t.max_retries} retries` : ''}</small>
        </>} />
      </>}
      <h3>Runs</h3>
      <table className="plain"><thead><tr><th>Run</th><th>Status</th><th>Trigger</th><th>Started</th><th>Duration</th></tr></thead><tbody>
        {(runs.data?.runs ?? []).map((r) => (
          <tr key={r.id}><td><Link to={`/jobs/runs/${r.id}`}>{r.id.slice(0, 8)}</Link></td><td><Badge status={r.status} /></td><td>{r.trigger}</td><td>{fmtTime(r.started_at ?? r.created_at)}</td><td>{fmtDuration(r.started_at, r.ended_at)}</td></tr>
        ))}
        {runs.data && !runs.data.runs.length && <tr><td colSpan={5} className="muted">No runs yet.</td></tr>}
      </tbody></table>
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
          <p className="hint">To load an old day again, change <code>run_date</code>.</p>
          <ParamRows value={params} onChange={setParams} />
          <div className="row end"><button onClick={() => setParams(null)}>Cancel</button>
            <button className="primary" onClick={() => { const p = fromParams(params); setParams(null); run(p) }}>Run</button></div>
        </Modal>
      )}
    </div>
  )
}
