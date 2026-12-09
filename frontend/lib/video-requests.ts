import { normalizeCmsApiBaseUrl } from "@/lib/cms-api-url";
import { createVideoRequestPackageCache } from "@/lib/video-request-package-cache";

export type VideoRequestPackage = {
  value: "chapter_topic" | "previous_assignment" | "previous_exam" | "complete_content";
  label: string;
  amount: string;
  currency: "ZAR";
};

const fallbackPackages: VideoRequestPackage[] = [
  { value: "chapter_topic", label: "Chapter or topic video", amount: "450.00", currency: "ZAR" },
  { value: "previous_assignment", label: "Previous assignment walkthrough", amount: "450.00", currency: "ZAR" },
  { value: "previous_exam", label: "Previous exam walkthrough", amount: "1800.00", currency: "ZAR" },
  { value: "complete_content", label: "Complete subject content", amount: "1800.00", currency: "ZAR" },
];

const revalidateSeconds = 300;

function isPackage(value: unknown): value is VideoRequestPackage {
  if (!value || typeof value !== "object") return false;
  const item = value as Partial<VideoRequestPackage>;
  return fallbackPackages.some(({ value: supported }) => supported === item.value)
    && typeof item.label === "string"
    && typeof item.amount === "string"
    && /^\d+\.\d{2}$/.test(item.amount)
    && item.currency === "ZAR";
}

async function fetchVideoRequestPackages(url: string): Promise<VideoRequestPackage[] | null> {
  try {
    const response = await fetch(url, {
      headers: { Accept: "application/json" },
      // One freshness owner: do not layer framework revalidation beneath the process cache.
      cache: "no-store",
      signal: AbortSignal.timeout(4_000),
    });
    if (!response.ok) return null;
    const data = (await response.json()) as unknown;
    return Array.isArray(data) && data.length > 0 && data.every(isPackage) ? data : null;
  } catch {
    return null;
  }
}

const getCachedPackages = createVideoRequestPackageCache(fetchVideoRequestPackages, revalidateSeconds * 1_000);

export async function getVideoRequestPackages(): Promise<VideoRequestPackage[]> {
  const configuredBaseUrl = process.env.CMS_API_URL?.trim();
  if (!configuredBaseUrl) return fallbackPackages;
  try {
    const baseUrl = normalizeCmsApiBaseUrl(configuredBaseUrl);
    return (await getCachedPackages(`${baseUrl}/video-requests/packages/`)) ?? fallbackPackages;
  } catch {
    return fallbackPackages;
  }
}
