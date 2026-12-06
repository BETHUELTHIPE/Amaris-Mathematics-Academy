import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
const require = createRequire(import.meta.url);
const braces = require("braces");
const micromatch = require("micromatch");
assert.equal(require("braces/package.json").version, "3.0.4-amaris.1");
const bounded = (e) => e instanceof SyntaxError && /nesting exceeds the supported limit/.test(e.message);
test("bounds deeply nested patterns before recursive processing", () => {
  const pattern = "{".repeat(4000) + "a,b" + "}".repeat(4000);
  for (const fn of [braces, braces.parse, braces.compile, braces.expand, braces.stringify]) assert.throws(() => fn(pattern), bounded);
  assert.throws(() => micromatch.braces(pattern, {expand:true}), bounded);
  assert.throws(() => braces.parse(pattern, {maxDepth:5000}), bounded);
});
test("bounds unfinished braces, parentheses and direct AST input", () => {
  for (const pattern of ["{".repeat(4000), "(".repeat(4000)+"a"+")".repeat(4000)]) assert.throws(() => braces.parse(pattern), bounded);
  const ast = () => { let node={type:"text",value:"a",nodes:[]}; for(let i=0;i<100;i++) node={type:"root",nodes:[node]}; return node; };
  for(const fn of [braces.compile,braces.stringify,braces.expand]) assert.throws(() => fn(ast()), bounded);
});
test("preserves normal glob syntax and the supported boundary", () => {
  assert.doesNotThrow(() => braces.compile("{".repeat(64)+"a"+"}".repeat(64)));
  assert.deepEqual(braces.expand("{a,b}/{1..3}"),["a/1","a/2","a/3","b/1","b/2","b/3"]);
  assert.deepEqual(micromatch(["src/a.ts","src/b.tsx","src/c.js"],"src/*.{ts,tsx}"),["src/a.ts","src/b.tsx"]);
});
test("micromatch uses the same patched package", () => {
  assert.equal(createRequire(require.resolve("micromatch")).resolve("braces"), require.resolve("braces"));
});
