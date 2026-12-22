import site from '../../public/data/site.json';

export const APP_VERSION = '3.2.0';

/** The website's address. Kept in the JSON because the API's CORS list (src/api/cors.py) reads it too. */
export const SITE_URL = site.url;

/** Shown on the privacy and support pages (App Store requires a working contact on both). */
export const CONTACT_EMAIL = 'kamcicistudio@gmail.com';
