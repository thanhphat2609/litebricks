import { useEffect } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, Me, Run } from "../api";
import Icon, { IconName } from "../components/Icon";
import { Badge, ErrorBox, fmtDuration, Spinner, Time, useAsync } from "../components/ui";
import NeedsAttention from "./home/NeedsAttention";
import { fileLabel, listPyObjects } from "./jobs/shared";

const START: { to: string; icon: IconName; title: string; text: string }[] = [
  { to: "/workspace?new=1", icon: "notebook", title: "New notebook", text: "Load and change data with SQL and Python" },
  { to: "/sql", icon: "sql", title: "Ask a question", text: "Run SQL on your tables" },
  { to: "/jobs/new", icon: "jobs", title: "Create a job", text: "Run notebooks in order, on a schedule" },
];

/** The first page: start something, or go on with what you did last. */
export default function HomePage({ me }: { me: Me }) {
  const nav = useNavigate();
  const books = useAsync(
    async () =>
      (await listPyObjects(me))
        .filter((o) => o.name.endsWith(".nb.py"))
        .sort((a, b) => (b.modified ?? "").localeCompare(a.modified ?? ""))
        .slice(0, 8),
    [me.name],
  );
  const runs = useAsync(() => api.get<{ runs: Run[] }>("/api/2.1/jobs/runs", { limit: 8 }), []);
  useEffect(() => {
    const t = setInterval(runs.reload, 8000);
    return () => clearInterval(t);
  }, [runs.reload]);
  return (
    <div className="page">
      <header className="page-head">
        <h1>Hello, {me.display_name || me.name}</h1>
      </header>
      <NeedsAttention />
      <div className="starts">
        {START.map((s) => (
          <button key={s.to} className="start" onClick={() => nav(s.to)}>
            <Icon name={s.icon} size={22} />
            <span>
              <strong>{s.title}</strong>
              <span className="muted">{s.text}</span>
            </span>
          </button>
        ))}
      </div>
      <div className="home-cols">
        <section>
          <h3>Recent notebooks</h3>
          <ErrorBox error={books.error} />
          {books.loading && !books.data && <Spinner />}
          {books.data && (
            <table className="plain">
              <tbody>
                {books.data.map((b) => (
                  <tr key={b.path}>
                    <td>
                      <Link to={`/workspace?file=${encodeURIComponent(b.path)}`} title={b.path}>
                        {fileLabel(b.path)}
                      </Link>
                    </td>
                    <td className="actions muted">
                      <Time at={b.modified} />
                    </td>
                  </tr>
                ))}
                {!books.data.length && (
                  <tr>
                    <td className="muted">
                      No notebooks yet. Start with <Link to="/workspace?new=1">a new notebook</Link>.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          )}
        </section>
        <section>
          <h3>Last job runs</h3>
          <ErrorBox error={runs.error} />
          {runs.loading && !runs.data && <Spinner />}
          {runs.data && (
            <table className="plain">
              <tbody>
                {runs.data.runs.map((r) => (
                  <tr key={r.id}>
                    <td>
                      <Link to={`/jobs/runs/${r.id}`}>{r.job_name}</Link>
                    </td>
                    <td>
                      <Badge status={r.status} />
                    </td>
                    <td className="nowrap">{fmtDuration(r.started_at, r.ended_at)}</td>
                    <td className="actions muted">
                      <Time at={r.started_at ?? r.created_at} />
                    </td>
                  </tr>
                ))}
                {!runs.data.runs.length && (
                  <tr>
                    <td className="muted">
                      No runs yet. A <Link to="/jobs/new">job</Link> runs your notebooks for you.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          )}
        </section>
      </div>
    </div>
  );
}
