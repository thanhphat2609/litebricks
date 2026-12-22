import { Fragment } from "react";
import { TaskDef } from "../../api";
import { fileLabel } from "./shared";

/** A long name breaks after "_" or "." instead of being cut off. */
export function Name({ text }: { text: string }) {
  return (
    <strong className="name" title={text}>
      {text.split(/(?<=[_.])/).map((p, i) => (
        <Fragment key={i}>
          {p}
          <wbr />
        </Fragment>
      ))}
    </strong>
  );
}

/** A task in the graph of a job. Shows only what is special: another notebook name, another queue, retries. */
export default function TaskBox({
  task: t,
  defaultQueue,
}: {
  task: Omit<TaskDef, "parameters">;
  defaultQueue?: string;
}) {
  const notebook = fileLabel(t.file_path);
  const extra = [
    defaultQueue && t.queue !== defaultQueue && `queue ${t.queue}`,
    t.max_retries > 0 && `${t.max_retries} retries`,
  ].filter(Boolean);
  return (
    <>
      <Name text={t.task_key} />
      {!t.file_path ? (
        <small className="bad-text">choose a notebook</small>
      ) : (
        notebook !== t.task_key && <small title={t.file_path}>{notebook}</small>
      )}
      {extra.length > 0 && <small>{extra.join(" · ")}</small>}
    </>
  );
}
