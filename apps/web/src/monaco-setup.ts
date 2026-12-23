// Bundle Monaco locally (no CDN) with only the languages we need, so the UI works offline.
import * as monaco from "monaco-editor/esm/vs/editor/editor.api";
import "monaco-editor/esm/vs/editor/editor.all";
import "monaco-editor/esm/vs/basic-languages/sql/sql.contribution";
import "monaco-editor/esm/vs/basic-languages/python/python.contribution";
import "monaco-editor/esm/vs/basic-languages/markdown/markdown.contribution";
import "monaco-editor/esm/vs/basic-languages/yaml/yaml.contribution";
import EditorWorker from "monaco-editor/esm/vs/editor/editor.worker?worker";
import { loader } from "@monaco-editor/react";
import { pythonSuggestions, sqlSuggestions } from "./suggestions";

(self as unknown as { MonacoEnvironment: unknown }).MonacoEnvironment = {
  getWorker: () => new EditorWorker(),
};
loader.config({ monaco });

monaco.languages.registerCompletionItemProvider("sql", { triggerCharacters: ["."], ...sqlSuggestions });
monaco.languages.registerCompletionItemProvider("python", { triggerCharacters: ['"', "'"], ...pythonSuggestions });

export { monaco };
