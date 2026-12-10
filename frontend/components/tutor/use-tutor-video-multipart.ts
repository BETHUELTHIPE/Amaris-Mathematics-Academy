"use client";

import { useRef, useState } from "react";

export const MULTIPART_THRESHOLD = 128 * 1024 * 1024;
const MAX_PART_SIZE = 5 * 1024 * 1024 * 1024;
const MAX_PARTS = 10_000;
export const MAX_PRIVATE_VIDEO_BYTES = MAX_PART_SIZE * MAX_PARTS;

type Part = { part_number: number; url: string };
type Plan = { asset_id: string; ticket: string; part_size: number; part_count: number };
type Session = Plan & { file: File; uploaded: Set<number>; bytes: number };
type Start = { request_id?: string; filename: string; size: number; title?: string };

async function operation<T>(action: string, fields: object, signal?: AbortSignal): Promise<T> {
  const response = await fetch("/api/tutor-videos", {
    method: "POST",
    cache: "no-store",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify({ action, ...fields }),
    signal,
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) throw new Error(body?.detail ?? "The private upload connection was interrupted. Try again.");
  return body as T;
}

function assertPlan(plan: Plan, size: number) {
  if (!plan?.ticket || !plan.asset_id || !Number.isSafeInteger(plan.part_size)
      || plan.part_size < 5 * 1024 * 1024 || plan.part_size > MAX_PART_SIZE
      || !Number.isSafeInteger(plan.part_count) || plan.part_count > MAX_PARTS
      || plan.part_count !== Math.ceil(size / plan.part_size)) {
    throw new Error("S3 returned an unrecognized upload plan.");
  }
}

async function sendPart(url: string, body: Blob, signal: AbortSignal, progress: (bytes: number) => void) {
  signal.throwIfAborted();
  return new Promise<void>((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("PUT", url);
    const stop = () => request.abort();
    const done = () => signal.removeEventListener("abort", stop);
    signal.addEventListener("abort", stop, { once: true });
    request.upload.onprogress = event => progress(Math.min(body.size, event.loaded));
    request.onload = () => {
      done();
      if (request.status === 200) resolve();
      else reject(new Error("AWS S3 did not accept a video part. Retry the upload."));
    };
    request.onerror = () => { done(); reject(new Error("The S3 connection was interrupted.")); };
    request.onabort = () => { done(); reject(new DOMException("Upload cancelled", "AbortError")); };
    request.send(body);
  });
}

export function useTutorVideoMultipart(requested: boolean) {
  const prefix = requested ? "request-multipart-" : "multipart-";
  const session = useRef<Session | null>(null);
  const current = useRef<Promise<unknown> | null>(null);
  const active = useRef<AbortController | null>(null);
  const cancellation = useRef(false);
  const [pending, setPending] = useState(false);
  const [cancelling, setCancelling] = useState(false);

  async function run<T>(file: File, args: Start, progress: (fraction: number) => void): Promise<T> {
    if (current.current || cancellation.current) throw new Error("Wait for the current upload step.");
    if (file.size > MAX_PRIVATE_VIDEO_BYTES) throw new Error("This file is larger than the Amazon S3 object limit.");
    const controller = new AbortController();
    active.current = controller;
    const signal = controller.signal;
    const task = (async () => {
      let state = session.current;
      if (!state) {
        // Let creation acknowledge its ID even if Cancel is pressed; then abort it.
        const plan = await operation<Plan>(prefix + "start", args);
        assertPlan(plan, file.size);
        state = { ...plan, file, uploaded: new Set(), bytes: 0 };
        session.current = state;
        setPending(true);
      }
      const setup = state;
      if (setup.file !== file) throw new Error("Cancel the pending upload before choosing a different file.");
      const identity = { asset_id: setup.asset_id, ticket: setup.ticket };
      signal.throwIfAborted();
      progress(setup.bytes / file.size);
      // At most three parallel parts. Each part is a Blob slice, never a copied ArrayBuffer.
      for (let start = 1; start <= setup.part_count; start += 3) {
        const numbers = Array.from({ length: Math.min(3, setup.part_count - start + 1) }, (_, index) => start + index)
          .filter(number => !setup.uploaded.has(number));
        if (!numbers.length) continue;
        const loaded = new Map<number, number>();
        const announce = () => progress(Math.min(1, (setup.bytes + Array.from(loaded.values()).reduce((a, b) => a + b, 0)) / file.size));
        const sign = (ids: number[]) => operation<{ parts: Part[] }>(prefix + "sign-parts", { ...identity, numbers: ids }, signal);
        const batch = (await sign(numbers)).parts;
        const results = await Promise.allSettled(numbers.map(async number => {
          const from = (number - 1) * setup.part_size;
          const blob = file.slice(from, Math.min(file.size, from + setup.part_size));
          for (let retry = 0; retry < 3; retry++) {
            signal.throwIfAborted();
            const signed = (retry === 0 ? batch : (await sign([number])).parts).find(part => part.part_number === number);
            if (!signed) throw new Error("S3 did not issue this upload part.");
            try {
              await sendPart(signed.url, blob, signal, bytes => { loaded.set(number, bytes); announce(); });
              setup.uploaded.add(number);
              setup.bytes += blob.size;
              loaded.delete(number);
              announce();
              return;
            } catch (error) {
              loaded.delete(number);
              if (signal.aborted || retry === 2) throw error;
              await new Promise(resolve => setTimeout(resolve, 400 * (retry + 1)));
            }
          }
        }));
        const failure = results.find(result => result.status === "rejected");
        if (failure) throw failure.reason;
      }
      // S3 checks its own complete manifest. No browser ETag/CORS exposure is needed.
      const result = await operation<T>(prefix + "complete", identity, signal);
      session.current = null;
      setPending(false);
      return result;
    })();
    current.current = task;
    try {
      return await task;
    } finally {
      active.current = null;
      current.current = null;
    }
  }

  async function cancel() {
    if (cancellation.current) return;
    cancellation.current = true;
    setCancelling(true);
    active.current?.abort();
    try {
      await current.current?.catch(() => undefined);
      const state = session.current;
      if (state) {
        await operation(prefix + "cancel", { asset_id: state.asset_id, ticket: state.ticket });
      }
      session.current = null;
      setPending(false);
    } finally {
      cancellation.current = false;
      setCancelling(false);
    }
  }

  return { run, cancel, pending, cancelling };
}
