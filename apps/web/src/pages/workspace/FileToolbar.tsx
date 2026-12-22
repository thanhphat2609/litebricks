import { ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { isYaml } from "./files";

/** The bar above a plain file: its path, Save, and for a YAML pipeline Validate and Sync. */
export default function FileToolbar({
  path,
  dirty,
  message,
  jobId,
  actions,
  onSave,
  onYaml,
}: {
  path: string;
  dirty: boolean;
  message: string | null;
  jobId: string | null;
  actions: ReactNode;
  onSave: () => void;
  onYaml: (sync: boolean) => void;
}) {
  const nav = useNavigate();
  return (
    <div className="toolbar">
      <code className="path">
        {path}
        {dirty ? " ●" : ""}
      </code>
      <span className="grow" />
      {message && !dirty && (
        <span className="ok-text">
          {message}
          {jobId && (
            <>
              {" "}
              —{" "}
              <a
                href={`/jobs/${jobId}`}
                onClick={(e) => {
                  e.preventDefault();
                  nav(`/jobs/${jobId}`);
                }}
              >
                open job
              </a>
            </>
          )}
        </span>
      )}
      <button className="primary" disabled={!dirty} onClick={onSave} title="Ctrl+S">
        Save
      </button>
      {isYaml(path) && (
        <>
          <button onClick={() => onYaml(false)}>Validate</button>
          <button
            className="primary"
            onClick={() => onYaml(true)}
            title="Create or update the job defined by this file"
          >
            Sync as job
          </button>
        </>
      )}
      {actions}
    </div>
  );
}
