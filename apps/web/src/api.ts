// Thin typed client for the LiteBricks REST API.

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
  ) {
    super(message);
  }
}

const TOKEN_KEY = "lb_token";
export const getToken = (): string | null => {
  try {
    return localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
};
export const setToken = (t: string | null) => {
  try {
    t ? localStorage.setItem(TOKEN_KEY, t) : localStorage.removeItem(TOKEN_KEY);
  } catch {
    /* private mode */
  }
};

async function request<T>(method: string, url: string, body?: unknown, raw?: BodyInit, ct?: string): Promise<T> {
  const headers: Record<string, string> = {};
  const tok = getToken();
  if (tok) headers["Authorization"] = `Bearer ${tok}`;
  let payload: BodyInit | undefined = raw;
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  if (ct) headers["Content-Type"] = ct;
  const res = await fetch(url, { method, headers, body: payload });
  if (res.status === 401) window.dispatchEvent(new Event("lb-unauth"));
  if (!res.ok) {
    let code = "ERROR",
      message = `${res.status} ${res.statusText}`;
    try {
      const j = await res.json();
      code = j.error_code ?? code;
      message = typeof j.message === "string" ? j.message : j.detail ? JSON.stringify(j.detail) : message;
    } catch {
      /* non-JSON error */
    }
    throw new ApiError(res.status, code, message);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

const q = (params: Record<string, string | number | boolean | undefined | null>) => {
  const s = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null) s.set(k, String(v));
  const str = s.toString();
  return str ? `?${str}` : "";
};

export const api = {
  get: <T>(url: string, params: Record<string, any> = {}) => request<T>("GET", url + q(params)),
  post: <T>(url: string, body?: unknown) => request<T>("POST", url, body ?? {}),
  patch: <T>(url: string, body: unknown) => request<T>("PATCH", url, body),
  put: <T>(url: string, body: unknown) => request<T>("PUT", url, body),
  del: <T>(url: string, params: Record<string, any> = {}) => request<T>("DELETE", url + q(params)),
  upload: <T>(path: string, file: File) =>
    request<T>("PUT", "/api/2.0/fs/upload" + q({ path }), undefined, file, "application/octet-stream"),
  downloadUrl: (path: string) => "/api/2.0/fs/download" + q({ path }),
  async download(path: string, filename: string) {
    const tok = getToken();
    const res = await fetch(api.downloadUrl(path), { headers: tok ? { Authorization: `Bearer ${tok}` } : {} });
    if (!res.ok) throw new ApiError(res.status, "DOWNLOAD", `Download failed (${res.status})`);
    const url = URL.createObjectURL(await res.blob());
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  },
};

// ---------------------------------------------------------------- types
export interface Me {
  name: string;
  is_admin: boolean;
  groups: string[];
  home: string;
  database: string;
  display_name: string;
  email: string | null;
}
export interface CatalogInfo {
  name: string;
  owner: string;
  comment: string | null;
  created_at: string;
  updated_at: string;
}
export interface SchemaInfo extends CatalogInfo {
  catalog: string;
  full_name: string;
}
export interface TableInfo {
  catalog: string;
  schema_name: string;
  name: string;
  full_name: string;
  table_type: "MANAGED" | "EXTERNAL" | "VIEW";
  owner: string;
  comment: string | null;
  storage_location: string | null;
  view_definition: string | null;
  created_at: string;
  updated_at: string;
}
export interface ColumnInfo {
  name: string;
  type: string;
  nullable: boolean;
  position: number;
}
export interface TableDetail extends TableInfo {
  columns: ColumnInfo[];
  version: number | null;
  num_files?: number;
  small_files?: number;
  size_bytes?: number;
  partition_columns?: string[];
}
export interface VolumeInfo {
  catalog: string;
  schema_name: string;
  name: string;
  full_name: string;
  volume_type: "MANAGED" | "EXTERNAL";
  storage_location: string;
  owner: string;
  comment: string | null;
}
export interface Grant {
  securable_type: string;
  securable_name: string;
  principal: string;
  privilege: string;
  granted_by: string;
  granted_at: string;
}
export interface QueryResult {
  query_id: string;
  statement_type: string;
  columns: { name: string; type: string }[];
  rows: any[][];
  row_count: number;
  truncated: boolean;
  message: string | null;
  rows_affected: number | null;
  duration_ms: number;
  earlier: QueryResult[]; // of the statements before the last one
  session: { catalog: string | null; schema: string | null } | null;
}
export interface TaskDef {
  task_key: string;
  file_path: string;
  parameters: Record<string, any>;
  depends_on: string[];
  max_retries: number;
  retry_delay_seconds: number;
  timeout_seconds: number | null;
  queue: string;
}
export interface QueueInfo {
  name: string;
  waiting: number;
  running: number;
  slots: number;
  waiting_seconds: number | null;
  day: { tasks: number; mean_wait_seconds: number; longest_wait_seconds: number } | null;
}
export interface WorkerInfo {
  id: string;
  host: string;
  queues: string[];
  concurrency: number;
  started_at: string;
  running: number;
}
export interface Job {
  id: string;
  name: string;
  description: string | null;
  owner: string;
  schedule: { cron: string; timezone: string; paused: boolean } | null;
  next_run_at: string | null;
  max_concurrent_runs: number;
  timeout_seconds: number | null;
  tasks: TaskDef[];
  parameters: Record<string, any>;
  yaml_path: string | null;
  yaml_sha: string | null;
  created_at: string;
  updated_at: string;
  last_run?: { id: string; status: string; started_at: string | null; ended_at: string | null } | null;
}
export interface TaskRun {
  task_key: string;
  status: string;
  attempt: number;
  started_at: string | null;
  ended_at: string | null;
  exit_code: number | null;
  message: string | null;
  script_path: string | null;
  script_sha: string | null;
  host: string | null;
  worker: string | null;
  queue: string | null;
  engines: string | null;
  wait_seconds: number | null;
  sql_memory: number | null;
  python_memory: number | null;
  checks: { name: string; bad_rows: number }[];
}
interface LineageTask extends TaskRun {
  reads: string[];
  writes: string[];
  cells: { cell: string; reads: string[]; writes: string[] }[];
}
export interface LineageRun extends Omit<Run, "tasks" | "parameters" | "definition"> {
  tasks: LineageTask[];
}
export interface LoginResult {
  status: "OK" | "NEEDS_NAME";
  suggested_name?: string;
  token?: string;
  is_new?: boolean;
  email?: string;
  user?: { name: string; display_name: string; email: string; is_admin: boolean };
}
export interface Run {
  id: string;
  job_id: string;
  job_name: string;
  status: string;
  trigger: string;
  run_as: string;
  parameters: Record<string, any>;
  scheduled_for: string | null;
  created_at: string;
  started_at: string | null;
  ended_at: string | null;
  message: string | null;
  repairs: number;
  yaml_path: string | null;
  yaml_sha: string | null;
}
/** One run; the lists of runs come without the tasks. */
export interface RunDetail extends Run {
  tasks: TaskRun[];
  definition: TaskDef[];
}
export interface WsObject {
  name: string;
  path: string;
  type: "FILE" | "DIRECTORY";
  size: number | null;
  modified: string;
}
export interface HistoryRow {
  id: string;
  principal: string;
  statement: string;
  status: string;
  error: string | null;
  row_count: number | null;
  duration_ms: number | null;
  started_at: string;
}
