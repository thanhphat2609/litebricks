import { useState } from 'react'
import { api } from '../api'
import Permissions from '../components/Permissions'
import { Badge, Confirm, Empty, errMsg, ErrorBox, fmtTime, KeyValues, Modal, Spinner, Tabs, useAsync } from '../components/ui'
import Icon from '../components/Icon'

interface Conn {
  name: string; connection_type: string; options: Record<string, any>; password_set: boolean
  owner: string; comment: string | null; created_at: string; updated_at: string
}
interface TypeInfo { type: string; port: number | null; label: string; extras: string[] }

export default function ConnectionsPage({ isAdmin }: { isAdmin: boolean }) {
  const list = useAsync(() => api.get<{ connections: Conn[] }>('/api/2.1/unity-catalog/connections'), [])
  const types = useAsync(() => api.get<{ types: TypeInfo[] }>('/api/2.1/unity-catalog/connection-types'), [])
  const [selected, setSelected] = useState<string | null>(null)
  const [form, setForm] = useState<null | 'new' | Conn>(null)
  const conn = list.data?.connections.find((c) => c.name === selected) ?? list.data?.connections[0] ?? null

  return (
    <div className="split">
      <aside className="pane tree-pane">
        <div className="pane-head"><strong>Connections</strong><button className="icon-btn" title="Create connection" onClick={() => setForm('new')}><Icon name="plus" size={16} /></button></div>
        {list.loading && !list.data && <Spinner />}
        <div className="tree">
          {(list.data?.connections ?? []).map((c) => (
            <div key={c.name} className={`node leaf ${conn?.name === c.name ? 'sel' : ''}`}>
              <span className="label" onClick={() => setSelected(c.name)}><Icon name="connection" size={16} /> {c.name} <small>{c.connection_type}</small></span>
            </div>
          ))}
          {list.data && !list.data.connections.length && <div className="node leaf muted">No connections you can use</div>}
        </div>
        <p className="hint pad">A connection stores how to reach an external database. The password is encrypted and never shown again.</p>
      </aside>
      <section className="pane main-pane">
        <ErrorBox error={list.error} />
        {list.data && !conn && <Empty>Create a connection to read from MySQL, SQL Server, PostgreSQL or SQLite in your jobs.</Empty>}
        {conn && <ConnectionView key={conn.name} conn={conn} onEdit={() => setForm(conn)} onDeleted={() => { setSelected(null); list.reload() }} />}
      </section>
      {form && types.data && <ConnectionForm types={types.data.types} isAdmin={isAdmin} existing={form === 'new' ? null : form}
        onClose={() => setForm(null)} onSaved={(n) => { setForm(null); setSelected(n); list.reload() }} />}
    </div>
  )
}

function ConnectionView({ conn, onEdit, onDeleted }: { conn: Conn; onEdit: () => void; onDeleted: () => void }) {
  const [tab, setTab] = useState('Overview')
  const [test, setTest] = useState<null | 'running' | { ok: boolean; message: string; latency_ms?: number }>(null)
  const [del, setDel] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const o = conn.options
  const runTest = async () => {
    setTest('running')
    try { setTest(await api.post(`/api/2.1/unity-catalog/connections/${conn.name}/test`)) } catch (e) { setTest({ ok: false, message: errMsg(e) }) }
  }
  const remove = async () => { try { await api.del(`/api/2.1/unity-catalog/connections/${conn.name}`); onDeleted() } catch (e) { setErr(errMsg(e)); setDel(false) } }
  const snippet = 'SELECT * FROM some_table LIMIT 100'
  return (
    <div className="detail">
      <header className="detail-head"><h2><Icon name="connection" size={20} /> {conn.name} <Badge status={conn.connection_type.toUpperCase()} /></h2>
        <div className="row"><button className="primary" onClick={runTest} disabled={test === 'running'}>{test === 'running' ? <><Spinner /> Testing…</> : 'Test connection'}</button>
          <button onClick={onEdit}>Edit</button><button className="danger" onClick={() => setDel(true)}>Delete</button></div></header>
      <ErrorBox error={err} />
      {test && test !== 'running' && (
        <div className={test.ok ? 'notice' : 'error-box'} role="status"><Icon name={test.ok ? 'check' : 'x'} size={16} /><span>{test.ok ? `${test.message}${test.latency_ms != null ? ` (${test.latency_ms} ms)` : ''}` : test.message}</span></div>
      )}
      <Tabs tabs={['Overview', 'Use in a notebook', 'Permissions']} active={tab} onChange={setTab} />
      {tab === 'Overview' && <KeyValues items={[
        ['Type', conn.connection_type], ['Host', o.host ?? o.path], ['Port', o.port], ['Database', o.database], ['User', o.user],
        ['Password', conn.password_set ? '•••••••• (encrypted)' : 'not set'],
        ...Object.entries(o).filter(([k]) => ['encrypt', 'trust_server_certificate', 'sslmode'].includes(k)).map(([k, v]) => [k, String(v)] as [string, string]),
        ['Owner', conn.owner], ['Comment', conn.comment], ['Updated', fmtTime(conn.updated_at)]]} />}
      {tab === 'Use in a notebook' && <>
        <ol className="steps"><li>Add a <strong>SQL</strong> cell and choose <code>{conn.name}</code> in the list at its top.</li>
          <li>Write a query in the language of that database:<pre className="code">{snippet}</pre></li>
          <li>Give the cell a <strong>result name</strong>, for example <code>orders</code>. Later SQL cells can read it as a table, and Python cells as a Polars frame.</li></ol>
        <p className="hint">Needs <code>USE CONNECTION</code> on this connection. Jobs run as their owner, so the job owner needs that privilege.</p></>}
      {tab === 'Permissions' && <Permissions type="connection" name={conn.name} />}
      {del && <Confirm danger title="Delete connection" message={`Delete connection "${conn.name}"? Jobs that use it will fail until it is recreated.`} onYes={remove} onNo={() => setDel(false)} />}
    </div>
  )
}

