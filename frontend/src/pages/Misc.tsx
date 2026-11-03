import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, HistoryRow, Me, setToken } from '../api'
import { Badge, errMsg, ErrorBox, fmtTime, KeyValues, Spinner, useAsync } from '../components/ui'
import Icon, { Logo } from '../components/Icon'

// ================================================================ compute
interface Engine { name: string; role: string; version: string; threads?: number; memory_limit?: string; query_timeout_seconds?: number }
interface ComputeInfo { engines: Engine[]; python: string; platform: string; max_parallel_runs: number; active_runs: number; data_home: string | null }

export function ComputePage() {
  const c = useAsync(() => api.get<ComputeInfo>('/api/2.0/compute'), [])
  return (
    <div className="page">
      <header className="page-head"><h1>Compute</h1></header>
      <p className="hint">LiteBricks is single-node: there are no clusters to start. SQL runs on <strong>DuckDB</strong> inside this server (the "SQL warehouse"), and job scripts use <strong>Polars</strong> and DuckDB through the SDK. Both are always on.</p>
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
        <KeyValues items={[['Python', c.data.python], ['Platform', c.data.platform], ['Parallel job runs', c.data.max_parallel_runs],
          ['Active runs now', c.data.active_runs], ['Data directory', c.data.data_home && <code>{c.data.data_home}</code>]]} />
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

export function AdminPage() {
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
    </div>
  )
}

// ================================================================ login
export function LoginPage({ onLoggedIn }: { onLoggedIn: (me: Me) => void }) {
  const [tok, setTok] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const submit = async () => {
    setBusy(true); setErr(null); setToken(tok.trim())
    try { onLoggedIn(await api.get<Me>('/api/2.0/me')) } catch (e) { setToken(null); setErr(errMsg(e)) } finally { setBusy(false) }
  }
  return (
    <div className="login">
      <div className="login-card">
        <div className="brand"><Logo size={26} /> LiteBricks</div>
        <p>Sign in with a personal access token.</p>
        <ErrorBox error={err} />
        <input autoFocus type="password" placeholder="lbt_…" value={tok} onChange={(e) => setTok(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && tok && submit()} aria-label="access token" />
        <button className="primary" disabled={!tok || busy} onClick={submit}>{busy ? 'Signing in…' : 'Sign in'}</button>
        <p className="hint">On the server, the admin token is in <code>&lt;data dir&gt;/admin_token</code>, or run <code>litebricks token --user admin</code>.</p>
      </div>
    </div>
  )
}
