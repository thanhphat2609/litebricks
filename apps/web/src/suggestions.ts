// What the editors suggest while typing: SQL words, tables, columns, and the named results of a notebook.
import type { languages, editor as E, Position } from "monaco-editor/esm/vs/editor/editor.api";
import { api, ColumnInfo, SchemaInfo, TableInfo } from "./api";

export interface NamedResult {
  name: string;
  columns: string[];
}
/** The open page keeps this up to date. */
export const known = { database: "", tables: new Set<string>(), results: [] as NamedResult[] };
const columns = new Map<string, Promise<string[]>>();
const UC = "/api/2.1/unity-catalog";

/** Learn the tables of this database. Without a database part, a name means a table in the user's own database. */
export async function learnTables(database: string) {
  known.database = database;
  columns.clear();
  try {
    const { schemas } = await api.get<{ schemas: SchemaInfo[] }>(`${UC}/schemas`, { catalog_name: database });
    const lists = await Promise.all(
      schemas.map((s) =>
        api.get<{ tables: TableInfo[] }>(`${UC}/tables`, { catalog_name: database, schema_name: s.name }),
      ),
    );
    const others = [...known.tables].filter((t) => !t.startsWith(`${database}.`));
    known.tables = new Set([...others, ...lists.flatMap((l) => l.tables.map((t) => t.full_name))]);
  } catch {
    /* suggestions are a help, not a must */
  }
}

const short = (table: string) => (table.startsWith(`${known.database}.`) ? table.split(".").slice(1).join(".") : table);

function columnsOf(name: string): Promise<string[]> {
  const result = known.results.find((r) => r.name.toLowerCase() === name.toLowerCase());
  if (result) return Promise.resolve(result.columns);
  const table = [...known.tables].find((t) => [t, short(t)].some((n) => n.toLowerCase() === name.toLowerCase()));
  if (!table) return Promise.resolve([]);
  if (!columns.has(table))
    columns.set(
      table,
      api
        .get<{ columns: ColumnInfo[] }>(`${UC}/tables/${encodeURIComponent(table)}`)
        .then((t) => t.columns.map((c) => c.name))
        .catch(() => []),
    );
  return columns.get(table)!;
}

const SOURCE = /\b(?:from|join|using|into|update)\s+([\w.]+)(?:\s+(?:as\s+)?(\w+))?/gi;
/** The tables and results a statement names, each with its alias. */
export function sourcesOf(sql: string): { name: string; alias: string }[] {
  return [...sql.matchAll(SOURCE)].map((m) => ({ name: m[1], alias: m[2] ?? "" }));
}

type Item = Omit<languages.CompletionItem, "range">;
// the numbers of monaco.languages.CompletionItemKind; importing the enum would load the editor on every page
const KIND = { column: 3, result: 4, table: 6, word: 17 } as Record<string, languages.CompletionItemKind>;
const item = (kind: string, label: string, detail?: string): Item => ({
  label,
  kind: KIND[kind],
  insertText: label,
  detail,
  // columns first, SQL words last
  sortText: `${["column", "result", "table", "word"].indexOf(kind)}${label}`,
});
const unique = (items: Item[]) => [...new Map(items.map((i) => [i.label, i])).values()];

export const sqlSuggestions = {
  async provideCompletionItems(model: E.ITextModel, position: Position) {
    const line = model.getLineContent(position.lineNumber).slice(0, position.column - 1);
    const word = line.match(/\w*$/)![0];
    const dotted = line.match(/[\w.]*$/)![0];
    const from = (length: number) => ({
      startLineNumber: position.lineNumber,
      endLineNumber: position.lineNumber,
      startColumn: position.column - length,
      endColumn: position.column,
    });
    const before = dotted.slice(0, -word.length || undefined).replace(/\.$/, "");
    const sources = sourcesOf(model.getValue());
    const wanted = before
      ? sources.filter((s) => [s.alias, s.name, s.name.split(".").pop()].includes(before))
      : sources;
    const lists = await Promise.all(
      wanted.map(async (s) => (await columnsOf(s.name)).map((c) => item("column", c, s.name))),
    );
    const parts = [
      ...lists.flat(),
      ...(before ? [] : known.results.map((r) => item("result", r.name, "result of a cell"))),
      ...(before ? [] : KEYWORDS.map((k) => item("word", k))),
    ];
    const tables = [...known.tables].map((t) => item("table", short(t), "table"));
    return {
      suggestions: [
        ...unique(parts).map((i) => ({ ...i, range: from(word.length) })),
        ...unique(tables).map((i) => ({ ...i, range: from(dotted.length) })),
      ],
    };
  },
};

export const pythonSuggestions = {
  provideCompletionItems(model: E.ITextModel, position: Position) {
    const w = model.getWordUntilPosition(position);
    const range = {
      startLineNumber: position.lineNumber,
      endLineNumber: position.lineNumber,
      startColumn: w.startColumn,
      endColumn: w.endColumn,
    };
    const items = known.results.flatMap((r) => [
      item("result", r.name, "Polars LazyFrame"),
      ...r.columns.map((c) => item("column", c, r.name)),
    ]);
    return { suggestions: unique(items).map((i) => ({ ...i, range })) };
  },
};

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
