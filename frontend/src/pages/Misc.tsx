import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Link } from 'react-router-dom'
import { api, ApiError, EmailLoginResult, HistoryRow, LineageRun, Me, QueueInfo, setToken, WorkerInfo } from '../api'
import { Badge, errMsg, ErrorBox, fmtTime, KeyValues, Spinner, Tabs, useAsync } from '../components/ui'
import { Engines } from './jobs/shared'
import Icon, { Logo } from '../components/Icon'

// ================================================================ compute
interface Engine { name: string; role: string; version: string; threads?: number; memory_limit?: string; query_timeout_seconds?: number }
interface ComputeInfo { engines: Engine[]; python: string; platform: string; execution: 'local' | 'queue'; queues: QueueInfo[]; workers: WorkerInfo[]; active_runs: number; data_home: string | null }

export function ComputePage() {
  const c = useAsync(() => api.get<ComputeInfo>('/api/2.0/compute'), [])
  useEffect(() => {
    const t = setInterval(c.reload, 5000)
    return () => clearInterval(t)
  }, [c.reload])
  return (
    <div className="page">
      <header className="page-head"><h1>Compute</h1></header>
      <p className="hint">SQL runs on <strong>DuckDB</strong> and Python data work on <strong>Polars</strong>. Job tasks wait in a <strong>queue</strong> until a worker that serves it has a free slot.</p>
      <ErrorBox error={c.error} />
      {c.loading && !c.data && <Spinner />}
      {c.data && <>
        <div className="cards">
          {c.data.engines.map((e) => (
            <div className="card" key={e.name}>
              <h3>{e.name} <small>{e.version}</small></h3>
              <p className="muted">{e.role}</p>
              <KeyValues items={[
                ...(e.threads ? [['Threads', e.threads] as [string, React.ReactNode]] : []),
                ...(e.memory_limit ? [['Memory limit / query', e.memory_limit] as [string, React.ReactNode]] : []),
                ...(e.query_timeout_seconds ? [['Query timeout', `${e.query_timeout_seconds}s`] as [string, React.ReactNode]] : []),
                ['Status', <Badge status="SUCCESS" />]]} />
            </div>
          ))}
        </div>
        <h3>Queues</h3>
        <table className="plain"><thead><tr><th>Queue</th><th>Waiting tasks</th><th>Running tasks</th><th>Slots</th></tr></thead><tbody>
          {c.data.queues.map((q) => (
            <tr key={q.name}><td>{q.name}</td><td>{q.waiting}</td><td>{q.running}</td>
              <td>{q.slots || <span className="muted">{c.data?.execution === 'local' ? 'starts with the first job' : 'no worker is serving this queue'}</span>}</td></tr>
          ))}
        </tbody></table>
        <h3>Workers</h3>
        <table className="plain"><thead><tr><th>Worker</th><th>Queues</th><th>Busy</th><th>Started</th></tr></thead><tbody>
          {c.data.workers.map((w) => (
            <tr key={w.id}><td><code>{w.id}</code></td><td>{w.queues.join(', ')}</td><td>{w.running} of {w.concurrency}</td><td>{fmtTime(w.started_at)}</td></tr>
          ))}
          {!c.data.workers.length && <tr><td colSpan={4} className="muted">No worker is running.</td></tr>}
        </tbody></table>
        <KeyValues items={[['Python', c.data.python], ['Platform', c.data.platform], ['Active runs now', c.data.active_runs], ['Data directory', c.data.data_home && <code>{c.data.data_home}</code>]]} />
      </>}
    </div>
  )
}

