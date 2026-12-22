import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, CatalogInfo, ColumnInfo, Me, SchemaInfo, TableDetail, TableInfo, VolumeInfo, QueryResult } from '../api'
import CatalogTree, { Selection } from '../components/CatalogTree'
import Permissions from '../components/Permissions'
import {
  Badge, Confirm, DataGrid, Empty, errMsg, ErrorBox, fmtBytes, fmtTime, KeyValues, Modal, Spinner, Tabs, useAsync,
} from '../components/ui'
import { fileLabel } from './jobs/shared'
import { nice } from './Misc'
import Icon from '../components/Icon'

export default function CatalogPage({ me }: { me: Me }) {
  const isAdmin = me.is_admin
  const [sel, setSel] = useState<Selection | null>(isAdmin ? null : { kind: 'catalog', name: me.database })
  const [refresh, setRefresh] = useState(0)
  const [create, setCreate] = useState<null | { kind: 'catalog' | 'schema' | 'volume'; parent?: string }>(null)
  const bump = () => setRefresh((n) => n + 1)

  return (
    <div className="split">
      <aside className="pane tree-pane">
        <div className="pane-head">
          <strong>Catalog</strong>
          <span>
            <button className="icon-btn" title="Refresh" onClick={bump}><Icon name="refresh" size={16} /></button>
            {isAdmin && <button className="icon-btn" title="Create catalog" onClick={() => setCreate({ kind: 'catalog' })}><Icon name="plus" size={16} /></button>}
          </span>
        </div>
        <CatalogTree selected={sel} onSelect={setSel} refreshKey={refresh} mine={isAdmin ? undefined : me.database} />
      </aside>
      <section className="pane main-pane">
        {!sel && <Empty>Select a catalog, schema, table or volume to see its details.</Empty>}
        {sel?.kind === 'catalog' && <CatalogView key={sel.name} name={sel.name} onSelect={setSel} onCreate={(k) => setCreate({ kind: k, parent: sel.name })}
          onDeleted={() => { setSel(null); bump() }} />}
        {sel?.kind === 'schema' && <SchemaView key={sel.name} name={sel.name} onSelect={setSel} onCreate={(k) => setCreate({ kind: k, parent: sel.name })}
          onDeleted={() => { setSel(null); bump() }} />}
        {sel?.kind === 'table' && <TableView key={sel.name} name={sel.name} onSelect={setSel} onDeleted={() => { setSel(null); bump() }} />}
        {sel?.kind === 'volume' && <VolumeView key={sel.name} name={sel.name} onDeleted={() => { setSel(null); bump() }} />}
      </section>
      {create && <CreateDialog {...create} onClose={() => setCreate(null)} onDone={(s) => { setCreate(null); bump(); s && setSel(s) }} />}
    </div>
  )
}

// ---------------------------------------------------------------- create dialog
function CreateDialog({ kind, parent, onClose, onDone }: { kind: 'catalog' | 'schema' | 'volume'; parent?: string; onClose: () => void; onDone: (s?: Selection) => void }) {
  const [name, setName] = useState('')
  const [comment, setComment] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const submit = async () => {
    setBusy(true); setErr(null)
    try {
      if (kind === 'catalog') { await api.post('/api/2.1/unity-catalog/catalogs', { name, comment: comment || null }); onDone({ kind: 'catalog', name: name.toLowerCase() }) }
      else if (kind === 'schema') { await api.post('/api/2.1/unity-catalog/schemas', { catalog_name: parent, name, comment: comment || null }); onDone({ kind: 'schema', name: `${parent}.${name.toLowerCase()}` }) }
      else { await api.post('/api/2.1/unity-catalog/volumes', { name: `${parent}.${name}`, comment: comment || null }); onDone({ kind: 'volume', name: `${parent}.${name.toLowerCase()}` }) }
    } catch (e) { setErr(errMsg(e)) } finally { setBusy(false) }
  }
  return (
    <Modal title={`Create ${kind}${parent ? ` in ${parent}` : ''}`} onClose={onClose}>
      <ErrorBox error={err} />
      <label className="field">Name<input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="letters, digits, underscores" onKeyDown={(e) => e.key === 'Enter' && name && submit()} /></label>
      <label className="field">Comment (optional)<input value={comment} onChange={(e) => setComment(e.target.value)} /></label>
      <div className="row end"><button onClick={onClose}>Cancel</button><button className="primary" disabled={!name || busy} onClick={submit}>Create</button></div>
    </Modal>
  )
}

