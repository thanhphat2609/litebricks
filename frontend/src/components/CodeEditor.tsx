import Editor, { OnMount } from '@monaco-editor/react'
import { useEffect, useRef } from 'react'
import '../monaco-setup'
import { useTheme } from '../theme'

type Ed = Parameters<OnMount>[0]

export interface CodeEditorHandle { getSelection: () => string }

interface Props {
  value: string
  onChange: (v: string) => void
  language: string
  height?: string | number
  readOnly?: boolean
  onRun?: () => void
  onSave?: () => void
  handleRef?: React.MutableRefObject<CodeEditorHandle | null>
  insertRef?: React.MutableRefObject<((text: string) => void) | null>
}

/** Monaco wrapper. Ctrl/Cmd+Enter -> onRun, Ctrl/Cmd+S -> onSave. */
export default function CodeEditor({ value, onChange, language, height = '100%', readOnly, onRun, onSave, handleRef, insertRef }: Props) {
  const { resolved } = useTheme()
  const runRef = useRef(onRun)
  const saveRef = useRef(onSave)
  useEffect(() => { runRef.current = onRun; saveRef.current = onSave })

  const mount: OnMount = (editor: Ed, monaco) => {
    editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.Enter, () => runRef.current?.())
    editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyS, () => saveRef.current?.())
    if (handleRef) handleRef.current = {
      getSelection: () => {
        const sel = editor.getSelection()
        const model = editor.getModel()
        return sel && model && !sel.isEmpty() ? model.getValueInRange(sel) : ''
      },
    }
    if (insertRef) insertRef.current = (text: string) => {
      const sel = editor.getSelection()
      if (sel) editor.executeEdits('insert', [{ range: sel, text, forceMoveMarkers: true }])
      editor.focus()
    }
  }

  return (
    <Editor
      height={height}
      language={language}
      theme={resolved === 'dark' ? 'vs-dark' : 'vs'}
      value={value}
      onChange={(v) => onChange(v ?? '')}
      onMount={mount}
      loading={<div className="empty">Loading editor…</div>}
      options={{ minimap: { enabled: false }, fontSize: 13, scrollBeyondLastLine: false, readOnly, automaticLayout: true,
        tabSize: 4, wordWrap: 'off', renderWhitespace: 'selection', fixedOverflowWidgets: true }}
    />
  )
}
