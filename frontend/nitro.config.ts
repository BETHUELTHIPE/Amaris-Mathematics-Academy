// Nitro runs the ECS frontend and does not execute the Cloudflare Worker
// entry point, so private student checkout/lesson headers need a Node policy.
// The directives below do not change script, image,
// upload or media fetch permissions on existing pages.
const studentCheckoutPolicy = [
  "base-uri 'self'",
  "object-src 'none'",
  "frame-ancestors 'none'",
  "form-action 'self' https://www.payfast.co.za https://sandbox.payfast.co.za",
  "frame-src 'self' https://www.youtube-nocookie.com https://player.vimeo.com",
].join("; ") + ";";

const studentHeaders = {
  "content-security-policy": studentCheckoutPolicy,
  "x-content-type-options": "nosniff",
  "x-frame-options": "DENY",
};

// Every page, sign-in included: no other site may show it in a frame, files keep their stated type,
// and browsers that have seen the site once always use https (ignored on a bare IP address and on http).
const everyPageHeaders = {
  "x-content-type-options": "nosniff",
  "x-frame-options": "DENY",
  "referrer-policy": "strict-origin-when-cross-origin",
  "content-security-policy": "base-uri 'self'; object-src 'none'; frame-ancestors 'none';",
  "strict-transport-security": "max-age=31536000",
};

const studentProtected = [
  "/dashboard", "/checkout", "/book-online-live-class", "/request-a-video",
  "/api/video-requests", "/learn",
];

export default {
  // Compress public static resources only, not personalized responses.
  compressPublicAssets: { gzip: true, brotli: true, zstd: false },
  routeRules: {
    "/**": { headers: everyPageHeaders },
    ...Object.fromEntries(
      studentProtected.flatMap((route) =>
        [route, route + "/**"].map((path) => [path, { headers: studentHeaders }]),
      ),
    ),
  },
};
