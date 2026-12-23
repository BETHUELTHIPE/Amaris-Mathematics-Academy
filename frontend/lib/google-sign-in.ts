export const GOOGLE_SIGN_IN_MESSAGES = {
  unavailable: "Google sign-in is unavailable at the moment. Please use your email instead.",
  failed: "Google sign-in could not be completed. Please try again, or use your email.",
  unverified: "Google sign-in could not be verified. Please verify your email first.",
} as const;

/** Sends people back to the sign-in page they came from, with the reason. */
export function googleSignInErrorPath(
  next: string,
  reason: keyof typeof GOOGLE_SIGN_IN_MESSAGES,
): string {
  const { pathname } = new URL(next, "https://amaris.invalid");
  const within = (base: string) => pathname === base || pathname.startsWith(`${base}/`);
  const params = new URLSearchParams({ error: GOOGLE_SIGN_IN_MESSAGES[reason] });

  if (within("/tutor/apply")) return `/tutor/apply/login?${params}`;
  if (within("/tutor")) return `/tutor/login?${params}`;
  params.set("next", next);
  return `/login?${params}`;
}

export function isGoogleSignInMessage(message: string): boolean {
  return Object.values<string>(GOOGLE_SIGN_IN_MESSAGES).includes(message);
}
