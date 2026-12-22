import site from '../../public/data/site.json';

export const APP_VERSION = '3.2.0';

/** The website's address. Kept in the JSON because the API's CORS list (src/api/cors.py) reads it too. */
export const SITE_URL = site.url;

/** Shown on the privacy and support pages (App Store requires a working contact on both). */
export const CONTACT_EMAIL = 'kamcicistudio@gmail.com';

/** The studio's DoluMu page, the one place for the privacy policy and support. */
const STUDIO_URL = 'https://kamcici-studio.github.io/dolumu';

export const studioPage = (page: 'privacy' | 'support', locale: string) =>
  `${STUDIO_URL}/${locale === 'tr' ? 'tr/' : ''}${page}/`;

/** What the home page shows first: asked for while its scripts still load. */
export const HOME_DATA = ['/api/app/board', '/api/app/context', '/api/app/status'];
