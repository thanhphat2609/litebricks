import { api, Me, WsObject } from '../../api'

export const ACTIVE = ['PENDING', 'RUNNING']

/** A notebook without its ending; other files as they are. */
export const fileLabel = (path: string) => path.split('/').pop()!.replace(/\.nb\.py$/, '')

/** Which engines ran the cells of a notebook task ("DuckDB,Polars"). */
export function Engines({ names }: { names: string | null }) {
  if (!names) return null
  return <span className="engines">{names.split(',').map((n) => <span key={n} className={`engine ${n.toLowerCase()}`}>{n}</span>)}</span>
}

/** Collect .py files under the user's visible workspace (admin: everything; others: their home). */
export async function listPyFiles(me: Me): Promise<string[]> {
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