// ---------------------------------------------------------------- catalog
function CatalogView({ name, onSelect, onCreate, onDeleted }: { name: string; onSelect: (s: Selection) => void; onCreate: (k: 'schema') => void; onDeleted: () => void }) {
  const [tab, setTab] = useState('Schemas')
  const info = useAsync(() => api.get<CatalogInfo>(`/api/2.1/unity-catalog/catalogs/${name}`), [name])
  const schemas = useAsync(() => api.get<{ schemas: SchemaInfo[] }>('/api/2.1/unity-catalog/schemas', { catalog_name: name }), [name])
  const [del, setDel] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const remove = async () => {
    try { await api.del(`/api/2.1/unity-catalog/catalogs/${name}`, { force: true }); onDeleted() } catch (e) { setErr(errMsg(e)); setDel(false) }
  }
  return (
    <div className="detail">
      <header className="detail-head"><h2><Icon name="catalog" size={20} /> {name}</h2><div className="row"><button onClick={() => onCreate('schema')}>Create schema</button><button className="danger" onClick={() => setDel(true)}>Delete</button></div></header>
      <ErrorBox error={info.error ?? err} />
      <Tabs tabs={['Schemas', 'Overview', 'Permissions']} active={tab} onChange={setTab} />
      {tab === 'Overview' && info.data && <KeyValues items={[['Owner', info.data.owner], ['Comment', info.data.comment], ['Created', fmtTime(info.data.created_at)], ['Updated', fmtTime(info.data.updated_at)]]} />}
      {tab === 'Schemas' && (
        <table className="plain"><thead><tr><th>Schema</th><th>Owner</th><th>Comment</th></tr></thead><tbody>
          {(schemas.data?.schemas ?? []).map((s) => <tr key={s.full_name} className="click" onClick={() => onSelect({ kind: 'schema', name: s.full_name })}><td>{s.name}</td><td>{s.owner}</td><td>{s.comment}</td></tr>)}
          {schemas.data && !schemas.data.schemas.length && <tr><td colSpan={3} className="muted">No schemas yet.</td></tr>}
        </tbody></table>
      )}
      {tab === 'Permissions' && <Permissions type="catalog" name={name} />}
      {del && <Confirm danger title="Delete catalog" message={`Delete catalog "${name}" and everything inside it (tables, volumes, data)? This cannot be undone.`} onYes={remove} onNo={() => setDel(false)} />}
    </div>
  )
}

