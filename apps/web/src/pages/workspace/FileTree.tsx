import { Me, WsObject } from "../../api";
import Icon from "../../components/Icon";
import { isNotebook, NB_SUFFIX } from "../../components/notebook/Notebook";
import { DialogKind } from "./NameDialog";

const iconOf = (name: string) => (isNotebook(name) ? "notebook" : name.endsWith(".py") ? "python" : "file");

/** The folders at the left, and the buttons to add to them. */
export default function FileTree({
  me,
  dirs,
  open,
  current,
  baseDir,
  onToggle,
  onOpen,
  onNew,
  onImport,
  onRefresh,
}: {
  me: Me;
  dirs: Record<string, WsObject[]>;
  open: Record<string, boolean>;
  current: string | null;
  baseDir: string;
  onToggle: (path: string) => void;
  onOpen: (path: string) => void;
  onNew: (kind: DialogKind) => void;
  onImport: (files: FileList | null) => Promise<void>;
  onRefresh: () => void;
}) {
  const renderDir = (path: string, depth: number): React.ReactNode =>
    (dirs[path] ?? []).map((o) => (
      <div key={o.path}>
        <div className={`node ${current === o.path ? "sel" : ""}`} style={{ paddingLeft: 6 + depth * 14 }}>
          {o.type === "DIRECTORY" ? (
            <>
              <button className="chev" onClick={() => onToggle(o.path)} aria-label="expand">
                <Icon name={open[o.path] ? "chevronDown" : "chevronRight"} size={14} />
              </button>
              <button className="label" onClick={() => onToggle(o.path)}>
                <Icon name="workspace" size={16} /> {o.name}
              </button>
            </>
          ) : (
            <>
              <span className="chev" />
              <button className="label" onClick={() => onOpen(o.path)}>
                <Icon name={iconOf(o.name)} size={16} />{" "}
                {isNotebook(o.name) ? o.name.slice(0, -NB_SUFFIX.length) : o.name}
              </button>
            </>
          )}
        </div>
        {o.type === "DIRECTORY" && open[o.path] && renderDir(o.path, depth + 1)}
      </div>
    ));
  return (
    <aside className="pane tree-pane">
      <div className="pane-head">
        <strong>Workspace</strong>
        <span>
          <button className="icon-btn" title="New notebook" onClick={() => onNew("notebook")}>
            <Icon name="notebook" size={17} />
          </button>
          <button className="icon-btn" title="New file" onClick={() => onNew("file")}>
            <Icon name="filePlus" size={17} />
          </button>
          <button className="icon-btn" title="New folder" onClick={() => onNew("folder")}>
            <Icon name="folderPlus" size={17} />
          </button>
          <label className="icon-btn" title={`Import files into ${baseDir || "/"}`}>
            <Icon name="upload" size={17} />
            <input
              type="file"
              multiple
              hidden
              aria-label="Import files"
              onChange={(e) => {
                onImport(e.target.files).finally(() => {
                  e.target.value = "";
                });
              }}
            />
          </label>
          <button className="icon-btn" title="Refresh" onClick={onRefresh}>
            <Icon name="refresh" size={16} />
          </button>
        </span>
      </div>
      <div className="tree">
        {renderDir("", 0)}
        {!dirs[""] && <div className="node leaf muted">loading…</div>}
      </div>
      <p className="hint pad">
        Your folder: <code>{me.home}</code>
        {!me.is_admin && " (you can only access your own folder)"}
      </p>
    </aside>
  );
}
