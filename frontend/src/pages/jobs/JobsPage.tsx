import { useEffect } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api, Job, Run } from '../../api'
import Icon from '../../components/Icon'
import { Badge, Empty, errMsg, ErrorBox, fmtTime, Spinner, useAsync } from '../../components/ui'

export default function JobsPage() {
  const nav = useNavigate()
  const jobs = useAsync(() => api.get<{ jobs: Job[] }>('/api/2.1/jobs'), [])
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
      <header className="page-head"><h1>Jobs &amp; Pipelines</h1><button className="primary" onClick={() => nav('/jobs/new')}><Icon name="plus" size={16} /> Create job</button></header>
      <p className="hint">A job runs one or more notebooks in the order you choose, by hand or on a schedule.</p>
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
          {!jobs.data.jobs.length && <tr><td colSpan={6}><Empty>No jobs yet. Write a notebook in the Workspace, then create a job that runs it.</Empty></td></tr>}
        </tbody></table>
      )}
    </div>
  )
}
