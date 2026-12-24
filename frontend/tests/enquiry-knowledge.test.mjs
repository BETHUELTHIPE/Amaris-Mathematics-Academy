import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { readFile } from "node:fs/promises";
import test from "node:test";

const root = new URL("../", import.meta.url);
const pages = JSON.parse(await readFile(new URL("../backend/content/data/website_pages.json", root), "utf8"));
const read = async (sources) => (await Promise.all(sources.map((path) => readFile(new URL(path, root), "utf8")))).join("\n");
const page = (path) => pages.find((entry) => entry.path === path);
const fix = "Update backend/content/data/website_pages.json, the text Amaris AI answers enquiries from.";

test("Amaris AI answers enquiries only from text that is on the website's pages", async () => {
  for (const { path, sources, text } of pages) {
    if (sources.includes("lib/policies.json")) continue; // Compared in full below.
    const source = (await read(sources)).replaceAll('\\"', '"').replace(/<[^>]+>/g, "").replace(/\s+/g, " ");
    for (const entry of text) {
      // A titled entry joins two texts of the page, a title and its body.
      const cut = entry.search(/[:?] /);
      const parts = source.includes(entry) || cut < 0 ? [entry] : [entry.slice(0, cut), entry.slice(cut + 2)];
      for (const part of parts) assert.ok(source.includes(part), `${path} no longer says: ${part}\n${fix}`);
    }
  }
});

test("Amaris AI knows every section of the policies and every published answer", async () => {
  const policies = JSON.parse(await read(["lib/policies.json"]));
  for (const kind of ["payment", "working"]) {
    const { effective, intro, sections } = policies[kind];
    assert.deepEqual(page(`/${kind}-policy`).text, [`Effective ${effective}`, intro, ...sections.map(({ title, body }) => `${title}: ${body}`)], fix);
  }
  for (const [path, name] of [["/terms", "sections"], ["/privacy", "sections"], ["/matric-upgrades", "faqs"], ["/ai-software-developer", "faqs"]]) {
    const source = await read(page(path).sources);
    const start = source.indexOf(`const ${name} = [`);
    const list = source.slice(start, source.indexOf("\n];", start));
    const texts = [...list.matchAll(/"((?:[^"\\]|\\.)*)"/g)].map((match) => JSON.parse(`"${match[1]}"`));
    assert.ok(texts.length >= 10, `${path} ${name} was not found`);
    for (const text of texts) assert.ok(page(path).text.some((entry) => entry.includes(text)), `${path} is missing: ${text}\n${fix}`);
  }
});

test("Amaris AI links to real pages and gives the website's WhatsApp number", async () => {
  for (const { path } of pages) assert.ok(existsSync(new URL(`app${path}/page.tsx`, root)), path);
  const service = await readFile(new URL("../backend/content/services/enquiry_autoreply.py", root), "utf8");
  const brand = await read(["lib/brand.ts"]);
  assert.equal(service.match(/WHATSAPP_NUMBER = "([^"]+)"/)[1], brand.match(/whatsappDisplay: "([^"]+)"/)[1]);
});

test("visitors are told that Amaris AI writes the first reply", async () => {
  assert.match(await read(["app/contact/page.tsx"]), /Amaris AI, our automated assistant, writes the first reply/);
  assert.match(await read(["app/privacy/page.tsx"]), /"Enquiry form", "When you send an enquiry, Amaris AI/);
});
