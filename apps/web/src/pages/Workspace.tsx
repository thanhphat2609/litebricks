import { useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api, Me } from "../api";
import CodeEditor from "../components/CodeEditor";
import { Confirm, Empty, errMsg, ErrorBox } from "../components/ui";
import Menu from "../components/Menu";
import Notebook, { isNotebook, NB_SUFFIX } from "../components/notebook/Notebook";
import FileToolbar from "./workspace/FileToolbar";
import FileTree from "./workspace/FileTree";
import { isYaml, langOf, nameOf, parentOf, yamlTemplate } from "./workspace/files";
import NameDialog, { DialogKind } from "./workspace/NameDialog";
import useFolders from "./workspace/useFolders";

export default function WorkspacePage({ me }: { me: Me }) {
  const nav = useNavigate();
  const [params, setParams] = useSearchParams();
  const [current, setCurrent] = useState<string | null>(null);
  const [content, setContent] = useState("");
  const [saved, setSaved] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const { dirs, open, load, toggle, expand } = useFolders(me.home, setErr);
  const [msg, setMsg] = useState<string | null>(null);
  const [dialog, setDialog] = useState<null | DialogKind | "delete">(params.has("new") ? "notebook" : null);
  const [input, setInput] = useState("");
  const saveNotebook = useRef<(() => Promise<boolean>) | null>(null); // now, without the wait
  const contentRef = useRef(content);
  const currentRef = useRef(current);
  contentRef.current = content;
  currentRef.current = current;

  const openFile = async (p: string) => {
    if (
      current &&
      (isNotebook(current) ? (await saveNotebook.current?.()) === false : content !== saved) &&
      !window.confirm("Discard unsaved changes?")
    )
      return;
    if (isNotebook(p)) {
      setCurrent(p);
      setContent("");
      setSaved("");
      setErr(null);
      setMsg(null);
      return;
    }
    try {
      const f = await api.get<{ content: string }>("/api/2.0/workspace/file", { path: p });
      setCurrent(p);
      setContent(f.content);
      setSaved(f.content);
      setErr(null);
      setMsg(null);
    } catch (e) {
      setErr(errMsg(e));
    }
  };

  // the open file is in the address, so a reload or a link comes back to it
  const wanted = useRef(params.get("file"));
  useEffect(() => {
    if (wanted.current) openFile(wanted.current);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (current) {
      wanted.current = null;
      setParams({ file: current }, { replace: true });
    } else if (!wanted.current) setParams({}, { replace: true });
  }, [current, setParams]);

  const [jobId, setJobId] = useState<string | null>(null);
  const save = async (): Promise<boolean> => {
    const p = currentRef.current;
    if (!p) return false;
    const text = contentRef.current;
    try {
      await api.put("/api/2.0/workspace/file", { path: p, content: text, overwrite: true });
      setSaved(text);
      setMsg("Saved");
      setErr(null);
      return true;
    } catch (e) {
      setErr(errMsg(e));
      return false;
    }
  };
  // YAML pipelines: validate only, or save + create/update the job defined by the file
  const yamlAction = async (sync: boolean) => {
    if (!current) return;
    setErr(null);
    setMsg(null);
    setJobId(null);
    try {
      if (sync) {
        if (contentRef.current !== saved && !(await save())) return;
        const r = await api.post<{ created: boolean; job: { id: string; name: string } }>("/api/2.1/jobs/yaml/sync", {
          path: current,
        });
        setMsg(`${r.created ? "Created" : "Updated"} job "${r.job.name}" from this file`);
        setJobId(r.job.id);
      } else {
        await api.post("/api/2.1/jobs/yaml/validate", { content: contentRef.current });
        setMsg("YAML is valid");
      }
    } catch (e) {
      setErr(errMsg(e));
    }
  };

  const importFiles = async (files: FileList | null) => {
    if (!files?.length) return;
    const failed: string[] = [];
    for (const f of Array.from(files)) {
      try {
        await api.put("/api/2.0/workspace/file", {
          path: `${baseDir}/${f.name}`,
          content: await f.text(),
          overwrite: false,
        });
      } catch (e) {
        failed.push(`${f.name}: ${errMsg(e)}`);
      }
    }
    await load(baseDir);
    expand(baseDir);
    setErr(failed.length ? failed.join("\n") : null);
  };

  const baseDir = current ? parentOf(current) : me.home;
  const submit = async () => {
    setErr(null);
    if ((await saveNotebook.current?.()) === false) return; // before the file gets another name, or a job
    try {
      if (dialog === "file" || dialog === "notebook") {
        const name = dialog === "notebook" && !isNotebook(input) ? input + NB_SUFFIX : input;
        const path = name.includes("/") ? name : `${baseDir}/${name}`;
        await api.put("/api/2.0/workspace/file", {
          path,
          content: isYaml(path) ? yamlTemplate(me.home + "/etl") : "",
          overwrite: false,
        });
        await load(parentOf(path));
        expand(parentOf(path));
        setDialog(null);
        await openFile(path);
      } else if (dialog === "folder") {
        const path = input.includes("/") ? input : `${baseDir}/${input}`;
        await api.post("/api/2.0/workspace/mkdirs", { path });
        await load(parentOf(path));
        expand(parentOf(path));
        setDialog(null);
      } else if (dialog === "rename" && current) {
        const dest = input.includes("/") ? input : `${parentOf(current)}/${input}`;
        await api.post("/api/2.0/workspace/move", { source: current, destination: dest });
        await Promise.all([load(parentOf(current)), load(parentOf(dest))]);
        setCurrent(dest);
        setDialog(null);
      } else if (dialog === "job" && current) {
        const job = await api.post<{ id: string }>("/api/2.1/jobs", {
          name: input,
          tasks: [{ task_key: "main", file_path: current }],
        });
        setDialog(null);
        nav(`/jobs/${job.id}`);
      }
    } catch (e) {
      setErr(errMsg(e));
    }
  };

  const remove = async () => {
    if (!current) return;
    await saveNotebook.current?.(); // so that no save comes after the delete and brings the file back
    try {
      await api.del("/api/2.0/workspace", { path: current });
      await load(parentOf(current));
      setCurrent(null);
      setContent("");
      setSaved("");
      setDialog(null);
    } catch (e) {
      setErr(errMsg(e));
      setDialog(null);
    }
  };

  const ask = (kind: DialogKind, name = "") => {
    setInput(name);
    setDialog(kind);
  };
  const dirty = current !== null && content !== saved;
  const actions = current && (
    <>
      {current.endsWith(".py") && (
        <button onClick={() => ask("job", nameOf(current).replace(/(\.nb)?\.py$/, ""))}>Create job…</button>
      )}
      <Menu
        items={[
          {
            label: "Rename or move",
            onClick: () => ask("rename", nameOf(current)),
          },
          { label: "Delete", danger: true, onClick: () => setDialog("delete") },
        ]}
      />
    </>
  );
  return (
    <div className="split">
      <FileTree
        me={me}
        dirs={dirs}
        open={open}
        current={current}
        baseDir={baseDir}
        onToggle={toggle}
        onOpen={openFile}
        onNew={(kind) => ask(kind)}
        onImport={importFiles}
        onRefresh={() => Object.keys(dirs).forEach(load)}
      />
      <section className="pane main-pane editor-pane">
        {!current ? (
          <Empty>
            Open a file, or create a notebook with SQL and Python cells.
            <br />
            <br />
            <button className="primary" onClick={() => ask("notebook")}>
              New notebook
            </button>
          </Empty>
        ) : isNotebook(current) ? (
          <Notebook key={current} path={current} database={me.database} actions={actions} saveRef={saveNotebook} />
        ) : (
          <>
            <FileToolbar
              path={current}
              dirty={dirty}
              message={msg}
              jobId={jobId}
              actions={actions}
              onSave={save}
              onYaml={yamlAction}
            />
            <ErrorBox error={err} />
            <div className="editor-fill">
              <CodeEditor
                key={current}
                value={content}
                onChange={setContent}
                language={langOf(current)}
                onSave={save}
              />
            </div>
          </>
        )}
        {!current && <ErrorBox error={err} />}
      </section>
      {dialog && dialog !== "delete" && (
        <NameDialog
          kind={dialog}
          value={input}
          baseDir={baseDir}
          error={err}
          onChange={setInput}
          onSubmit={submit}
          onClose={() => setDialog(null)}
        />
      )}
      {dialog === "delete" && (
        <Confirm
          danger
          title="Delete file"
          message={`Delete "${current}"?`}
          onYes={remove}
          onNo={() => setDialog(null)}
        />
      )}
    </div>
  );
}
