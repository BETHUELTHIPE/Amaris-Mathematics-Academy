import katex from "katex";

type Json = Record<string, unknown>;

function formulaHtml(latex: unknown) {
  if (typeof latex !== "string" || !latex) return undefined;
  return katex.renderToString(latex, { displayMode: true, throwOnError: false, trust: false, maxExpand: 200, maxSize: 12 });
}

/**
 * Typeset a solution's formulas on the server, so students do not download the
 * formula library. The `*_html` fields always come from here: a value sent by
 * the upstream service is replaced or dropped, never passed to the page.
 */
export function withFormulaHtml(payload: unknown) {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) return payload;
  const answer = payload as Json;
  return {
    ...answer,
    answer_html: formulaHtml(answer.answer_latex),
    ...(Array.isArray(answer.steps) ? {
      steps: answer.steps.map((step: unknown) => step && typeof step === "object"
        ? { ...step, latex_html: formulaHtml((step as Json).latex) } : step),
    } : {}),
  };
}
