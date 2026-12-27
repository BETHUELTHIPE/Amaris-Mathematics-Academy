/** Pages anyone may read without signing in, listed for search engines. */
export const publicPages = [
  "/",
  "/about",
  "/ai-guide",
  "/ai-software-developer",
  "/announcements",
  "/book-online-live-class",
  "/contact",
  "/courses",
  "/how-it-works",
  "/locations",
  "/matric-upgrades",
  "/payment-policy",
  "/pricing",
  "/privacy",
  "/register",
  "/request-a-video",
  "/schools",
  "/support-our-project",
  "/teachers",
  "/terms",
  "/tutor/apply",
  "/working-policy",
];

/** A test copy is reached by number or on one machine. Search engines must list only the real website. */
export function isPublicWebsite(site: string): boolean {
  const { hostname, protocol } = new URL(site);
  const numbered = /^[\d.]+$/.test(hostname) || hostname.startsWith("[");
  return protocol === "https:" && !numbered && hostname !== "localhost";
}
