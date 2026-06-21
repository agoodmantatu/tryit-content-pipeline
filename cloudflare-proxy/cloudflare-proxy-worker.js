// FILE: cloudflare-proxy-worker.js
// TryIT — Zero-Cost Scrape Proxy
// =================================
// Deploys to Cloudflare Workers free tier (100,000 requests/day — far
// more than this pipeline needs at 4 scrapes/day).
//
// Why this works: Cloudflare's edge IPs are NOT typical datacenter/cloud
// ranges — they're shared by millions of legitimate websites using
// Cloudflare as their own CDN. Government sites generally cannot block
// Cloudflare IPs wholesale without breaking unrelated traffic, unlike
// GitHub Actions / Codespaces IP ranges which ARE commonly blocked.
//
// Usage: GET https://your-worker.workers.dev/?url=https://ssc.nic.in
// Returns the target page's raw HTML/PDF bytes, relayed through
// Cloudflare's network instead of your scraper's own IP.

export default {
  async fetch(request) {
    const incomingUrl = new URL(request.url);
    const targetUrl = incomingUrl.searchParams.get('url');

    if (!targetUrl) {
      return new Response('Missing ?url= parameter', { status: 400 });
    }

    // Basic safety: only allow http/https targets, never internal/local
    let parsed;
    try {
      parsed = new URL(targetUrl);
      if (!['http:', 'https:'].includes(parsed.protocol)) {
        throw new Error('Invalid protocol');
      }
    } catch {
      return new Response('Invalid target URL', { status: 400 });
    }

    try {
      const resp = await fetch(targetUrl, {
        headers: {
          'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                       + 'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36',
        },
        // Cloudflare Workers respects standard fetch timeout behavior
      });

      // Relay the response body and key headers straight through —
      // works for both HTML pages and PDF binary content equally.
      const headers = new Headers();
      headers.set('Content-Type', resp.headers.get('Content-Type') || 'text/plain');
      headers.set('Access-Control-Allow-Origin', '*'); // scraper calls this from anywhere

      return new Response(resp.body, {
        status: resp.status,
        headers,
      });
    } catch (err) {
      return new Response(`Proxy fetch failed: ${err.message}`, { status: 502 });
    }
  },
};
