import Graph from "../../../components/Graph";
import { Name } from "../../jobs/TaskBox";
import { Routing } from "./types";

interface Box {
  task_key: string;
  depends_on: string[];
  name: string;
  lines: string[];
  status?: string;
}

/** The way of a task as a picture: from the master to a queue, and from there to a machine. */
export default function Now({ data }: { data: Routing }) {
  const queue = (name: string) => `queue:${name}`;
  const master: Box = {
    task_key: "master",
    depends_on: [],
    name: data.master,
    lines: ["the master", "puts tasks in the queues"],
  };
  const queues: Box[] = data.queues.map((q) => ({
    task_key: queue(q.name),
    depends_on: ["master"],
    name: `queue ${q.name}`,
    lines: [`${q.waiting} waiting`, q.slots ? `${q.running} running` : "no worker serves it"],
    status: q.running ? "running" : undefined,
  }));
  const hosts = [...new Set(data.workers.map((w) => w.host))];
  const machines: Box[] = hosts.map((host) => {
    const here = data.workers.filter((w) => w.host === host);
    const tasks = here.flatMap((w) => w.tasks);
    const places = here.reduce((n, w) => n + w.concurrency, 0);
    return {
      task_key: `machine:${host}`,
      depends_on: [...new Set(here.flatMap((w) => w.queues))].map(queue),
      name: host,
      lines: [`${tasks.length} of ${places} places busy`, tasks.map((t) => t.task_key).join(", ") || "free"],
      status: tasks.length ? "running" : undefined,
    };
  });
  const all = [master, ...queues, ...machines];
  return (
    <>
      <h3>Now</h3>
      <Graph
        label="Master, queues and machines"
        height={78}
        tasks={all}
        statusOf={(k) => all.find((b) => b.task_key === k)?.status}
        render={(b) => (
          <>
            <Name text={b.name} />
            {b.lines.map((l) => (
              <small key={l} title={l}>
                {l}
              </small>
            ))}
          </>
        )}
      />
      {!machines.length && <p className="muted">No worker is running. The first job starts one.</p>}
    </>
  );
}
