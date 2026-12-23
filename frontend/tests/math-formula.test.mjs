import assert from "node:assert/strict";
import test from "node:test";
import { withFormulaHtml } from "../lib/math-formula.ts";

test("solution formulas are typeset and unrelated fields are kept", () => {
  const result = withFormulaHtml({ status: "solved", answer: "x = 2", answer_latex: "x=2",
    steps: [{ title: "Solve", latex: "\\frac{4}{2}" }, { title: "Words only", latex: "" }] });
  assert.equal(result.status, "solved");
  assert.equal(result.answer, "x = 2");
  assert.match(result.answer_html, /class="katex-display"/);
  assert.match(result.steps[0].latex_html, /mfrac/);
  assert.equal(result.steps[0].title, "Solve");
  assert.equal(result.steps[1].latex_html, undefined);
});

test("upstream HTML never reaches the page", () => {
  const result = withFormulaHtml({ answer_html: "<img src=x onerror=alert(1)>",
    steps: [{ latex: "\\href{javascript:alert(1)}{x}", latex_html: "<script>alert(1)</script>" }, { latex_html: "<b>x</b>" }] });
  assert.equal(result.answer_html, undefined);
  assert.doesNotMatch(result.steps[0].latex_html, /<script|<a |href=/);
  assert.equal(result.steps[1].latex_html, undefined);
  assert.match(withFormulaHtml({ answer_latex: "<script>" }).answer_html, /&lt;/);
});

test("malformed formulas and non-object payloads do not throw", () => {
  assert.match(withFormulaHtml({ answer_latex: "\\frac{" }).answer_html, /katex-error/);
  assert.equal(withFormulaHtml(null), null);
  assert.deepEqual(withFormulaHtml([1]), [1]);
});
