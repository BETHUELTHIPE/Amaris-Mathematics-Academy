const DEFAULT_SITE_URL =
  "https://amaris-mathematics-academy.bethuelthipe.chatgpt.site";

function readEnvironmentValue(key: string): string | undefined {
  if (typeof process !== "undefined") {
    const processValue = process.env[key];
    if (processValue) return processValue;
  }

  return undefined;
}

export function getSupabaseConfig(): {
  url: string;
  publishableKey: string;
} | null {
  const url = readEnvironmentValue("SUPABASE_URL");
  const publishableKey = readEnvironmentValue("SUPABASE_PUBLISHABLE_KEY");

  if (!url || !publishableKey) return null;
  return { url, publishableKey };
}

export function requireSupabaseConfig() {
  const config = getSupabaseConfig();
  if (!config) {
    throw new Error("Student authentication is not configured.");
  }
  return config;
}

export function getSiteUrl(): string {
  return (readEnvironmentValue("SITE_URL") ?? DEFAULT_SITE_URL).replace(
    /\/$/,
    "",
  );
}

/** Whether this Supabase project has Google switched on; pressing the button otherwise shows a raw error. */
export async function isGoogleSignInAvailable(): Promise<boolean> {
  const config = getSupabaseConfig();
  if (!config) return false;

  try {
    const response = await fetch(new URL("/auth/v1/settings", config.url), {
      headers: { apikey: config.publishableKey },
      redirect: "manual",
      signal: AbortSignal.timeout(2_000),
      next: { revalidate: 60 },
    });
    if (!response.ok) return false;

    const settings = (await response.json()) as { external?: { google?: unknown } } | null;
    return settings?.external?.google === true;
  } catch {
    return false;
  }
}