// ================================================================ query history
export function HistoryPage() {
  const nav = useNavigate()
  const h = useAsync(() => api.get<{ queries: HistoryRow[] }>('/api/2.0/sql/history', { limit: 200 }), [])
  return (
    <div className="page">
      <header className="page-head"><h1>Query history</h1><button onClick={h.reload}><Icon name="refresh" size={15} /> Refresh</button></header>
      <ErrorBox error={h.error} />
      {h.loading && !h.data && <Spinner />}
      {h.data && (
        <table className="plain"><thead><tr><th>Status</th><th>Statement</th><th>User</th><th>Rows</th><th>Duration</th><th>Started</th></tr></thead><tbody>
          {h.data.queries.map((q) => (
            <tr key={q.id} className="click" onClick={() => nav(`/sql?q=${encodeURIComponent(q.statement)}`)} title="Open in SQL editor">
              <td><Badge status={q.status} /></td>
              <td className="stmt"><code>{q.statement.length > 140 ? q.statement.slice(0, 140) + '…' : q.statement}</code>{q.error && <div className="err-line">{q.error}</div>}</td>
              <td>{q.principal}</td><td>{q.row_count ?? '—'}</td><td>{q.duration_ms != null ? `${q.duration_ms} ms` : '—'}</td><td>{fmtTime(q.started_at)}</td>
            </tr>
          ))}
          {!h.data.queries.length && <tr><td colSpan={6} className="muted">No queries yet.</td></tr>}
        </tbody></table>
      )}
    </div>
  )
}

// ================================================================ admin
interface Principal { name: string; kind: string; is_admin: number; created_at: string }
interface Audit { id: number; ts: string; principal: string; action: string; securable: string | null; status: string }

export const nice = (n: string) =>
  n.startsWith('connection:') ? `${n.slice(11)} (external database)` : n.startsWith('volume:') ? `${n.slice(7)} (volume)` : n

/** Admin: how each pipeline run went: which node ran which script version, what it read and what it wrote. */
function LineageTab() {
  const runs = useAsync(() => api.get<{ runs: LineageRun[] }>('/api/2.0/lineage/runs', { limit: 50 }), [])
  return (
    <>
      <p className="hint">For every run: the YAML and script versions it used, the node that ran each task, and the tables or external databases it read and wrote.
        Source databases appear as <em>(external database)</em>. Each task links to its log.</p>
      <div className="row"><button onClick={runs.reload}><Icon name="refresh" size={15} /> Refresh</button></div>
      <ErrorBox error={runs.error} />
      {runs.loading && !runs.data && <Spinner />}
      {(runs.data?.runs ?? []).map((r) => (
        <div className="card lineage-run" key={r.id}>
          <div className="row wrap">
            <strong><Link to={`/jobs/${r.job_id}`}>{r.job_name}</Link></strong>
            <Badge status={r.status} />
            <Link to={`/jobs/runs/${r.id}`}>run {r.id.slice(0, 8)}</Link>
            <span className="muted">{r.trigger.toLowerCase()} · as {r.run_as} · {fmtTime(r.started_at ?? r.created_at)}</span>
            {r.yaml_path ? <span className="muted">YAML <code>{r.yaml_path}</code> v{r.yaml_sha}</span> : <span className="muted">defined in the UI</span>}
          </div>
          <table className="plain"><thead><tr><th>Task</th><th>Status</th><th>Ran on</th><th>Script</th><th>Read</th><th>Wrote</th><th /></tr></thead><tbody>
            {r.tasks.map((t) => (
              <tr key={t.task_key}>
                <td>{t.task_key}</td><td><Badge status={t.status} /></td>
                <td>{t.worker ?? '—'}{t.queue && <small> · queue {t.queue}</small>}</td>
                <td>{t.script_path ? <><code>{t.script_path}</code> <small>v{t.script_sha}</small> <Engines names={t.engines} /></> : '—'}</td>
                {t.cells.length ? <>
                  <td>{t.cells.map((c) => <div key={c.cell}><small>cell {c.cell}:</small> {c.reads.map(nice).join(', ') || '—'}</div>)}</td>
                  <td>{t.cells.map((c) => <div key={c.cell}><small>cell {c.cell}:</small> {c.writes.map(nice).join(', ') || '—'}</div>)}</td></> : <>
                  <td>{t.reads.length ? t.reads.map((n) => <div key={n}>{nice(n)}</div>) : <span className="muted">—</span>}</td>
                  <td>{t.writes.length ? t.writes.map((n) => <div key={n}>{nice(n)}</div>) : <span className="muted">—</span>}</td></>}
                <td><Link to={`/jobs/runs/${r.id}`}>log</Link></td>
              </tr>
            ))}
          </tbody></table>
        </div>
      ))}
      {runs.data && !runs.data.runs.length && <p className="muted">No runs yet. Run a job and its lineage appears here.</p>}
    </>
  )
}

