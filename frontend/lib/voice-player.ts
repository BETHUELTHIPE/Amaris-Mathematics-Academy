/** Plays spoken audio through one element, so a tap can allow sound that arrives later. */
export type VoicePlayer = {
  /** Call inside a tap. Phones block sound that starts after a wait unless the element has already played. */
  allow: () => void;
  /** Resolves true when the sound finished and false when it was stopped. Rejects when it cannot play. */
  play: (source: string | Blob, rate?: number) => Promise<boolean>;
  stop: () => void;
};

/** A very short silent WAV: 44 header bytes, then 8-bit samples at their middle value. */
export function silentClip(): Blob {
  const samples = 400;
  const view = new DataView(new ArrayBuffer(44 + samples));
  const text = (offset: number, value: string) =>
    [...value].forEach((letter, index) => view.setUint8(offset + index, letter.charCodeAt(0)));
  text(0, "RIFF");
  view.setUint32(4, 36 + samples, true);
  text(8, "WAVEfmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, 8000, true);
  view.setUint32(28, 8000, true);
  view.setUint16(32, 1, true);
  view.setUint16(34, 8, true);
  text(36, "data");
  view.setUint32(40, samples, true);
  for (let index = 0; index < samples; index += 1) view.setUint8(44 + index, 128);
  return new Blob([view], { type: "audio/wav" });
}

export function createVoicePlayer(): VoicePlayer {
  let audio: HTMLAudioElement | null = null;
  let finish: ((completed: boolean) => void) | null = null;
  let objectUrl = "";

  function load(source: string | Blob): HTMLAudioElement {
    audio ??= new Audio();
    if (objectUrl) URL.revokeObjectURL(objectUrl);
    objectUrl = typeof source === "string" ? "" : URL.createObjectURL(source);
    audio.src = objectUrl || (source as string);
    return audio;
  }

  function stop() {
    audio?.pause();
    finish?.(false);
    finish = null;
  }

  return {
    allow() {
      stop();
      const element = load(silentClip());
      element.onended = null;
      element.onerror = null;
      void element.play().catch(() => { /* The later play reports the problem. */ });
    },
    play(source, rate = 1) {
      stop();
      const element = load(source);
      // Loading a new source resets playbackRate to the default rate.
      element.defaultPlaybackRate = rate;
      element.playbackRate = rate;
      return new Promise((resolve, reject) => {
        const settle = (completed: boolean) => {
          if (finish === settle) finish = null;
          resolve(completed);
        };
        finish = settle;
        const fail = () => {
          if (finish !== settle) return;
          finish = null;
          reject(new Error("The audio could not play."));
        };
        element.onended = () => settle(true);
        element.onerror = fail;
        element.play().catch(fail);
      });
    },
    stop,
  };
}
