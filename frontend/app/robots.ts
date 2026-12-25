import type { MetadataRoute } from "next";
import { isPublicWebsite } from "@/lib/public-pages";
import { getSiteUrl } from "@/lib/supabase/config";

// The address is known only while the website runs, so this cannot be fixed at build time.
export const dynamic = "force-dynamic";

export default function robots(): MetadataRoute.Robots {
  const site = getSiteUrl();
  if (!isPublicWebsite(site)) return { rules: { userAgent: "*", disallow: "/" } };

  return {
    rules: {
      userAgent: "*",
      allow: "/",
      disallow: ["/admin/", "/api/", "/account/", "/auth/", "/checkout/", "/dashboard", "/learn/", "/parent-reports/", "/payments/", "/tutor/dashboard"],
    },
    sitemap: `${site}/sitemap.xml`,
  };
}