export function AdminPage() {
  const [tab, setTab] = useState('Users & audit')
  const people = useAsync(() => api.get<{ principals: Principal[] }>('/api/2.0/principals'), [])
  const audit = useAsync(() => api.get<{ events: Audit[] }>('/api/2.0/audit', { limit: 100 }), [])
  const [name, setName] = useState('')
  const [admin, setAdmin] = useState(false)
  const [group, setGroup] = useState('')
  const [minted, setMinted] = useState<{ user: string; token: string } | null>(null)
  const [err, setErr] = useState<string | null>(null)

  const act = async (fn: () => Promise<unknown>) => { setErr(null); try { await fn(); people.reload(); audit.reload() } catch (e) { setErr(errMsg(e)) } }
  return (
    <div className="page">
      <header className="page-head"><h1>Admin</h1></header>
      <Tabs tabs={['Users & audit', 'Lineage']} active={tab} onChange={setTab} />
      {tab === 'Lineage' ? <LineageTab /> : <>
      <ErrorBox error={err ?? people.error} />
      {minted && (
        <div className="notice">
          <strong>Token for {minted.user}</strong> — copy it now, it is shown only once:
          <pre className="code">{minted.token}</pre>
          <button onClick={() => navigator.clipboard?.writeText(minted.token)}>Copy</button> <button onClick={() => setMinted(null)}>Dismiss</button>
        </div>
      )}
      <h3>Users &amp; groups</h3>
      <div className="row wrap">
        <input placeholder="new user (e.g. alice or alice@corp.com)" value={name} onChange={(e) => setName(e.target.value)} />
        <label className="check"><input type="checkbox" checked={admin} onChange={(e) => setAdmin(e.target.checked)} /> admin</label>
        <button className="primary" disabled={!name} onClick={() => act(async () => { await api.post('/api/2.0/users', { name, is_admin: admin }); setName('') })}>Create user</button>
        <span className="sep" />
        <input placeholder="new group" value={group} onChange={(e) => setGroup(e.target.value)} />
        <button disabled={!group} onClick={() => act(async () => { await api.post('/api/2.0/groups', { name: group }); setGroup('') })}>Create group</button>
      </div>
      <table className="plain"><thead><tr><th>Name</th><th>Kind</th><th>Admin</th><th>Created</th><th /></tr></thead><tbody>
        {(people.data?.principals ?? []).map((p) => (
          <tr key={p.name}><td>{p.name}</td><td>{p.kind.toLowerCase()}</td><td>{p.is_admin ? 'yes' : ''}</td><td>{fmtTime(p.created_at)}</td>
            <td className="actions">{p.kind === 'USER' && <button className="link" onClick={() => act(async () => { const r = await api.post<{ token: string }>('/api/2.0/tokens', { user: p.name, comment: 'created in UI' }); setMinted({ user: p.name, token: r.token }) })}>Create token</button>}</td></tr>
        ))}
      </tbody></table>
      <h3>Audit log</h3>
      <table className="plain"><thead><tr><th>Time</th><th>User</th><th>Action</th><th>Object</th><th>Status</th></tr></thead><tbody>
        {(audit.data?.events ?? []).map((a) => <tr key={a.id}><td>{fmtTime(a.ts)}</td><td>{a.principal}</td><td>{a.action}</td><td>{a.securable}</td><td>{a.status}</td></tr>)}
      </tbody></table>
      </>}
    </div>
  )
}

