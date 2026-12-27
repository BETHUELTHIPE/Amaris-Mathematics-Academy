import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as wait } from "node:timers/promises";
import test from "node:test";
import { fileURLToPath } from "node:url";

const starter = fileURLToPath(new URL("../node/cluster.mjs", import.meta.url));
const port = 38417;
const ask = async (path) => (await fetch(`http://127.0.0.1:${port}${path}`, { headers: { connection: "close" } })).text();

async function workers(expected) {
  let seen = new Set();
  for (let attempt = 0; attempt < 60 && seen.size < expected; attempt += 1) {
    await ask("/").then((pid) => seen.add(pid), () => wait(100));
  }
  return seen;
}

test("the website runs several workers, replaces one that stops, and shuts down when asked", async (t) => {
  const page = join(await mkdtemp(join(tmpdir(), "workers-")), "worker.mjs");
  await writeFile(page, `import { createServer } from "node:http";
createServer((request, reply) => {
  if (request.url === "/crash") process.exit(1);
  reply.end(String(process.pid));
}).listen(${port}, "127.0.0.1");`);
  const website = spawn(process.execPath, [starter, page], { env: { ...process.env, WEB_WORKERS: "2" }, stdio: "ignore" });
  t.after(() => website.kill("SIGKILL"));

  const first = await workers(2);
  assert.equal(first.size, 2);

  await ask("/crash").catch(() => undefined);
  await wait(1500);
  const second = await workers(2);
  assert.equal(second.size, 2);
  assert.equal([...second].filter((pid) => first.has(pid)).length, 1);

  website.kill("SIGTERM");
  const [code] = await once(website, "exit");
  assert.equal(code, 0);
});
