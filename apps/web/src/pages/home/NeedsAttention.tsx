import { Link } from "react-router-dom";
import { markSeen, useAttention } from "../../attention";
import { Time } from "../../components/ui";

const SHOWN = 5;

/** On Home, only when there is something: failed runs, and old things that wait for an admin. */
export default function NeedsAttention() {
  const a = useAttention();
  if (!a || (!a.failed_runs.length && !a.cleanup)) return null;
  const more = a.failed_runs.length - SHOWN;
  return (
    <section className="attention" aria-label="Needs your attention">
      <h3>Needs your attention</h3>
      {a.failed_runs.slice(0, SHOWN).map((r) => (
        <div className="row" key={r.run_id}>
          <span>
            Job <Link to={`/jobs/runs/${r.run_id}`}>{r.job_name}</Link> failed{" "}
            <span className="muted">
              <Time at={r.ended_at} />
            </span>
          </span>
          <span className="grow" />
          <button className="link" onClick={() => markSeen(r.run_id)}>
            Mark as seen
          </button>
        </div>
      ))}
      {more > 0 && (
        <div className="row">
          <Link to="/runs">and {more} more</Link>
        </div>
      )}
      {a.cleanup && (
        <div className="row">
          <span>
            Old runs, queries or files can be deleted. <Link to="/admin?tab=Clean-up">Look at the list and decide</Link>
          </span>
        </div>
      )}
    </section>
  );
}
