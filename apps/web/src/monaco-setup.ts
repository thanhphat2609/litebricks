// Bundle Monaco locally (no CDN) with only the languages we need, so the UI works offline.
import * as monaco from "monaco-editor/esm/vs/editor/editor.api";
import "monaco-editor/esm/vs/editor/editor.all";
import "monaco-editor/esm/vs/basic-languages/sql/sql.contribution";
import "monaco-editor/esm/vs/basic-languages/python/python.contribution";
import "monaco-editor/esm/vs/basic-languages/markdown/markdown.contribution";
import "monaco-editor/esm/vs/basic-languages/yaml/yaml.contribution";
import EditorWorker from "monaco-editor/esm/vs/editor/editor.worker?worker";
import { loader } from "@monaco-editor/react";

(self as unknown as { MonacoEnvironment: unknown }).MonacoEnvironment = {
  getWorker: () => new EditorWorker(),
};
loader.config({ monaco });

// Table names the SQL editor can suggest; the SQL page keeps this up to date.
export const sqlSuggestions: { tables: string[] } = { tables: [] };

const KEYWORDS = [
  "SELECT",
  "FROM",
  "WHERE",
  "GROUP BY",
  "ORDER BY",
  "LIMIT",
  "JOIN",
  "LEFT JOIN",
  "INNER JOIN",
  "ON",
  "WITH",
  "CREATE TABLE",
  "CREATE OR REPLACE TABLE",
  "CREATE VIEW",
  "CREATE SCHEMA",
  "CREATE CATALOG",
  "CREATE VOLUME",
  "AS",
  "INSERT INTO",
  "VALUES",
  "UPDATE",
  "SET",
  "MERGE INTO",
  "WHEN MATCHED THEN",
  "WHEN NOT MATCHED THEN",
  "COPY",
  "PARTITION_BY",
  "DELETE FROM",
  "DROP TABLE",
  "TRUNCATE TABLE",
  "DESCRIBE",
  "DESCRIBE HISTORY",
  "DESCRIBE DETAIL",
  "SHOW CATALOGS",
  "SHOW SCHEMAS",
  "SHOW TABLES",
  "USE CATALOG",
  "USE SCHEMA",
  "GRANT",
  "REVOKE",
  "OPTIMIZE",
  "VACUUM",
  "RESTORE TABLE",
  "VERSION AS OF",
  "TIMESTAMP AS OF",
  "DISTINCT",
  "UNION ALL",
  "CASE WHEN",
  "COUNT(*)",
  "read_csv",
  "read_parquet",
  "read_json",
];

monaco.languages.registerCompletionItemProvider("sql", {
  provideCompletionItems(model, position) {
    const w = model.getWordUntilPosition(position);
    const range = new monaco.Range(position.lineNumber, w.startColumn, position.lineNumber, w.endColumn);
    const K = monaco.languages.CompletionItemKind;
    return {
      suggestions: [
        ...KEYWORDS.map((k) => ({ label: k, kind: K.Keyword, insertText: k, range })),
        ...sqlSuggestions.tables.map((t) => ({ label: t, kind: K.Struct, insertText: t, detail: "table", range })),
      ],
    };
  },
});

export { monaco };
