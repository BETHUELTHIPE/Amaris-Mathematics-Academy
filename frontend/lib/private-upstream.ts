/** Cloudflare Workers does not implement fetch redirect:"error".
 * Manual mode preserves the no-forward guarantee for student Bearer tokens. */
export async function fetchPrivateUpstream(
  input: string,
  init: RequestInit,
  transport: typeof fetch = fetch,
): Promise<Response> {
  const response = await transport(input, { ...init, redirect: "manual" });
  if ((response.status >= 300 && response.status < 400) || response.type === "opaqueredirect") {
    await response.body?.cancel().catch(() => undefined);
    throw new Error("The private student service returned an unexpected redirect.");
  }
  return response;
}
