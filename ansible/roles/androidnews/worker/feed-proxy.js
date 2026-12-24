// AndroidNews feed proxy for lemdro.id.
// Fetches only the two Valnet RSS feeds that block the OVH server IP.
// Also serves Android Authority article images under /aa-img/<YYYY>/<MM>/<file>,
// because AA's image host challenges the OVH server IP (pict-rs thumbnails).
// Not an open proxy: feed paths are a hard allowlist, image paths must match
// a strict pattern on one fixed upstream host, and query strings are ignored.

const FEEDS = Object.freeze({
  "/androidpolice": "https://www.androidpolice.com/feed/news/",
  "/xda": "https://www.xda-developers.com/feed/news/",
});

const UPSTREAM_UA = "AndroidNewsBot/2.0 (lemdro.id; via cloudflare worker)";
const UPSTREAM_ACCEPT =
  "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.8";
const CACHE_TTL_SECONDS = 600;

const AA_IMG_PREFIX = "/aa-img/";
const AA_IMG_PATH = /^\d{4}\/\d{2}\/[A-Za-z0-9._-]+\.(jpe?g|png|webp|gif|avif)$/;
const AA_UPLOADS = "https://www.androidauthority.com/wp-content/uploads/";
const AA_IMG_UA =
  "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36";
const IMAGE_CACHE_TTL_SECONDS = 86400;
const IMAGE_MAX_BYTES = 20 * 1024 * 1024;

export default {
  async fetch(request, _env, ctx) {
    if (request.method !== "GET") {
      return notFound();
    }

    const url = new URL(request.url);
    let path = url.pathname;

    if (path.startsWith(AA_IMG_PREFIX)) {
      return handleAaImage(path.slice(AA_IMG_PREFIX.length), ctx);
    }

    if (path.length > 1 && path.endsWith("/")) {
      path = path.slice(0, -1);
    }

    const upstreamUrl = FEEDS[path];
    if (!upstreamUrl) {
      return notFound();
    }

    // Cache key is the allowlisted path only. Query strings are never used.
    const cache = caches.default;
    const cacheKey = new Request(
      `https://androidnews-feed-proxy.internal${path}`,
      { method: "GET" },
    );
    const cached = await cache.match(cacheKey);
    if (cached) {
      return cached;
    }

    let upstream;
    try {
      upstream = await fetch(upstreamUrl, {
        method: "GET",
        headers: {
          "User-Agent": UPSTREAM_UA,
          Accept: UPSTREAM_ACCEPT,
        },
        cf: {
          cacheTtl: CACHE_TTL_SECONDS,
          cacheEverything: true,
          cacheTtlByStatus: {
            "200-299": CACHE_TTL_SECONDS,
            "400-499": 0,
            "500-599": 0,
          },
        },
      });
    } catch {
      return badGateway("upstream fetch failed");
    }

    const contentType =
      upstream.headers.get("content-type") || "application/xml; charset=utf-8";
    const response = new Response(upstream.body, {
      status: upstream.status,
      statusText: upstream.statusText,
      headers: {
        "content-type": contentType,
        "cache-control": `public, max-age=${CACHE_TTL_SECONDS}`,
      },
    });

    if (upstream.ok) {
      ctx.waitUntil(cache.put(cacheKey, response.clone()));
    }
    return response;
  },
};

async function handleAaImage(rel, ctx) {
  // rel is the raw path after /aa-img/. No decoding: '%' is not allowed, so
  // encoded slashes or dots can never slip past the pattern.
  if (!AA_IMG_PATH.test(rel) || rel.split("/").some((seg) => seg === "." || seg === "..")) {
    return notFound();
  }

  const cache = caches.default;
  const cacheKey = new Request(
    `https://androidnews-feed-proxy.internal${AA_IMG_PREFIX}${rel}`,
    { method: "GET" },
  );
  const cached = await cache.match(cacheKey);
  if (cached) {
    return cached;
  }

  let upstream;
  try {
    upstream = await fetch(AA_UPLOADS + rel, {
      method: "GET",
      redirect: "manual",
      headers: {
        "User-Agent": AA_IMG_UA,
        Accept: "image/avif,image/webp,image/png,image/jpeg,image/*;q=0.8,*/*;q=0.5",
        Referer: "https://www.androidauthority.com/",
      },
      cf: {
        cacheTtl: IMAGE_CACHE_TTL_SECONDS,
        cacheEverything: true,
        cacheTtlByStatus: {
          "200-299": IMAGE_CACHE_TTL_SECONDS,
          "300-399": 0,
          "400-499": 0,
          "500-599": 0,
        },
      },
    });
  } catch {
    return badGateway("upstream fetch failed");
  }

  if (upstream.status === 404 || upstream.status === 410) {
    return notFound();
  }
  const contentType = upstream.headers.get("content-type") || "";
  if (upstream.status !== 200 || !contentType.toLowerCase().startsWith("image/")) {
    // Challenge pages (403 text/html), redirects, and anything else.
    return badGateway("upstream did not return an image");
  }
  const length = Number(upstream.headers.get("content-length") || "0");
  if (length > IMAGE_MAX_BYTES) {
    return badGateway("upstream image too large");
  }

  const response = new Response(upstream.body, {
    status: 200,
    headers: {
      "content-type": contentType,
      "cache-control": `public, max-age=${IMAGE_CACHE_TTL_SECONDS}`,
      "x-content-type-options": "nosniff",
    },
  });
  ctx.waitUntil(cache.put(cacheKey, response.clone()));
  return response;
}

function notFound() {
  return new Response("Not found", {
    status: 404,
    headers: { "content-type": "text/plain; charset=utf-8" },
  });
}

function badGateway(message) {
  return new Response(message, {
    status: 502,
    headers: { "content-type": "text/plain; charset=utf-8" },
  });
}