function ConnectionForm({ types, isAdmin, existing, onClose, onSaved }: { types: TypeInfo[]; isAdmin: boolean; existing: Conn | null; onClose: () => void; onSaved: (name: string) => void }) {
  const [name, setName] = useState(existing?.name ?? '')
  const [type, setType] = useState(existing?.connection_type ?? 'mysql')
  const o = existing?.options ?? {}
  const [host, setHost] = useState<string>(o.host ?? '')
  const [port, setPort] = useState<string>(o.port != null ? String(o.port) : '')
  const [database, setDatabase] = useState<string>(o.database ?? '')
  const [user, setUser] = useState<string>(o.user ?? '')
  const [path, setPath] = useState<string>(o.path ?? '')
  const [password, setPassword] = useState('')
  const [comment, setComment] = useState(existing?.comment ?? '')
  const [encrypt, setEncrypt] = useState<boolean>(o.encrypt ?? true)
  const [trust, setTrust] = useState<boolean>(o.trust_server_certificate ?? false)
  const [sslmode, setSslmode] = useState<string>(o.sslmode ?? '')
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const info = types.find((t) => t.type === type)!
  const available = types.filter((t) => t.type !== 'sqlite' || isAdmin)

  const save = async () => {
    setBusy(true); setErr(null)
    const options: Record<string, unknown> = type === 'sqlite' ? { path } : { host, port: port ? Number(port) : info.port, database, user }
    if (type === 'sqlserver') { options.encrypt = encrypt; options.trust_server_certificate = trust }
    if (type === 'postgres' && sslmode) options.sslmode = sslmode
    try {
      if (existing) {
        await api.patch(`/api/2.1/unity-catalog/connections/${existing.name}`, { options, comment, ...(password ? { password } : {}) })
        onSaved(existing.name)
      } else {
        const r = await api.post<Conn>('/api/2.1/unity-catalog/connections', { name, connection_type: type, options, password: password || null, comment: comment || null })
        onSaved(r.name)
      }
    } catch (e) { setErr(errMsg(e)) } finally { setBusy(false) }
  }

  return (
    <Modal wide title={existing ? `Edit connection: ${existing.name}` : 'Create connection'} onClose={onClose}>
      <ErrorBox error={err} />
      <div className="row wrap">
        <label className="field grow">Name<input autoFocus={!existing} disabled={!!existing} value={name} onChange={(e) => setName(e.target.value)} placeholder="sales_mysql" /></label>
        <label className="field">Type<select value={type} disabled={!!existing} onChange={(e) => { setType(e.target.value); setPort('') }}>
          {available.map((t) => <option key={t.type} value={t.type}>{t.label}</option>)}</select></label>
      </div>
      {type === 'sqlite' ? (
        <label className="field">File path on the server<input value={path} onChange={(e) => setPath(e.target.value)} placeholder="C:\data\app.db" /></label>
      ) : <>
        <div className="row wrap">
          <label className="field grow">Host<input value={host} onChange={(e) => setHost(e.target.value)} placeholder="db.example.com" /></label>
          <label className="field sm">Port<input type="number" value={port} onChange={(e) => setPort(e.target.value)} placeholder={String(info.port ?? '')} /></label>
        </div>
        <label className="field">Database<input value={database} onChange={(e) => setDatabase(e.target.value)} /></label>
        <div className="row wrap">
          <label className="field grow">User<input value={user} autoComplete="off" onChange={(e) => setUser(e.target.value)} /></label>
          <label className="field grow">Password{existing ? ' (leave blank to keep)' : ''}<input type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} /></label>
        </div>
        {type === 'sqlserver' && <div className="row"><label className="check"><input type="checkbox" checked={encrypt} onChange={(e) => setEncrypt(e.target.checked)} /> Encrypt connection</label>
          <label className="check"><input type="checkbox" checked={trust} onChange={(e) => setTrust(e.target.checked)} /> Trust server certificate</label></div>}
        {type === 'postgres' && <label className="field sm">SSL mode<select value={sslmode} onChange={(e) => setSslmode(e.target.value)}>
          <option value="">default</option>{['disable', 'prefer', 'require', 'verify-ca', 'verify-full'].map((m) => <option key={m}>{m}</option>)}</select></label>}
      </>}
      <label className="field">Comment (optional)<input value={comment} onChange={(e) => setComment(e.target.value)} /></label>
      <p className="hint">Use a database account with the minimum rights you need (read-only if you only pull data). The password is encrypted at rest and is never returned by the API.</p>
      <div className="row end"><button onClick={onClose}>Cancel</button>
        <button className="primary" disabled={busy || !name || (type === 'sqlite' ? !path : !host || !database || !user)} onClick={save}>{existing ? 'Save' : 'Create'}</button></div>
    </Modal>
  )
}
