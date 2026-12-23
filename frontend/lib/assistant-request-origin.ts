export function assistantRequestOrigin(request: Request): string {
  const directOrigin = new URL(request.url).origin;
  const host = request.headers.get("host");
  const forwardedHost = request.headers.get("x-forwarded-host");

  // The AWS gateway validates the public Host before forwarding HTTPS to Node.
  // A forwarded host alone cannot choose the origin accepted for a write.
  if (
    request.headers.get("x-forwarded-proto") === "https" &&
    host &&
    (!forwardedHost || forwardedHost === host) &&
    /^(?:[a-z\d.-]+|\[[\da-f:]+\])(?::\d{1,5})?$/i.test(host)
  ) {
    try {
      return new URL(`https://${host}`).origin;
    } catch {
      return directOrigin;
    }
  }

  return directOrigin;
}