// ---------------------------------------------------------------- schema
function SchemaView({ name, onSelect, onCreate, onDeleted }: { name: string; onSelect: (s: Selection) => void; onCreate: (k: 'volume') => void; onDeleted: () => void }) {
  const [c, s] = name.split('.')
  const [tab, setTab] = useState('Tables')
  const info = useAsync(() => api.get<SchemaInfo>(`/api/2.1/unity-catalog/schemas/${name}`), [name])
  const tables = useAsync(() => api.get<{ tables: TableInfo[] }>('/api/2.1/unity-catalog/tables', { catalog_name: c, schema_name: s }), [name])
  const vols = useAsync(() => api.get<{ volumes: VolumeInfo[] }>('/api/2.1/unity-catalog/volumes', { catalog_name: c, schema_name: s }), [name])
  const [del, setDel] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const remove = async () => {
    try { await api.del(`/api/2.1/unity-catalog/schemas/${name}`, { force: true }); onDeleted() } catch (e) { setErr(errMsg(e)); setDel(false) }
  }
  return (
    <div className="detail">
      <header className="detail-head"><h2><Icon name="schema" size={20} /> {name}</h2><div className="row"><button onClick={() => onCreate('volume')}>Create volume</button><button className="danger" onClick={() => setDel(true)}>Delete</button></div></header>
      <ErrorBox error={info.error ?? err} />
      {info.data && <KeyValues items={[['Owner', info.data.owner], ['Comment', info.data.comment], ['Created', fmtTime(info.data.created_at)]]} />}
      <Tabs tabs={['Tables', 'Volumes', 'Permissions']} active={tab} onChange={setTab} />
      {tab === 'Tables' && (
        <table className="plain"><thead><tr><th>Name</th><th>Type</th><th>Owner</th><th>Updated</th></tr></thead><tbody>
          {(tables.data?.tables ?? []).map((t) => <tr key={t.full_name} className="click" onClick={() => onSelect({ kind: 'table', name: t.full_name, tableType: t.table_type })}><td>{t.name}</td><td><Badge status={t.table_type} /></td><td>{t.owner}</td><td>{fmtTime(t.updated_at)}</td></tr>)}
          {tables.data && !tables.data.tables.length && <tr><td colSpan={4} className="muted">No tables. Create one in the SQL editor: <code>CREATE TABLE {name}.my_table AS SELECT …</code></td></tr>}
        </tbody></table>
      )}
      {tab === 'Volumes' && (
        <table className="plain"><thead><tr><th>Name</th><th>Type</th><th>Owner</th></tr></thead><tbody>
          {(vols.data?.volumes ?? []).map((v) => <tr key={v.full_name} className="click" onClick={() => onSelect({ kind: 'volume', name: v.full_name })}><td>{v.name}</td><td><Badge status={v.volume_type} /></td><td>{v.owner}</td></tr>)}
          {vols.data && !vols.data.volumes.length && <tr><td colSpan={3} className="muted">No volumes.</td></tr>}
        </tbody></table>
      )}
      {tab === 'Permissions' && <Permissions type="schema" name={name} />}
      {del && <Confirm danger title="Delete schema" message={`Delete schema "${name}" and all its tables and volumes? This cannot be undone.`} onYes={remove} onNo={() => setDel(false)} />}
    </div>
  )
}

// ---------------------------------------------------------------- table
function TableView({ name, onSelect, onDeleted }: { name: string; onSelect: (s: Selection) => void; onDeleted: () => void }) {
  const nav = useNavigate()
  const [tab, setTab] = useState('Columns')
  const t = useAsync(() => api.get<TableDetail>(`/api/2.1/unity-catalog/tables/${name}`), [name])
  const [del, setDel] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const remove = async () => { try { await api.del(`/api/2.1/unity-catalog/tables/${name}`); onDeleted() } catch (e) { setErr(errMsg(e)); setDel(false) } }
  const d = t.data
  const tabs = ['Columns', 'Sample data', ...(d?.table_type === 'VIEW' ? ['Definition'] : ['History']), 'Lineage', 'Permissions', 'Details']
  return (
    <div className="detail">
      <header className="detail-head">
        <h2><Icon name={d?.table_type === 'VIEW' ? 'view' : 'table'} size={20} /> {name} {d && <Badge status={d.table_type} />}</h2>
        <div className="row">
          <button className="primary" onClick={() => nav(`/sql?q=${encodeURIComponent(`SELECT * FROM ${name} LIMIT 100`)}`)}>Open in SQL editor</button>
          <button className="danger" onClick={() => setDel(true)}>Drop</button>
        </div>
      </header>
      <ErrorBox error={t.error ?? err} />
      {t.loading && !d && <Spinner />}
      {d && <>
        {d.comment && <p className="hint">{d.comment}</p>}
        <Tabs tabs={tabs} active={tabs.includes(tab) ? tab : 'Columns'} onChange={setTab} />
        {tab === 'Columns' && <Columns cols={d.columns} />}
        {tab === 'Sample data' && <Sample name={name} />}
        {tab === 'History' && <History name={name} />}
        {tab === 'Definition' && <pre className="code">{d.view_definition}</pre>}
        {tab === 'Lineage' && <Lineage name={name} onSelect={onSelect} />}
        {tab === 'Permissions' && <Permissions type="table" name={name} />}
        {tab === 'Details' && <KeyValues items={[
          ['Owner', d.owner], ['Type', d.table_type], ['Location', d.storage_location && <code>{d.storage_location}</code>],
          ['Delta version', d.version], ['Files', d.num_files], ['Size', fmtBytes(d.size_bytes)],
          ['Created', fmtTime(d.created_at)], ['Updated', fmtTime(d.updated_at)]]} />}
      </>}
      {del && <Confirm danger title="Drop table" message={d?.table_type === 'EXTERNAL' ? `Unregister "${name}"? The external data files are kept.` : `Drop "${name}"${d?.table_type === 'MANAGED' ? ' and delete its data' : ''}? This cannot be undone.`} onYes={remove} onNo={() => setDel(false)} />}
    </div>
  )
}

