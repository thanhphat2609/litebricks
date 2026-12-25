import { WorkerInfo } from "../../../api";
import { fmtSeconds } from "../../../components/ui";

export interface Routing {
  master: string;
  queues: { name: string; waiting: number; running: number; slots: number }[];
  workers: (WorkerInfo & { tasks: { run_id: string; task_key: string; job_name: string }[] })[];
  machines: MachineWork[];
  runs: RoutedRun[];
}
export interface MachineWork {
  name: string;
  online: boolean;
  tasks: number;
  failed: number;
  moved: number;
  busy_seconds: number;
  queues: Record<string, number>;
  mean_wait_seconds: number | null;
}
export interface RoutedRun {
  id: string;
  status: string;
  created_at: string;
  job_name: string;
  machines: Record<string, number>;
  moved: number;
}
/** One time that a worker took a task. */
export interface Step {
  id: number;
  task_key: string;
  queue: string;
  worker: string;
  host: string;
  attempt: number;
  ready_at: number;
  taken_at: number;
  busy: number;
  places: number | null;
  ended_at: number | null;
  outcome: string | null;
  message: string | null;
}
export interface Route {
  id: string;
  job_id: string;
  job_name: string;
  status: string;
  now: number;
  steps: Step[];
  tasks: { task_key: string; status: string; queue: string; message: string | null }[];
}

/** "0.4 s": here parts of a second matter. */
export const seconds = (s: number) => (s < 10 ? `${Math.max(0, s).toFixed(1)} s` : fmtSeconds(s));

const ENDS: Record<string, string> = {
  SUCCESS: "finished",
  FAILED: "failed",
  TIMED_OUT: "ran out of time",
  CANCELED: "was canceled",
  LOST: "the worker stopped answering, so the task went back to the queue",
  RETURNED: "the worker was stopped, so the task went back to the queue",
};
export const endOf = (s: Step, now: number) => {
  const ran = seconds((s.ended_at ?? now) - s.taken_at);
  return s.outcome ? `${ENDS[s.outcome] ?? s.outcome.toLowerCase()} after ${ran}` : `running for ${ran}`;
};
