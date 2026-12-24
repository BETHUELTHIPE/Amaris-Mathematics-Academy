import assert from "node:assert/strict";
import { access, readFile } from "node:fs/promises";
import test from "node:test";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");

test("site motion respects reduced motion and never hides content in advance", async () => {
  const [css, script, layout] = await Promise.all([read("../app/globals.css"), read("../public/motion.js"), read("../app/layout.tsx")]);
  const motion = css.slice(css.indexOf("/* Motion and drawings."));
  const allowed = motion.match(/@media \(prefers-reduced-motion:no-preference\) \{[\s\S]*?\n\}/)?.[0] ?? "";
  for (const name of ["plot-line", "plot-point", "step-in", "stair-tread", "stair-riser", "hero-rise", "hero-settle"]) {
    assert.match(allowed, new RegExp(`\\.${name} \\{[^}]*animation:`), name);
    assert.doesNotMatch(css.replace(allowed, ""), new RegExp(`\\.${name} \\{[^}]*(animation|opacity|visibility):`), `${name} rests in its finished state`);
  }
  assert.match(script, /prefers-reduced-motion: reduce/);
  assert.match(script, /reduced\.matches\) continue/);
  assert.doesNotMatch(script, /classList|\.style\b|setAttribute/, "the script only animates; it leaves no hidden state behind");
  assert.match(layout, /<script src="\/motion\.js" defer \/>/);
  await access(new URL("../public/fonts/red-hat-display.woff2", import.meta.url));
});

test("the worked example on the home page is correct mathematics", async () => {
  const source = await read("../components/site/worked-example.tsx");
  for (const step of ["x² − 4x + 3 = 0", "(x − 1)(x − 3) = 0"]) assert.ok(source.includes(step), step);
  for (const x of [1, 3]) {
    assert.equal(x ** 2 - 4 * x + 3, 0);
    assert.ok(source.includes(`cx="${90 + 50 * x}" cy="118"`), `root ${x} sits on the x-axis of the graph`);
  }
});
