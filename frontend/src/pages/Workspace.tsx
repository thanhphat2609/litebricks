import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, Me, WsObject } from '../api'
import CodeEditor from '../components/CodeEditor'
import { Confirm, Empty, errMsg, ErrorBox, Modal } from '../components/ui'
import Icon from '../components/Icon'

const langOf = (p: string) => {
  const ext = p.slice(p.lastIndexOf('.') + 1).toLowerCase()
  return ({ py: 'python', sql: 'sql', md: 'markdown', yml: 'yaml', yaml: 'yaml', json: 'json' } as Record<string, string>)[ext] ?? 'plaintext'
}
const isYaml = (p: string | null) => !!p && /\.ya?ml$/i.test(p)
const parentOf = (p: string) => (p.includes('/') ? p.slice(0, p.lastIndexOf('/')) : '')
const TEMPLATE = `import litebricks as lb

# Read with DuckDB SQL (returns a Polars DataFrame) ...
df = lb.sql("SELECT 1 AS id, 'hello' AS msg")

# ... or lazily with Polars:  lf = lb.table("main.default.some_table")
# Parameters set on the job:  day = lb.param("day", "2024-01-01")

lb.write_table(df, "main.default.hello_job", mode="overwrite")
print("wrote", df.height, "rows")
`

const yamlTemplate = (home: string) => `# A pipeline: this file is the source of truth for the job. Save, then press "Sync as job".
name: my_pipeline
description: What this pipeline does
# schedule:
#   cron: "0 2 * * *"
#   timezone: UTC
#   paused: true
tasks:
  - key: first_task
    file: ${home}/first_task.py
  - key: second_task
    file: ${home}/second_task.py
    depends_on: [first_task]
    retries: 1
`

