// Builds pages on several processors. One Node process uses only one, which limited each copy of the
// website to about 70 pages a second. Nitro's own starter does the same, but never replaces a worker
// that stopped, so the website would slowly lose speed.
import cluster from "node:cluster";
import { availableParallelism } from "node:os";
import { pathToFileURL } from "node:url";

const RESTART_AFTER_MS = 1000;
const wanted = Number.parseInt(process.env.WEB_WORKERS ?? "", 10);
const count = wanted > 0 ? wanted : Math.min(4, availableParallelism());
const page = process.argv[2] ?? ".output/server/worker.mjs";

if (cluster.isPrimary) {
  let stopping = false;
  const start = (id) => {
    if (stopping) return;
    const worker = cluster.fork({ WORKER_ID: id });
    // While the website stops, a worker may be gone before it is told to disconnect. That is not a fault.
    worker.on("error", (error) => {
      if (!stopping) throw error;
    });
    worker.once("exit", (code, signal) => {
      if (stopping) return;
      console.error(`Website worker ${id} stopped (${signal ?? code}), starting it again`);
      setTimeout(start, RESTART_AFTER_MS, id);
    });
  };
  for (let id = 1; id <= count; id += 1) start(id);
  for (const signal of ["SIGTERM", "SIGINT"]) {
    process.on(signal, () => {
      stopping = true;
      for (const worker of Object.values(cluster.workers)) worker.process.kill(signal);
      cluster.disconnect(() => process.exit(0));
    });
  }
} else {
  await import(pathToFileURL(page).href);
}
