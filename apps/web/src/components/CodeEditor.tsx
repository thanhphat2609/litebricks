import Editor, { OnMount } from "@monaco-editor/react";
import { useEffect, useRef, useState } from "react";
import "../monaco-setup";
import { useTheme } from "../theme";

type Ed = Parameters<OnMount>[0];

export interface CodeEditorHandle {
  getSelection: () => string;
}

interface Props {
  value: string;
  onChange: (v: string) => void;
  language: string;
  path?: string; // one editor for several texts: each path keeps its own undo and cursor
  height?: string | number;
  autoHeight?: boolean; // as tall as the text (notebook cells)
  readOnly?: boolean;
  onRun?: () => void;
  onRunNext?: () => void;
  onSave?: () => void;
  onEscape?: () => void; // Esc, when it has nothing to close in the editor
  errorLine?: number | null; // marked in red
  focus?: number; // a new number puts the cursor in this editor
  handleRef?: React.MutableRefObject<CodeEditorHandle | null>;
  insertRef?: React.MutableRefObject<((text: string) => void) | null>;
}

/** Monaco wrapper. Ctrl/Cmd+Enter -> onRun, Shift+Enter -> onRunNext, Ctrl/Cmd+S -> onSave. */
export default function CodeEditor({
  value,
  onChange,
  language,
  path,
  height = "100%",
  autoHeight,
  readOnly,
  onRun,
  onRunNext,
  onSave,
  onEscape,
  errorLine,
  focus,
  handleRef,
  insertRef,
}: Props) {
  const { resolved } = useTheme();
  const [fit, setFit] = useState(60);
  const runRef = useRef(onRun);
  const nextRef = useRef(onRunNext);
  const saveRef = useRef(onSave);
  const escapeRef = useRef(onEscape);
  const [editor, setEditor] = useState<Ed | null>(null);
  useEffect(() => {
    runRef.current = onRun;
    nextRef.current = onRunNext;
    saveRef.current = onSave;
    escapeRef.current = onEscape;
  });
  useEffect(() => {
    if (editor && focus) editor.focus();
  }, [editor, focus]);
  useEffect(() => {
    if (!editor || !errorLine || errorLine > (editor.getModel()?.getLineCount() ?? 0)) return;
    const range = { startLineNumber: errorLine, endLineNumber: errorLine, startColumn: 1, endColumn: 1 };
    const options = { isWholeLine: true, className: "error-line", linesDecorationsClassName: "error-mark" };
    const marks = editor.createDecorationsCollection([{ range, options }]);
    return () => marks.clear();
  }, [editor, errorLine]);

  const mount: OnMount = (editor: Ed, monaco) => {
    // actions belong to one editor; commands would go to the editor that was created last
    editor.addAction({
      id: "lb-run",
      label: "Run",
      keybindings: [monaco.KeyMod.CtrlCmd | monaco.KeyCode.Enter],
      run: () => runRef.current?.(),
    });
    if (onRunNext)
      editor.addAction({
        id: "lb-run-next",
        label: "Run and go to the next cell",
        keybindings: [monaco.KeyMod.Shift | monaco.KeyCode.Enter],
        run: () => nextRef.current?.(),
      });
    editor.addAction({
      id: "lb-save",
      label: "Save",
      keybindings: [monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyS],
      run: () => saveRef.current?.(),
    });
    if (onEscape)
      editor.addAction({
        id: "lb-escape",
        label: "Leave the code",
        keybindings: [monaco.KeyCode.Escape],
        keybindingContext:
          "!suggestWidgetVisible && !findWidgetVisible && !parameterHintsVisible && !inSnippetMode" +
          " && !editorHasSelection && !editorHasMultipleSelections",
        run: () => escapeRef.current?.(),
      });
    if (autoHeight) {
      const resize = () => setFit(Math.max(48, editor.getContentHeight()));
      editor.onDidContentSizeChange(resize);
      resize();
    }
    if (handleRef)
      handleRef.current = {
        getSelection: () => {
          const sel = editor.getSelection();
          const model = editor.getModel();
          return sel && model && !sel.isEmpty() ? model.getValueInRange(sel) : "";
        },
      };
    if (insertRef)
      insertRef.current = (text: string) => {
        const sel = editor.getSelection();
        if (sel) editor.executeEdits("insert", [{ range: sel, text, forceMoveMarkers: true }]);
        editor.focus();
      };
    setEditor(editor);
  };

  return (
    <Editor
      height={autoHeight ? fit : height}
      language={language}
      path={path}
      theme={resolved === "dark" ? "vs-dark" : "vs"}
      value={value}
      onChange={(v) => onChange(v ?? "")}
      onMount={mount}
      loading={<div className="empty">Loading editor…</div>}
      options={{
        minimap: { enabled: false },
        fontSize: 13,
        scrollBeyondLastLine: false,
        readOnly,
        automaticLayout: true,
        tabSize: 4,
        wordWrap: "off",
        renderWhitespace: "selection",
        fixedOverflowWidgets: true,
        ...(autoHeight && {
          padding: { top: 6, bottom: 6 },
          lineNumbersMinChars: 3,
          folding: false,
          scrollbar: { vertical: "hidden" as const, alwaysConsumeMouseWheel: false },
          overviewRulerLanes: 0,
        }),
      }}
    />
  );
}
