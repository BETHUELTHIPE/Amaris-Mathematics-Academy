import { headers } from "next/headers";

/**
 * Passes the visitor's own address on, so that limits count each visitor and not the whole website as one.
 * The gateway adds the real address last. Anything before it could be made up.
 */
export async function visitorAddress(): Promise<Record<string, string>> {
  const address = (await headers()).get("x-forwarded-for")?.split(",").at(-1)?.trim();
  return address && /^[0-9a-fA-F.:]{3,45}$/.test(address) ? { "X-Forwarded-For": address } : {};
}
