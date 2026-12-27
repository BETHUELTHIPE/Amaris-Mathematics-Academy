// Sends pages compressed: about 350 KB of page text becomes about 50 KB, which matters most on mobile
// data. Built files are already compressed when the website is built (compressPublicAssets).
//
// Compressing a private page can leak its text if another site can make the browser ask for that page
// again and again and someone measures the sizes (the BREACH attack). So a page asked for with cookies
// is compressed only when the browser says that this website, or the visitor directly, asked for it.
import { Duplex } from "node:stream";
import { constants, createBrotliCompress, createGzip } from "node:zlib";

const TEXT = /^(?:text\/(?:html|plain|css|x-component|javascript|xml)|application\/(?:json|javascript|xml|manifest\+json)|image\/svg\+xml)\b/i;
const SMALLEST = 1024;

// Each piece of a page is sent as soon as it is ready, so a page that loads in parts still does.
const COMPRESSORS = {
  br: () => createBrotliCompress({
    flush: constants.BROTLI_OPERATION_FLUSH,
    params: { [constants.BROTLI_PARAM_QUALITY]: 4, [constants.BROTLI_PARAM_MODE]: constants.BROTLI_MODE_TEXT },
  }),
  gzip: () => createGzip({ level: 5, flush: constants.Z_SYNC_FLUSH }),
};

function accepted(header) {
  const offers = new Map(
    (header ?? "").toLowerCase().split(",").map((part) => {
      const [name, ...options] = part.split(";").map((text) => text.trim());
      const quality = options.find((option) => option.startsWith("q="));
      return [name, quality ? Number(quality.slice(2)) : 1];
    }),
  );
  return Object.keys(COMPRESSORS).find((name) => offers.get(name) > 0);
}

function safeToCompress(request) {
  if (!request.headers.has("cookie")) return true;
  return ["same-origin", "none"].includes(request.headers.get("sec-fetch-site"));
}

export function compressPage(request, response) {
  if (!response.body || request.method === "HEAD" || [204, 206, 304].includes(response.status)) return response;
  const { headers } = response;
  if (!TEXT.test(headers.get("content-type") ?? "") || headers.has("content-encoding")) return response;
  if (/\bno-transform\b/i.test(headers.get("cache-control") ?? "")) return response;
  if (headers.has("content-length") && Number(headers.get("content-length")) < SMALLEST) return response;

  const changed = new Headers(headers);
  if (!/(?:^|,)\s*(?:\*|accept-encoding)\s*(?:,|$)/i.test(headers.get("vary") ?? "")) {
    changed.append("vary", "Accept-Encoding");
  }
  const encoding = safeToCompress(request) && accepted(request.headers.get("accept-encoding"));
  let { body } = response;
  if (encoding) {
    changed.set("content-encoding", encoding);
    changed.delete("content-length");
    const etag = headers.get("etag");
    if (etag && !etag.startsWith("W/")) changed.set("etag", `W/${etag}`);
    body = body.pipeThrough(Duplex.toWeb(COMPRESSORS[encoding]()));
  }
  return new Response(body, { status: response.status, statusText: response.statusText, headers: changed });
}

export default async function compressPages(event, next) {
  const response = await next();
  return response instanceof Response ? compressPage(event.req, response) : response;
}
