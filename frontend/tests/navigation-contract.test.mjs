import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const cmsSource = await readFile(new URL("../lib/cms.ts", import.meta.url), "utf8");
const headerSource = await readFile(
  new URL("../components/site/header.tsx", import.meta.url),
  "utf8",
);
const footerSource = await readFile(new URL("../components/site/footer.tsx", import.meta.url), "utf8");
const authControlsSource = await readFile(
  new URL("../components/site/auth-controls.tsx", import.meta.url),
  "utf8",
);

const requiredLinks = [
  ["/courses", "Courses"],
  ["/how-it-works", "How it works"],
  ["/pricing", "Pricing"],
  ["/matric-upgrades", "Matric Upgrades"],
  ["/ai-software-developer", "AI Software Developer"],
  ["/about", "About"],
  ["/announcements", "Announcements"],
  ["/request-a-video", "Request a topic video"],
  ["/book-online-live-class", "Book online live class"],
  ["/contact", "Contact"],
];

test("keeps all core public pages in managed navigation", () => {
  for (const [url, label] of requiredLinks) {
    assert.ok(cmsSource.includes(`label: "${label}"`), `missing ${label} label`);
    assert.ok(cmsSource.includes(`url: "${url}"`), `missing ${url} URL`);
  }
  assert.match(cmsSource, /location: "both" as const/);
  assert.match(cmsSource, /order: requiredItem\.order/);
  assert.match(cmsSource, /return \[\.\.\.requiredItems, \.\.\.customItems\]/);
});

test("keeps the renamed video link when a CMS entry has the old wording", () => {
  assert.match(
    cmsSource,
    /label: requiredItem\.url === "\/request-a-video" \? requiredItem\.label : managedItem\.label/,
  );
  assert.doesNotMatch(cmsSource, /label: "Request a video"/);
});

test("keeps Book online live class immediately next to Contact", () => {
  assert.match(
    cmsSource,
    /label: "Book online live class"[\s\S]*order: 45[\s\S]*label: "Contact"[\s\S]*order: 50/,
  );
  assert.match(cmsSource, /function keepBookingNextToContact/);
  assert.match(cmsSource, /return keepBookingNextToContact\(items\)/);
});

test("renders managed links in desktop and mobile header navigation", () => {
  assert.match(headerSource, /getManagedNavigation\("header"\)/);
  assert.match(headerSource, /<AuthControls links=\{links\}/);
  assert.match(authControlsSource, /<HeaderNavigation links=\{links\}/);
});


test("footer retains payment policies and a validated Django Admin destination", () => {
  assert.match(footerSource, /getDjangoAdminUrl/);
  assert.match(footerSource, /new URL\("\/admin\/", origin\)/);
  assert.match(footerSource, /href=\{djangoAdminUrl\}/);
  assert.match(footerSource, /href="\/payment-policy"/);
  assert.match(footerSource, /href="\/working-policy"/);
});

test("shows the official logo beside Amaris on desktop and mobile", () => {
  const logo = headerSource.match(/<Image\s+src=\{academyBrand\.logoPath\}[\s\S]+?\/>/)?.[0];
  assert.ok(logo, "the header must render the configured logo as an image");
  assert.match(logo, /\bunoptimized\b/);
  assert.match(logo, /\bsize-12\b/);
  assert.match(logo, /\bsm:size-14\b/);
  assert.doesNotMatch(logo, /\bhidden\b/);
});
