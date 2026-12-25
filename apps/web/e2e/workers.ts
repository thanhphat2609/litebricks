import { startWorker } from "./helpers";

/** Two worker "VMs" for the pictures: the job tasks, and the open notebooks. */
export default async function workers() {
  const stop = [
    await startWorker("worker-1"),
    await startWorker("worker-2"),
    await startWorker("master", ["interactive"]),
  ];
  return () => stop.forEach((s) => s());
}