// ================================================================ login
export function LoginPage({ onLoggedIn }: { onLoggedIn: (me: Me) => void }) {
  const [mode, setMode] = useState<'token' | 'email' | null>(null)
  const [useToken, setUseToken] = useState(false)
  const [tok, setTok] = useState('')
  const [email, setEmail] = useState('')
  const [name, setName] = useState('')
  const [needsName, setNeedsName] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    api.get<{ mode: 'token' | 'email' }>('/api/2.0/auth/config').then((c) => setMode(c.mode)).catch(() => setMode('token'))
  }, [])

  const finish = async () => { onLoggedIn(await api.get<Me>('/api/2.0/me')) }
  const submitToken = async () => {
    setBusy(true); setErr(null); setToken(tok.trim())
    try { await finish() } catch (e) { setToken(null); setErr(errMsg(e)) } finally { setBusy(false) }
  }
  const submitEmail = async () => {
    setBusy(true); setErr(null)
    try {
      const r = await api.post<EmailLoginResult>('/api/2.0/auth/email', { email: email.trim(), ...(needsName ? { name } : {}) })
      if (r.status === 'NEEDS_NAME') { setNeedsName(true); return }
      setToken(r.token ?? null); await finish()
    } catch (e) {
      setToken(null)
      setErr(e instanceof ApiError && e.code === 'NAME_TAKEN' ? e.message : errMsg(e))
    } finally { setBusy(false) }
  }

  if (mode === null) return <div className="empty">Loading…</div>
  const emailForm = mode === 'email' && !useToken
  return (
    <div className="login">
      <div className="login-card">
        <div className="brand"><Logo size={26} /> LiteBricks</div>
        {emailForm ? <>
          <p>{needsName ? 'Welcome! What should we call you?' : 'Sign in with your Gmail address.'}</p>
          <ErrorBox error={err} />
          <input autoFocus={!needsName} type="email" placeholder="you@gmail.com" value={email} disabled={needsName}
            onChange={(e) => setEmail(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && email && !needsName && submitEmail()} aria-label="email" />
          {needsName && <>
            <input autoFocus placeholder="Your name, e.g. Thanh Phat" value={name} maxLength={60} onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && name.trim() && submitEmail()} aria-label="your name" />
            <p className="hint">Your files are stored under <code>Users/{name.trim() ? name.trim().toLowerCase().replace(/\s+/g, '_') : 'your_name'}</code>. Next time we will remember you by your email.</p>
          </>}
          <button className="primary" disabled={!email || busy || (needsName && !name.trim())} onClick={submitEmail}>
            {busy ? 'Please wait…' : needsName ? 'Continue' : 'Sign in'}</button>
          {needsName && <button className="link" onClick={() => { setNeedsName(false); setErr(null) }}>Use a different email</button>}
          <p className="hint">Demo sign-in: the address is not verified, so use it only on a private demo. <button className="link" onClick={() => setUseToken(true)}>Use an access token instead</button></p>
        </> : <>
          <p>Sign in with a personal access token.</p>
          <ErrorBox error={err} />
          <input autoFocus type="password" placeholder="lbt_…" value={tok} onChange={(e) => setTok(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && tok && submitToken()} aria-label="access token" />
          <button className="primary" disabled={!tok || busy} onClick={submitToken}>{busy ? 'Signing in…' : 'Sign in'}</button>
          <p className="hint">On the server, the admin token is in <code>&lt;data dir&gt;/admin_token</code>, or run <code>litebricks token --user admin</code>.
            {mode === 'email' && <> <button className="link" onClick={() => setUseToken(false)}>Back to email sign-in</button></>}</p>
        </>}
      </div>
    </div>
  )
}
