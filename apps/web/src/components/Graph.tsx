import { ReactNode } from "react";

interface Node {
  task_key: string;
  depends_on: string[];
}
interface Props<T extends Node> {
  tasks: T[];
  render: (t: T) => ReactNode;
  selected?: string | null;
  onSelect?: (key: string) => void;
  canSelect?: (key: string) => boolean;
  statusOf?: (key: string) => string | undefined;
  height?: number; // of one box
  label?: string;
}

const W = 184,
  GAP_X = 40,
  GAP_Y = 14;

/** Column of each task: one after the last task it depends on. A cycle (while editing) does not hang the page. */
function columns(tasks: Node[]): Record<string, number> {
  const by = Object.fromEntries(tasks.map((t) => [t.task_key, t]));
  const depth: Record<string, number> = {};
  const visit = (k: string, seen: string[]): number => {
    if (depth[k] !== undefined) return depth[k];
    if (!by[k] || seen.includes(k)) return -1;
    return (depth[k] = Math.max(-1, ...by[k].depends_on.map((d) => visit(d, [...seen, k]))) + 1);
  };
  tasks.forEach((t) => visit(t.task_key, []));
  return depth;
}

/** Boxes from left to right with a line for every dependency: the tasks of a job, or the lineage of a table. */
export default function Graph<T extends Node>({
  tasks,
  render,
  selected,
  onSelect,
  canSelect,
  statusOf,
  height: H = 64,
  label = "Task graph",
}: Props<T>) {
  const depth = columns(tasks);
  const used: number[] = [];
  const at: Record<string, { x: number; y: number }> = {};
  // tasks of one column are ordered by the average height of what they depend on, so lines cross less
  for (let col = 0; col <= Math.max(0, ...Object.values(depth)); col++) {
    const here = tasks.filter((t) => depth[t.task_key] === col);
    const mean = (t: T) => {
      const ys = t.depends_on.map((d) => at[d]?.y).filter((y) => y !== undefined);
      return ys.length ? ys.reduce((a, b) => a + b, 0) / ys.length : 0;
    };
    const order = new Map(here.map((t, i) => [t.task_key, i]));
    here.sort((a, b) => mean(a) - mean(b) || order.get(a.task_key)! - order.get(b.task_key)!);
    here.forEach((t, i) => {
      at[t.task_key] = { x: col * (W + GAP_X), y: i * (H + GAP_Y) };
    });
    used.push(here.length);
  }
  const width = used.length * (W + GAP_X) - GAP_X + 4,
    height = Math.max(1, ...used) * (H + GAP_Y) - GAP_Y + 4;
  // a column with fewer boxes sits in the middle
  for (const [k, p] of Object.entries(at)) p.y += ((Math.max(...used) - used[depth[k]]) * (H + GAP_Y)) / 2;
  return (
    <div className="dag" role="group" aria-label={label}>
      <div style={{ position: "relative", width, height }}>
        <svg width={width} height={height} aria-hidden="true">
          <defs>
            <marker id="dag-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto">
              <path d="M0 0 L8 4 L0 8 z" />
            </marker>
          </defs>
          {tasks.flatMap((t) =>
            t.depends_on
              .filter((d) => at[d] && at[t.task_key])
              .map((d) => {
                const a = at[d],
                  b = at[t.task_key],
                  x1 = a.x + W,
                  y1 = a.y + H / 2 + 2,
                  x2 = b.x,
                  y2 = b.y + H / 2 + 2;
                return (
                  <path
                    key={`${d}>${t.task_key}`}
                    d={`M${x1} ${y1} C${x1 + GAP_X / 2} ${y1} ${x2 - GAP_X / 2} ${y2} ${x2} ${y2}`}
                    markerEnd="url(#dag-arrow)"
                  />
                );
              }),
          )}
        </svg>
        {tasks.map((t) => (
          <button
            type="button"
            key={t.task_key}
            className={["dag-node", statusOf?.(t.task_key)?.toLowerCase(), selected === t.task_key && "sel"]
              .filter(Boolean)
              .join(" ")}
            style={{ left: at[t.task_key].x, top: at[t.task_key].y + 2, width: W, height: H }}
            aria-pressed={selected === t.task_key}
            disabled={!onSelect || canSelect?.(t.task_key) === false}
            onClick={() => onSelect?.(t.task_key)}
          >
            {render(t)}
          </button>
        ))}
      </div>
    </div>
  );
}
