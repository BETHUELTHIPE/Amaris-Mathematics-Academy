"use client";

import { useEffect, useRef, useState } from "react";
import { TutorPresenceCadence } from "@/lib/math-tutor-presence";

const endpoint = "/dashboard/ai-math-tutor/presence";

async function writePresence(active: boolean, signal?: AbortSignal) {
  return fetch(endpoint, {
    method: "POST",
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    body: active ? "{}" : '{"active":false}',
    keepalive: !active,
    signal,
  });
}

export function MathPresenceControl({ workspaceId }: { workspaceId: string }) {
  const [enabled, setEnabled] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [notice, setNotice] = useState("");
  const controller = useRef<AbortController | null>(null);

  useEffect(() => {
    if (!enabled) return;
    const workspace = document.getElementById(workspaceId);
    if (!workspace) return;
    let mounted = true;
    let inFlight = false;
    const cadence = new TutorPresenceCadence();
    const visible = () => document.visibilityState === "visible";

    async function maybeSend() {
      if (!mounted || inFlight || !cadence.takePulse(performance.now(), visible())) return;
      inFlight = true;
      const pending = new AbortController();
      controller.current = pending;
      try {
        const response = await writePresence(true, pending.signal);
        if (mounted) {
          setNotice(response.status === 204
            ? "Sharing recent activity while you use this workspace."
            : "Live status is unavailable. You can keep working.");
        }
      } catch {
        if (mounted && !pending.signal.aborted) setNotice("Live status is unavailable. You can keep working.");
      } finally {
        if (controller.current === pending) controller.current = null;
        inFlight = false;
      }
    }

    function onInteraction(event: Event) {
      if (!event.isTrusted || !visible()) return;
      if (event instanceof KeyboardEvent && event.repeat) return;
      cadence.noteInteraction(performance.now(), true);
      void maybeSend();
    }

    function onVisibility() {
      if (!visible()) cadence.clearInteraction();
    }

    // Turning the control on is itself an intentional interaction.
    cadence.noteInteraction(performance.now(), visible());
    void maybeSend();
    const events = ["pointerdown", "keydown", "input", "wheel"] as const;
    for (const event of events) workspace.addEventListener(event, onInteraction, { passive: true });
    document.addEventListener("visibilitychange", onVisibility);
    const timer = window.setInterval(() => void maybeSend(), 4_000);
    return () => {
      mounted = false;
      for (const event of events) workspace.removeEventListener(event, onInteraction);
      document.removeEventListener("visibilitychange", onVisibility);
      window.clearInterval(timer);
      controller.current?.abort();
    };
  }, [enabled, workspaceId]);

  async function toggle() {
    if (!enabled) {
      setNotice("Connecting live status…");
      setEnabled(true);
      return;
    }
    controller.current?.abort();
    setEnabled(false);
    setStopping(true);
    setNotice("Sharing is off in this tab.");
    try {
      const response = await writePresence(false, AbortSignal.timeout(6_000));
      if (response.status !== 204) setNotice("Sharing is off. Any recent signal will expire shortly.");
    } catch {
      setNotice("Sharing is off. Any recent signal will expire shortly.");
    } finally {
      setStopping(false);
    }
  }

  return <aside aria-labelledby="math-presence-title"
    className="mb-5 flex flex-wrap items-start justify-between gap-3 rounded-2xl border border-[#d8e4f2] bg-[#f7fbff] p-4 text-[#102b4e]">
    <div>
      <h2 id="math-presence-title" className="text-base font-bold">Live workspace status</h2>
      <p className="mt-1 text-sm text-[#3b5370]">Let Amaris count you as recently active here. This signal contains no answers, files or scores.</p>
      {notice && <p className="mt-1 text-sm font-semibold" role="status">{notice}</p>}
    </div>
    <button type="button" aria-pressed={enabled} disabled={stopping}
      className="min-h-11 rounded-lg border border-[#a8bdd8] bg-white px-3 text-sm font-bold text-[#103d73] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#155ab1] disabled:opacity-60"
      onClick={() => void toggle()}>
      {enabled ? "Stop sharing live status" : "Share live status"}
    </button>
  </aside>;
}
