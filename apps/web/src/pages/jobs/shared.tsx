import { api, Me, TaskRun, WsObject } from "../../api";
import { fmtBytes } from "../../components/ui";

export const ACTIVE = ["PENDING", "RUNNING"];

/** A notebook without its ending; other files as they are. */
export const fileLabel = (path: string) =>
  path
    .split("/")
    .pop()!
    .replace(/\.nb\.py$/, "");

/** Which engines ran the cells of a notebook task ("DuckDB,Polars"). */
export function Engines({ names }: { names: string | null }) {
  if (!names) return null;
  return (
    <span className="engines">
      {names.split(",").map((n) => (
        <span key={n} className={`engine ${n.toLowerCase()}`}>
          {n}
        </span>
      ))}
    </span>
  );
}

/** The most memory a task used, for each of the two engines. */
export function TaskMemory({ task: t }: { task: TaskRun }) {
  const parts = [
    t.sql_memory && `SQL ${fmtBytes(t.sql_memory)}`,
    t.python_memory && `Python ${fmtBytes(t.python_memory)}`,
  ];
  const text = parts.filter(Boolean).join(" · ");
  return text ? <small title="Most memory used by this task">{text}</small> : null;
}

/** Names in lineage: sources that are not tables say what they are. */
export const nice = (n: string) =>
  n.startsWith("connection:")
    ? `${n.slice(11)} (external database)`
    : n.startsWith("volume:")
      ? `${n.slice(7)} (volume)`
      : n;

/** MANUAL -> Manual */
export const triggerLabel = (t: string) => t[0] + t.slice(1).toLowerCase();

/** The .py files under the user's visible workspace (admin: everything; others: their home). */
export async function listPyObjects(me: Me): Promise<WsObject[]> {
  const out: WsObject[] = [];
  let level = [me.is_admin ? "" : me.home];
  for (let depth = 0; level.length && depth <= 5 && out.length < 500; depth++) {
    const lists = await Promise.all(
      level.slice(0, 100).map((path) =>
        api
          .get<{ objects: WsObject[] }>("/api/2.0/workspace/list", { path })
          .then((r) => r.objects)
          .catch(() => []),
      ),
    );
    const objects = lists.flat();
    out.push(...objects.filter((o) => o.type === "FILE" && o.name.endsWith(".py")));
    level = objects.filter((o) => o.type === "DIRECTORY").map((o) => o.path);
  }
  return out;
}

export const listPyFiles = async (me: Me) => (await listPyObjects(me)).map((o) => o.path).sort();
