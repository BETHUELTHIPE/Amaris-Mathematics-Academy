import "server-only";
import { headers } from "next/headers";

export async function currentRequestId(): Promise<string | undefined> {
  try {
    const h = await headers();
    const value = h.get("x-amaris-correlation-id") ?? h.get("x-correlation-id") ?? "";
    return /^AMR-[A-Za-z0-9-]{8,64}$/.test(value) ? value : undefined;
  } catch {
    // Static generation and background work do not have an inbound request.
    return undefined;
  }
}

export async function fetchDjango(input: string, init: RequestInit = {}): Promise<Response> {
  const id = await currentRequestId();
  if (!id) return fetch(input, init);
  const outbound = new Headers(init.headers);
  outbound.set("x-correlation-id", id);
  return fetch(input, { ...init, headers: outbound });
}
