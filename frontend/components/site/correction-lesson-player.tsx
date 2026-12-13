"use client";

import { useEffect, useRef, useState } from "react";
import { vaultWatchUrl } from "@/lib/math-tutor-vault";

type Progress = { prefix_ms: number; finished: boolean };
type Segment = { start_ms: number; end_ms: number; duration_ms: number; ended: boolean };
type PlaybackClock = { elapsed: number; duration: number | null };
const MAX_MS = 30 * 60 * 1000;

function formatTime(seconds: number) {
  const whole = Math.floor(Math.max(0, seconds));
  const mins = Math.floor(whole / 60);
  const pastMinute = String(whole % 60).padStart(2, "0");
  return mins < 60 ? `${mins}:${pastMinute}`
    : `${Math.floor(mins / 60)}:${String(mins % 60).padStart(2, "0")}:${pastMinute}`;
}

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
  const [clock, setClock] = useState<PlaybackClock>({ elapsed: 0, duration: null });
  const [hasMetadata, setHasMetadata] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [repeat, setRepeat] = useState(false);
  const [replays, setReplays] = useState(0);
  const [playbackMessage, setPlaybackMessage] = useState("");
  const player = useRef<HTMLVideoElement>(null);
  const restarting = useRef(false);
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

  function updateClock(ended = false) {
    const media = player.current;
    if (!media) return;
    const elapsed = Number.isFinite(media.currentTime) ? Math.max(0, media.currentTime) : 0;
    const measured = Number.isFinite(media.duration) && media.duration > 0 ? media.duration : null;
    setClock(previous => {
      // Some browser-generated WebM files report Infinity until playback ends.
      const duration = measured ?? previous.duration ?? (ended && elapsed > 0 ? elapsed : null);
      const current = duration !== null ? Math.min(ended ? duration : elapsed, duration) : elapsed;
      return previous.elapsed === current && previous.duration === duration ? previous : { elapsed: current, duration };
    });
  }

  async function replay(fromEnded = false) {
    const media = player.current;
    if (!media || media.readyState < 1 || restarting.current) return;
    restarting.current = true;
    if (!fromEnded) record(true);
    setPlaybackMessage("");
    try {
      media.currentTime = 0;
      updateClock();
      await media.play();
      if (mounted.current) setReplays(count => count + 1);
    } catch (error) {
      if (mounted.current && !(error instanceof DOMException && error.name === "AbortError")) {
        setPlaybackMessage("Replay couldn’t start automatically. Use the video’s Play button to continue.");
      }
    } finally {
      restarting.current = false;
    }
  }

  function togglePlayback() {
    const media = player.current;
    if (!media) return;
    setPlaybackMessage("");
    if (!media.paused && !media.ended) {
      media.pause();
      return;
    }
    if (media.ended) {
      void replay(true);
      return;
    }
    void media.play().catch(error => {
      if (mounted.current && !(error instanceof DOMException && error.name === "AbortError")) {
        setPlaybackMessage("The video couldn’t start. Please try again.");
      }
    });
  }

  const elapsed = formatTime(clock.elapsed);
  const total = clock.duration === null ? null : formatTime(clock.duration);
  return <>
    <video ref={player} controls playsInline preload="metadata" disablePictureInPicture disableRemotePlayback
      controlsList="nodownload noremoteplayback nofullscreen" aria-label="Private AI whiteboard lesson"
      onContextMenu={event => event.preventDefault()} src={vaultWatchUrl(asset)}
      onLoadedMetadata={() => { setHasMetadata(true); updateClock(); }}
      onDurationChange={() => updateClock()} onSeeked={() => updateClock()}
      onTimeUpdate={() => { updateClock(); record(); }}
      onPlay={() => setPlaying(true)}
      onPause={() => { setPlaying(false); updateClock(); record(true); }}
      onEnded={() => {
        setPlaying(false);
        updateClock(true);
        // Do not set video.loop: native looping suppresses the ended event
        // needed for the existing continuous-watch completion check.
        record(true, true);
        if (repeat) void replay(true);
      }}
      className="w-full rounded-xl bg-[#0b2247]" />
    <section aria-label="Lesson playback controls" className="space-y-2 rounded-xl border border-[#dce4ef] bg-[#f7faff] p-3 text-sm text-[#0b2347]">
      <div className="flex flex-wrap items-center justify-between gap-1 tabular-nums">
        <span>Elapsed <strong>{elapsed}</strong></span>
        <span>Length <strong>{total ?? (hasMetadata ? "Not reported yet" : "Loading…")}</strong></span>
      </div>
      {clock.duration === null ? <div aria-hidden="true" className="h-2 rounded-full bg-[#dce4ef]" /> : (
        <progress aria-label="Video playback progress" aria-valuetext={`${elapsed} of ${total}`}
          className="block h-2 w-full accent-[#245aab]" max={clock.duration} value={clock.elapsed} />
      )}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
        <button type="button" onClick={togglePlayback}
          className="min-h-11 rounded-lg bg-[#0b2a5b] px-3 font-bold text-white hover:bg-[#1a457e] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0b2a5b]">
          {playing ? "Stop video" : "Start video"}
        </button>
        <button type="button" disabled={!hasMetadata} onClick={() => void replay()}
          className="min-h-11 rounded-lg border border-[#aebed4] bg-white px-3 font-semibold focus-visible:outline-2 focus-visible:outline-offset-2 disabled:opacity-60">
          Replay from start
        </button>
        <label className="flex min-h-11 items-center gap-2 font-semibold">
          <input type="checkbox" className="size-4 accent-[#245aab]" checked={repeat} onChange={event => setRepeat(event.target.checked)} />
          Repeat automatically
        </label>
        <span className="tabular-nums text-[#455775]">Replays this visit: {replays}</span>
      </div>
      {playbackMessage && <p role="status">{playbackMessage}</p>}
    </section>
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
