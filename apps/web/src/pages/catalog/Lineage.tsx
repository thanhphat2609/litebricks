import { api } from "../../api";
import { Selection } from "../../components/CatalogTree";
import Graph from "../../components/Graph";
import { ErrorBox, Spinner, useAsync } from "../../components/ui";
import { fileLabel, nice } from "../jobs/shared";
import { Name } from "../jobs/TaskBox";

interface Edge {
  name: string;
  entity_type: string;
  path: string | null;
  cell: string | null;
}
interface Node {
  task_key: string;
  depends_on: string[];
  name: string;
  via: string[];
  path?: string;
}

const via = (e: Edge) =>
  e.path ? `${fileLabel(e.path)}${e.cell ? `, cell ${e.cell}` : ""}` : e.entity_type.toLowerCase().replace(/_/g, " ");
const isTable = (name: string) => !/^(connection|volume):/.test(name);

/** One box per table, also when several notebooks connect the same two tables. */
function boxes(edges: Edge[], side: "up" | "down", self: string): Node[] {
  const out: Record<string, Node> = {};
  for (const e of edges) {
    const n = (out[e.name] ??= {
      task_key: `${side}:${e.name}`,
      depends_on: side === "down" ? [self] : [],
      name: e.name,
      via: [],
    });
    n.via.push(via(e));
    n.path ??= e.path ?? undefined;
  }
  return Object.values(out);
}

/** What a table is made from (left) and what is made from it (right). */
export default function Lineage({ name, onSelect }: { name: string; onSelect: (s: Selection) => void }) {
  const l = useAsync(
    () => api.get<{ upstream: Edge[]; downstream: Edge[] }>(`/api/2.1/unity-catalog/tables/${name}/lineage`),
    [name],
  );
  if (!l.data) return l.error ? <ErrorBox error={l.error} /> : <Spinner />;
  const up = boxes(l.data.upstream, "up", name),
    down = boxes(l.data.downstream, "down", name);
  const self: Node = { task_key: name, depends_on: up.map((n) => n.task_key), name, via: [] };
  const all = [...up, self, ...down];
  const nameOf = Object.fromEntries(all.map((n) => [n.task_key, n.name]));
  return (
    <>
      <Graph
        label="Lineage graph"
        height={78}
        tasks={all}
        selected={name}
        canSelect={(k) => k !== name && isTable(nameOf[k])}
        onSelect={(k) => onSelect({ kind: "table", name: nameOf[k], tableType: "MANAGED" })}
        render={(n) => (
          <>
            <Name text={nice(n.name)} />
            {n.via.length > 0 && <small title={n.path ?? n.via.join("\n")}>{n.via.join(" · ")}</small>}
          </>
        )}
      />
      {!up.length && !down.length && <p className="muted">Nothing is connected to this table yet.</p>}
      <p className="hint">
        Data flows from left to right. The small text is the notebook and cell that did it. Only tables you can read are
        shown.
      </p>
    </>
  );
}
