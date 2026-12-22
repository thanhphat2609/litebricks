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
  height?: string | number;
  autoHeight?: boolean; // as tall as the text (notebook cells)
  readOnly?: boolean;
  onRun?: () => void;
  onSave?: () => void;
  handleRef?: React.MutableRefObject<CodeEditorHandle | null>;
  insertRef?: React.MutableRefObject<((text: string) => void) | null>;
}

/** Monaco wrapper. Ctrl/Cmd+Enter -> onRun, Ctrl/Cmd+S -> onSave. */
export default function CodeEditor({
  value,
  onChange,
  language,
  height = "100%",
  autoHeight,
  readOnly,
  onRun,
  onSave,
  handleRef,
  insertRef,
}: Props) {
  const { resolved } = useTheme();
  const [fit, setFit] = useState(60);
  const runRef = useRef(onRun);
  const saveRef = useRef(onSave);
  useEffect(() => {
    runRef.current = onRun;
    saveRef.current = onSave;
  });

  const mount: OnMount = (editor: Ed, monaco) => {
    // actions belong to one editor; commands would go to the editor that was created last
    editor.addAction({
      id: "lb-run",
      label: "Run",
      keybindings: [monaco.KeyMod.CtrlCmd | monaco.KeyCode.Enter],
      run: () => runRef.current?.(),
    });
    editor.addAction({
      id: "lb-save",
      label: "Save",
      keybindings: [monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyS],
      run: () => saveRef.current?.(),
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
  };

  return (
    <Editor
      height={autoHeight ? fit : height}
      language={language}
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
