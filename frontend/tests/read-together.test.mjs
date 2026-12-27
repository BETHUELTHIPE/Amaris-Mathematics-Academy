import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { readTogether } from "../lib/read-together.ts";

function setUp({ ready = async () => {}, answers = {} } = {}) {
  const sent = [];
  const read = readTogether(ready, async (names) => {
    sent.push(names);
    return Object.fromEntries(names.map((name) => [name, answers[name] ?? { status: 200, data: `the ${name}` }]));
  });
  return { sent, read };
}

test("reads asked for at the same moment go out in one request", async () => {
  const { sent, read } = setUp();
  assert.deepEqual(await Promise.all([read("orders"), read("courses"), read("orders")]),
    ["the orders", "the courses", "the orders"]);
  assert.equal(await read("number"), "the number");
  assert.deepEqual(sent, [["courses", "orders"], ["number"]]);
});

test("a read that joins while the sign-in is checked is not lost", async () => {
  let checked;
  const { sent, read } = setUp({ ready: () => new Promise((resolve) => { checked = resolve; }) });
  const first = read("orders");
  await new Promise((resolve) => setTimeout(resolve, 5));
  const second = read("courses");
  checked();
  assert.deepEqual(await Promise.all([first, second]), ["the orders", "the courses"]);
  assert.deepEqual(sent, [["courses", "orders"]]);
});

test("one read that fails leaves the others alone", async () => {
  const { read } = setUp({ answers: { orders: { status: 503, data: null } } });
  const [orders, courses] = await Promise.allSettled([read("orders"), read("courses")]);
  assert.match(orders.reason.message, /\(503\): orders/);
  assert.equal(courses.value, "the courses");
});

test("a sign-in that ended fails these reads and not later ones", async () => {
  let ended = true;
  const { read } = setUp({ ready: async () => { if (ended) throw new Error("ended"); } });
  for (const result of await Promise.allSettled([read("orders"), read("courses")])) {
    assert.equal(result.reason.message, "ended");
  }
  ended = false;
  assert.equal(await read("orders"), "the orders");
});

test("the website and the student API know the same reads", async () => {
  const website = await readFile(new URL("../lib/student-api.ts", import.meta.url), "utf8");
  const api = await readFile(new URL("../../backend/content/student_reads.py", import.meta.url), "utf8");
  const names = (text) => [...text.matchAll(/"([a-z/-]+)"/g)].map((match) => match[1]).sort();
  assert.deepEqual(names(website.match(/type ReadName =([^;]+);/)[1]), names(api.match(/READS = \{([^}]+)\}/)[1]));
});
