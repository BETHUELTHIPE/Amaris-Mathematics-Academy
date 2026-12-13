"use client";

import { useEffect, useRef, useState } from "react";
import { vaultWatchUrl } from "@/lib/math-tutor-vault";

type Progress = { prefix_ms: number; finished: boolean };
type Segment = { start_ms: number; end_ms: number; duration_ms: number; ended: boolean };
const MAX_MS = 30 * 60 * 1000;

function observedSegment(media: HTMLVideoElement, prefix: number, ended: boolean): Segment | null {
  const measured = Number.isFinite(media.duration) ? media.duration : ended ? media.currentTime : 0;
  const duration = Math.round(Math.max(0, measured) * 1000);
  if (duration > MAX_MS || (ended && duration < 1000)) return null;
  for (let i = 0; i < media.played.length; i++) {
    const start = Math.round(media.played.start(i) * 1000);
    const end = Math.round(media.played.end(i) * 1000);
    if (start <= prefix + 250 && end > start && end <= MAX_MS && (end > prefix || ended)) {
      return { start_ms: start, end_ms: end, duration_ms: duration, ended };
    }
  }
  return null;
}

export function CorrectionLessonPlayer({ asset, onStage }: { asset: string; onStage: () => void }) {
  const [status, setStatus] = useState<Progress>({ prefix_ms: 0, finished: false });
  const [canTrack, setCanTrack] = useState(false);
  const player = useRef<HTMLVideoElement>(null);
  const saved = useRef<Progress>({ prefix_ms: 0, finished: false });
  const inFlight = useRef(false);
  const pending = useRef<Segment | null>(null);
  const last = useRef(-Infinity);
  const mounted = useRef(false);
  const path = "/dashboard/ai-math-tutor/vault/" + asset + "/progress";

  useEffect(() => {
    mounted.current = true;
    const controller = new AbortController();
    fetch(path, { cache: "no-store", signal: controller.signal }).then(async response => {
      if (!response.ok) return;
      const initial = await response.json() as Progress;
      if (controller.signal.aborted) return;
      saved.current = initial;
      setStatus(initial);
      setCanTrack(true);
    }).catch(() => undefined);
    return () => { mounted.current = false; controller.abort(); };
  }, [path]);

  async function send() {
    if (inFlight.current || !pending.current || !mounted.current) return;
    inFlight.current = true;
    const packet = pending.current;
    pending.current = null;
    try {
      const response = await fetch(path, {
        method: "POST", cache: "no-store", keepalive: packet.ended,
        headers: { "Content-Type": "application/json" }, body: JSON.stringify(packet),
      });
      if (!response.ok || !mounted.current) return;
      const result = await response.json() as Progress;
      const announced = (!saved.current.prefix_ms && result.prefix_ms > 0) || (!saved.current.finished && result.finished);
      saved.current = result;
      setStatus(result);
      if (announced) onStage();
    } catch {
      // Playback remains available if progress recording has an interruption.
    } finally {
      inFlight.current = false;
      if (pending.current && mounted.current && !saved.current.finished) void send();
    }
  }

  function record(force = false, ended = false) {
    const media = player.current;
    if (!media || !canTrack || saved.current.finished || media.seeking) return;
    const tick = performance.now();
    if (!force && tick - last.current < 3900) return;
    const segment = observedSegment(media, saved.current.prefix_ms, ended);
    if (!segment || (!ended && segment.end_ms < 1800)) return;
    last.current = tick;
    if (!saved.current.prefix_ms && segment.end_ms > 6000) {
      segment.end_ms = 6000;
      segment.ended = false;
    }
    if (!pending.current?.ended) pending.current = segment;
    void send();
  }

  return <>
    <video ref={player} controls playsInline preload="metadata" disablePictureInPicture disableRemotePlayback
      controlsList="nodownload noremoteplayback nofullscreen" aria-label="Private AI whiteboard lesson"
      onContextMenu={event => event.preventDefault()} src={vaultWatchUrl(asset)}
      onTimeUpdate={() => record()} onPause={() => record(true)} onEnded={() => record(true, true)}
      className="w-full rounded-xl bg-[#0b2247]" />
    {canTrack && <div aria-live="polite" className="mt-2 rounded-lg bg-[#f2f6fb] p-2 text-sm text-[#0b2347]">
      {status.finished ? "Thanks for watching and learning with Amaris!" : status.prefix_ms > 0 ? <>
        Your viewing progress is saved.
        <button type="button" className="ml-2 min-h-11 font-semibold underline" onClick={() => {
          if (player.current) player.current.currentTime = Math.max(0, status.prefix_ms / 1000 - 0.25);
        }}>Resume where I stopped</button>
      </> : "Your progress will be saved as you watch from the beginning."}
    </div>}
  </>;
}
