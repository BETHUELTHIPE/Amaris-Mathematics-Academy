/** Keep this paired with the Tutor gateways that verify their own requests. */
export function hasTutorRequestAuthentication(path: string): boolean {
  return ["/dashboard/ai-math-tutor/vault", "/dashboard/ai-math-tutor/activities"]
    .some((prefix) => path === prefix || path.startsWith(prefix + "/"));
}