function Columns({ cols }: { cols: ColumnInfo[] }) {
  return (
    <table className="plain"><thead><tr><th>#</th><th>Column</th><th>Type</th><th>Nullable</th></tr></thead><tbody>
      {cols.map((c) => <tr key={c.name}><td>{c.position + 1}</td><td>{c.name}</td><td><code>{c.type}</code></td><td>{c.nullable ? 'yes' : 'no'}</td></tr>)}
    </tbody></table>
  )
}

function Sample({ name }: { name: string }) {
  const r = useAsync(() => api.get<QueryResult>(`/api/2.1/unity-catalog/tables/${name}/preview`, { limit: 100 }), [name])
  if (r.loading && !r.data) return <Spinner />
  return <><ErrorBox error={r.error} />{r.data && <DataGrid columns={r.data.columns} rows={r.data.rows} />}{r.data && !r.data.rows.length && <Empty>The table is empty.</Empty>}</>
}

function History({ name }: { name: string }) {
  const h = useAsync(() => api.get<{ history: { version: number; timestamp: string; operation: string; metrics: Record<string, unknown> | null }[] }>(`/api/2.1/unity-catalog/tables/${name}/history`), [name])
  return (
    <>
      <ErrorBox error={h.error} />
      <table className="plain"><thead><tr><th>Version</th><th>Time</th><th>Operation</th><th>Metrics</th></tr></thead><tbody>
        {(h.data?.history ?? []).map((x) => <tr key={x.version}><td>{x.version}</td><td>{fmtTime(x.timestamp)}</td><td>{x.operation}</td><td className="muted small">{x.metrics ? Object.entries(x.metrics).slice(0, 4).map(([k, v]) => `${k}=${v}`).join(', ') : ''}</td></tr>)}
      </tbody></table>
      <p className="hint">Query an old version with <code>SELECT * FROM {name} VERSION AS OF 0</code>, or roll back with <code>RESTORE TABLE {name} TO VERSION AS OF 0</code>.</p>
    </>
  )
}

interface Edge { name: string; entity_type: string; path: string | null; cell: string | null }
const via = (e: Edge) => (e.path ? `${fileLabel(e.path)}${e.cell ? `, cell ${e.cell}` : ''}` : e.entity_type)

