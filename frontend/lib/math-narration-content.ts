/** Only the two Amaris server-side narration representations may pass through. */
export function isMathNarrationMime(value: string | null | undefined): boolean {
  const mime = value?.split(";", 1)[0]?.trim().toLowerCase();
  return mime === "audio/wav" || mime === "audio/mpeg";
}
