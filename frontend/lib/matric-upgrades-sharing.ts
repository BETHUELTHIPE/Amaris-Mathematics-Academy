import { PUBLIC_SITE_ORIGIN } from "./public-site";

/** Stable public URL: never share staging hostnames, dashboard paths, or query tokens. */
export const PUBLIC_MATRIC_UPGRADES_URL = PUBLIC_SITE_ORIGIN + "/matric-upgrades";

export const MATRIC_UPGRADES_SHARE_TITLE =
  "Matric Upgrades for Working Adults | Amaris Mathematics Academy";

export const MATRIC_UPGRADES_SHARE_MESSAGE =
  "Want to improve your matric marks while working or caring for family? Explore flexible Amaris online tuition. Secure your authorised exam centre before attending classes.";

export const MATRIC_UPGRADES_WHATSAPP_URL =
  "https://wa.me/?text=" +
  encodeURIComponent(MATRIC_UPGRADES_SHARE_MESSAGE + " " + PUBLIC_MATRIC_UPGRADES_URL);
