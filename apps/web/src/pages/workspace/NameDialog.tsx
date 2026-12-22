import { ErrorBox, Modal } from "../../components/ui";

export type DialogKind = "notebook" | "file" | "folder" | "rename" | "job";

/** Asks for the name of a new file, folder or job, or a new name. */
export default function NameDialog({
  kind,
  value,
  baseDir,
  error,
  onChange,
  onSubmit,
  onClose,
}: {
  kind: DialogKind;
  value: string;
  baseDir: string;
  error: string | null;
  onChange: (value: string) => void;
  onSubmit: () => void;
  onClose: () => void;
}) {
  return (
    <Modal
      title={
        {
          notebook: "New notebook",
          file: "New file",
          folder: "New folder",
          rename: "Rename / move",
          job: "Create job from file",
        }[kind]
      }
      onClose={onClose}
    >
      <ErrorBox error={error} />
      <label className="field">
        {kind === "job" ? "Job name" : "Name or full path"}
        <input
          autoFocus
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && value && onSubmit()}
          placeholder={
            kind === "notebook"
              ? "load_orders"
              : kind === "file"
                ? "notes.md  or  queries/report.sql"
                : kind === "folder"
                  ? "etl"
                  : ""
          }
        />
      </label>
      {(kind === "notebook" || kind === "file" || kind === "folder") && (
        <p className="hint">
          Relative names are created in <code>{baseDir || "/"}</code>.
        </p>
      )}
      <div className="row end">
        <button onClick={onClose}>Cancel</button>
        <button className="primary" disabled={!value} onClick={onSubmit}>
          {kind === "job" ? "Create job" : "OK"}
        </button>
      </div>
    </Modal>
  );
}
