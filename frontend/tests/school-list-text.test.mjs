import assert from "node:assert/strict";
import test from "node:test";
import { readLearnerList } from "../lib/school-list-text.ts";

test("reads learners copied from Excel, and leaves out the headings", () => {
  const { learners, unread } = readLearnerList("Name\tSurname\tEmail\tClass\r\nLerato\tMokoena\tlerato@example.test\t10B\r\n\r\n");
  assert.deepEqual(learners, [{ name: "Lerato Mokoena", email: "lerato@example.test", class_name: "10B" }]);
  assert.deepEqual(unread, []);
});

test("reads typed lines, with the email address first or last, and without a class", () => {
  const { learners } = readLearnerList('"Sipho Dube"; sipho@example.test\nanna@example.test, Anna Nel, 8A\nonly@example.test');
  assert.deepEqual(learners, [
    { name: "Sipho Dube", email: "sipho@example.test", class_name: "" },
    { name: "Anna Nel", email: "anna@example.test", class_name: "8A" },
    { name: "", email: "only@example.test", class_name: "" },
  ]);
});

test("names the lines that have no email address", () => {
  const { learners, unread } = readLearnerList("Lerato Mokoena, 10B");
  assert.deepEqual(learners, []);
  assert.deepEqual(unread, ["Lerato Mokoena, 10B"]);
});
