const path = require('path');
const withNextIntl = require('next-intl/plugin')('./src/i18n/request.js');

// Live İBB data is served by the live server on the Hetzner server (../live), not by Vercel functions.
const LIVE_API = 'https://ibb-transport.onthewifi.com/live';
// The app API: the only place with fresh İBB data (İBB does not answer foreign servers, a feed from Istanbul fills it).
// Through this domain its answers come from Vercel's cache, on the connection the page already has.
const APP_API = 'https://ibb-transport.onthewifi.com/app/v1';

/** @type {import('next').NextConfig} */
const nextConfig = {
  // A stray lockfile in a parent directory otherwise makes Next guess the wrong workspace root.
  turbopack: { root: path.join(__dirname) },
  async rewrites() {
    return [
      { source: '/api/live/:path*', destination: `${LIVE_API}/:path*` },
      { source: '/api/app/:path*', destination: `${APP_API}/:path*` },
    ];
  },
};

module.exports = withNextIntl(nextConfig);