export default function WorkspacePage({ me }: { me: Me }) {
  const nav = useNavigate()
  const [dirs, setDirs] = useState<Record<string, WsObject[]>>({})
  const [open, setOpen] = useState<Record<string, boolean>>({ '': true })
  const [current, setCurrent] = useState<string | null>(null)
  const [content, setContent] = useState('')
  const [saved, setSaved] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [dialog, setDialog] = useState<null | 'file' | 'folder' | 'rename' | 'job' | 'delete'>(null)
  const [input, setInput] = useState('')
  const contentRef = useRef(content)
  const currentRef = useRef(current)
  contentRef.current = content
  currentRef.current = current

  const load = useCallback(async (path: string) => {
    try {
      const r = await api.get<{ objects: WsObject[] }>('/api/2.0/workspace/list', { path })
      setDirs((d) => ({ ...d, [path]: r.objects })); setErr(null)
    } catch (e) { setErr(errMsg(e)) }
  }, [])

  useEffect(() => {
    load('')
    // open the user's home folder by default
    const parts = me.home.split('/')
    const chain = parts.map((_, i) => parts.slice(0, i + 1).join('/'))
    setOpen((o) => ({ ...o, ...Object.fromEntries(chain.map((c) => [c, true])) }))
    chain.forEach((c) => load(c))
  }, [load, me.home])

  const toggle = (p: string) => { const next = !open[p]; setOpen((o) => ({ ...o, [p]: next })); if (next) load(p) }

  const openFile = async (p: string) => {
    if (current && content !== saved && !window.confirm('Discard unsaved changes?')) return
    try {
      const f = await api.get<{ content: string }>('/api/2.0/workspace/file', { path: p })
      setCurrent(p); setContent(f.content); setSaved(f.content); setErr(null); setMsg(null)
    } catch (e) { setErr(errMsg(e)) }
  }

  const [jobId, setJobId] = useState<string | null>(null)
  const save = async (): Promise<boolean> => {
    const p = currentRef.current
    if (!p) return false
    const text = contentRef.current
    try { await api.put('/api/2.0/workspace/file', { path: p, content: text, overwrite: true }); setSaved(text); setMsg('Saved'); setErr(null); return true }
    catch (e) { setErr(errMsg(e)); return false }
  }
  // YAML pipelines: validate only, or save + create/update the job defined by the file
  const yamlAction = async (sync: boolean) => {
    if (!current) return
    setErr(null); setMsg(null); setJobId(null)
    try {
      if (sync) {
        if (contentRef.current !== saved && !(await save())) return
        const r = await api.post<{ created: boolean; job: { id: string; name: string } }>('/api/2.1/jobs/yaml/sync', { path: current })
        setMsg(`${r.created ? 'Created' : 'Updated'} job "${r.job.name}" from this file`); setJobId(r.job.id)
      } else {
        await api.post('/api/2.1/jobs/yaml/validate', { content: contentRef.current }); setMsg('YAML is valid')
      }
    } catch (e) { setErr(errMsg(e)) }
  }

  const baseDir = current ? parentOf(current) : me.home
  const submit = async () => {
    setErr(null)
    try {
      if (dialog === 'file') {
        const path = input.includes('/') ? input : `${baseDir}/${input}`
        await api.put('/api/2.0/workspace/file', { path, content: path.endsWith('.py') ? TEMPLATE : isYaml(path) ? yamlTemplate(me.home + '/etl') : '', overwrite: false })
        await load(parentOf(path)); setOpen((o) => ({ ...o, [parentOf(path)]: true })); setDialog(null); await openFile(path)
      } else if (dialog === 'folder') {
        const path = input.includes('/') ? input : `${baseDir}/${input}`
        await api.post('/api/2.0/workspace/mkdirs', { path }); await load(parentOf(path)); setOpen((o) => ({ ...o, [parentOf(path)]: true })); setDialog(null)
      } else if (dialog === 'rename' && current) {
        const dest = input.includes('/') ? input : `${parentOf(current)}/${input}`
        await api.post('/api/2.0/workspace/move', { source: current, destination: dest })
        await Promise.all([load(parentOf(current)), load(parentOf(dest))]); setCurrent(dest); setDialog(null)
      } else if (dialog === 'job' && current) {
        const job = await api.post<{ id: string }>('/api/2.1/jobs', { name: input, tasks: [{ task_key: 'main', file_path: current }] })
        setDialog(null); nav(`/jobs/${job.id}`)
      }
    } catch (e) { setErr(errMsg(e)) }
  }

  const remove = async () => {
    if (!current) return
    try { await api.del('/api/2.0/workspace', { path: current }); await load(parentOf(current)); setCurrent(null); setContent(''); setSaved(''); setDialog(null) }
    catch (e) { setErr(errMsg(e)); setDialog(null) }
  }

  const renderDir = (path: string, depth: number): React.ReactNode =>
    (dirs[path] ?? []).map((o) => (
      <div key={o.path}>
        <div className={`node ${current === o.path ? 'sel' : ''}`} style={{ paddingLeft: 6 + depth * 14 }}>
          {o.type === 'DIRECTORY'
            ? <><button className="chev" onClick={() => toggle(o.path)}><Icon name={open[o.path] ? 'chevronDown' : 'chevronRight'} size={14} /></button><span className="label" onClick={() => toggle(o.path)}><Icon name="workspace" size={16} /> {o.name}</span></>
            : <><span className="chev" /><span className="label" onClick={() => openFile(o.path)}><Icon name={o.name.endsWith('.py') ? 'python' : 'file'} size={16} /> {o.name}</span></>}
        </div>
        {o.type === 'DIRECTORY' && open[o.path] && renderDir(o.path, depth + 1)}
      </div>
    ))

  const dirty = current !== null && content !== saved
  return (
    <div className="split">
      <aside className="pane tree-pane">
        <div className="pane-head"><strong>Workspace</strong>
          <span><button className="icon-btn" title="New file" onClick={() => { setInput(''); setDialog('file') }}><Icon name="filePlus" size={17} /></button>
            <button className="icon-btn" title="New folder" onClick={() => { setInput(''); setDialog('folder') }}><Icon name="folderPlus" size={17} /></button>
            <button className="icon-btn" title="Refresh" onClick={() => Object.keys(dirs).forEach(load)}><Icon name="refresh" size={16} /></button></span></div>
        <div className="tree">{renderDir('', 0)}{!dirs[''] && <div className="node leaf muted">loading…</div>}</div>
        <p className="hint pad">Your folder: <code>{me.home}</code>{!me.is_admin && ' (you can only access your own folder)'}</p>
      </aside>
      <section className="pane main-pane editor-pane">
        {!current ? <Empty>Open a file, or create a <code>.py</code> file to run as a job.<br /><br /><button className="primary" onClick={() => { setInput(''); setDialog('file') }}>New Python file</button></Empty> : (
          <>
            <div className="toolbar">
              <code className="path">{current}{dirty ? ' ●' : ''}</code>
              <span className="grow" />
              {msg && !dirty && <span className="ok-text">{msg}{jobId && <> — <a href={`/jobs/${jobId}`} onClick={(e) => { e.preventDefault(); nav(`/jobs/${jobId}`) }}>open job</a></>}</span>}
              <button className="primary" disabled={!dirty} onClick={save} title="Ctrl+S">Save</button>
              {isYaml(current) && <><button onClick={() => yamlAction(false)}>Validate</button><button className="primary" onClick={() => yamlAction(true)} title="Create or update the job defined by this file">Sync as job</button></>}
              {current.endsWith('.py') && <button onClick={() => { setInput(current.split('/').pop()!.replace(/\.py$/, '')); setDialog('job') }}>Create job…</button>}
              <button onClick={() => { setInput(current.split('/').pop()!); setDialog('rename') }}>Rename</button>
              <button className="danger" onClick={() => setDialog('delete')}>Delete</button>
            </div>
            <ErrorBox error={err} />
            <div className="editor-fill"><CodeEditor key={current} value={content} onChange={setContent} language={langOf(current)} onSave={save} /></div>
          </>
        )}
        {!current && <ErrorBox error={err} />}
      </section>
      {(dialog === 'file' || dialog === 'folder' || dialog === 'rename' || dialog === 'job') && (
        <Modal title={{ file: 'New file', folder: 'New folder', rename: 'Rename / move', job: 'Create job from file' }[dialog]} onClose={() => setDialog(null)}>
          <ErrorBox error={err} />
          <label className="field">{dialog === 'job' ? 'Job name' : 'Name or full path'}
            <input autoFocus value={input} onChange={(e) => setInput(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && input && submit()}
              placeholder={dialog === 'file' ? 'etl/load_orders.py  or  jobs/daily.yaml' : dialog === 'folder' ? 'etl' : ''} /></label>
          {(dialog === 'file' || dialog === 'folder') && <p className="hint">Relative names are created in <code>{baseDir || '/'}</code>.</p>}
          <div className="row end"><button onClick={() => setDialog(null)}>Cancel</button><button className="primary" disabled={!input} onClick={submit}>{dialog === 'job' ? 'Create job' : 'OK'}</button></div>
        </Modal>
      )}
      {dialog === 'delete' && <Confirm danger title="Delete file" message={`Delete "${current}"?`} onYes={remove} onNo={() => setDialog(null)} />}
    </div>
  )
}
