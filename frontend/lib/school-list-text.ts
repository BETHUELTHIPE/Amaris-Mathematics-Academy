export type TypedLearner = { name: string; email: string; class_name: string };

/** The most learners that can be added at once. The school API checks the same number. */
export const MAX_LEARNERS_AT_ONCE = 500;

/**
 * Learners pasted from a spreadsheet or typed one on a line: a name, an email address and, if wanted, a class.
 * The address is found by its @, so the order of the first columns does not matter.
 */
export function readLearnerList(text: string): { learners: TypedLearner[]; unread: string[] } {
  const learners: TypedLearner[] = [];
  const unread: string[] = [];
  for (const line of text.split(/\r?\n/)) {
    const cells = line.split(line.includes("\t") ? "\t" : /[,;]/).map((cell) => cell.trim().replace(/^"|"$/g, "").trim());
    if (!cells.some(Boolean)) continue;
    const at = cells.findIndex((cell) => cell.includes("@"));
    if (at < 0) {
      // The headings of a spreadsheet are not a learner.
      if (!/e-?mail/i.test(line)) unread.push(line.trim().slice(0, 80));
      continue;
    }
    const before = cells.slice(0, at).filter(Boolean);
    const after = cells.slice(at + 1).filter(Boolean);
    const name = before.length ? before.join(" ") : after.shift() ?? "";
    learners.push({ name, email: cells[at], class_name: after[0] ?? "" });
  }
  return { learners, unread };
}
