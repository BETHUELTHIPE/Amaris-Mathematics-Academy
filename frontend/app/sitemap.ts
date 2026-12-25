import type { MetadataRoute } from "next";
import { getManagedCourses } from "@/lib/cms";
import { isPublicWebsite, publicPages } from "@/lib/public-pages";
import { getSiteUrl } from "@/lib/supabase/config";

export const dynamic = "force-dynamic";

export default async function sitemap(): Promise<MetadataRoute.Sitemap> {
  const site = getSiteUrl();
  if (!isPublicWebsite(site)) return [];

  const courses = await getManagedCourses();
  return [...publicPages, ...courses.map(({ slug }) => `/courses/${encodeURIComponent(slug)}`)].map((path) => ({
    url: new URL(path, site).href,
  }));
}
