import { useNavigate } from "react-router-dom";
import Icon from "../../components/Icon";
import { Tabs } from "../../components/ui";

/** Title and tabs shared by the list of jobs and the list of runs. */
export default function JobsHead({ active }: { active: "Jobs" | "Runs" }) {
  const nav = useNavigate();
  return (
    <>
      <header className="page-head">
        <h1>Jobs</h1>
        <button className="primary" onClick={() => nav("/jobs/new")}>
          <Icon name="plus" size={16} /> Create job
        </button>
      </header>
      <Tabs tabs={["Jobs", "Runs"]} active={active} onChange={(t) => nav(t === "Runs" ? "/runs" : "/jobs")} />
    </>
  );
}