function Lineage({ name, onSelect }: { name: string; onSelect: (s: Selection) => void }) {
  const l = useAsync(() => api.get<{ upstream: Edge[]; downstream: Edge[] }>(`/api/2.1/unity-catalog/tables/${name}/lineage`), [name])
  const list = (title: string, items: Edge[]) => (
    <div className="lineage-col"><h4>{title}</h4>
      {items.map((i) => {
        const table = !/^(connection|volume):/.test(i.name)
        return <div key={`${i.name} ${i.entity_type}`} className={`chip ${table ? 'click' : ''}`} title={i.path ?? undefined}
          onClick={() => table && onSelect({ kind: 'table', name: i.name, tableType: 'MANAGED' })}>{nice(i.name)} <small>via {via(i)}</small></div>
      })}
      {!items.length && <span className="muted">none recorded</span>}
    </div>
  )
  return (
    <>
      <ErrorBox error={l.error} />
      {l.data && <div className="lineage">{list('Upstream (reads from)', l.data.upstream)}<div className="chip self">{name}</div>{list('Downstream (feeds)', l.data.downstream)}</div>}
      <p className="hint">Lineage is captured by itself from SQL and from notebooks, also through Python cells. Only tables you can read are shown.</p>
    </>
  )
}

// ---------------------------------------------------------------- volume
function VolumeView({ name, onDeleted }: { name: string; onDeleted: () => void }) {
  const root = `/Volumes/${name.replace(/\./g, '/')}`
  const [path, setPath] = useState(root)
  const [tab, setTab] = useState('Files')
  const files = useAsync(() => api.get<{ files: { name: string; path: string; type: string; size: number | null }[] }>('/api/2.0/fs/list', { path }), [path])
  const [err, setErr] = useState<string | null>(null)
  const [del, setDel] = useState(false)
  const [busy, setBusy] = useState(false)
  const upload = async (f: File | undefined) => {
    if (!f) return
    setBusy(true); setErr(null)
    try { await api.upload(`${path}/${f.name}`, f); files.reload() } catch (e) { setErr(errMsg(e)) } finally { setBusy(false) }
  }
  const remove = async () => { try { await api.del(`/api/2.1/unity-catalog/volumes/${name}`); onDeleted() } catch (e) { setErr(errMsg(e)); setDel(false) } }
  const up = () => setPath((p) => (p.length > root.length ? p.slice(0, p.lastIndexOf('/')) : p))
  return (
    <div className="detail">
      <header className="detail-head"><h2><Icon name="volume" size={20} /> {name}</h2><button className="danger" onClick={() => setDel(true)}>Delete</button></header>
      <Tabs tabs={['Files', 'Permissions']} active={tab} onChange={setTab} />
      {tab === 'Files' && <>
        <div className="row"><code className="path">{path}</code>
          <button onClick={up} disabled={path === root}><Icon name="arrowUp" size={14} /> Up</button>
          <label className="button">{busy ? 'Uploading…' : 'Upload file'}<input type="file" hidden disabled={busy} onChange={(e) => { upload(e.target.files?.[0]); e.target.value = '' }} /></label>
        </div>
        <ErrorBox error={files.error ?? err} />
        <table className="plain"><thead><tr><th>Name</th><th>Size</th><th /></tr></thead><tbody>
          {(files.data?.files ?? []).map((f) => (
            <tr key={f.path}>
              <td>{f.type === 'DIRECTORY' ? <button className="link" onClick={() => setPath(f.path)}><Icon name="workspace" size={16} /> {f.name}</button> : <><Icon name="file" size={16} /> {f.name}</>}</td>
              <td>{fmtBytes(f.size)}</td>
              <td className="actions">
                {f.type === 'FILE' && <button className="link" onClick={() => api.download(f.path, f.name).catch((e) => setErr(errMsg(e)))}>Download</button>}
                <button className="link danger-text" onClick={() => api.del('/api/2.0/fs', { path: f.path }).then(files.reload).catch((e) => setErr(errMsg(e)))}>Delete</button>
              </td>
            </tr>
          ))}
          {files.data && !files.data.files.length && <tr><td colSpan={3} className="muted">Empty. Upload a CSV, then in SQL: <code>CREATE TABLE … AS SELECT * FROM read_csv('{path}/file.csv')</code></td></tr>}
        </tbody></table>
      </>}
      {tab === 'Permissions' && <Permissions type="volume" name={name} />}
      {del && <Confirm danger title="Delete volume" message={`Delete volume "${name}" and all files in it?`} onYes={remove} onNo={() => setDel(false)} />}
    </div>
  )
}
