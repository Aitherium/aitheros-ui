"use strict";

/**
 * browser-user-agent.cjs -- the Aither Browser says it is Chrome, like Edge does.
 *
 * Electron's default user agent carries two extra product tokens, the app's own and
 * "Electron/39.x". Google sign-in, banks and many "unsupported browser" walls refuse a
 * browser that names itself that way. Web pages now see the plain Chrome string: the
 * default with every product token but Chrome and Safari removed, and Chrome's version
 * reduced to "<major>.0.0.0" the way real Chrome sends it.
 *
 * Two places need it (measured on Electron 39.8.10):
 *   - each page SESSION (owner, agent, InPrivate): session.setUserAgent(ua, acceptLanguages)
 *     covers a tab's navigator.userAgent, its User-Agent and Accept-Language request headers,
 *     and its dedicated workers. Passing acceptLanguages (e.g. "en-US,en" -> Chromium emits
 *     "en-US,en;q=0.9") avoids Electron's bare single-tag "en-US" header.
 *   - the app-wide FALLBACK: a window.open popup and a service worker do not read the
 *     session's value; they read app.userAgentFallback. Without it a sign-in popup still
 *     said "Electron" in both its header and its navigator.userAgent.
 *
 * Electron 39 does not wire Chromium's ClientHintsControllerDelegate, so it sends no
 * Sec-CH-UA* network headers natively, and injecting them via webRequest.onBeforeSendHeaders
 * causes Electron's C++ bridge to re-sort every HTTP/2 header alphabetically (breaking Chrome's
 * JA4H header order). Keep session request hooks off by default so Chromium preserves its
 * native HTTP/2 header sequence.
 *
 * Pure: no electron at module load.
 */

/** The product tokens a real Chrome sends after the platform comment. */
const KEPT_PRODUCTS = Object.freeze(["Chrome", "Safari"]);

/** Sessions already configured by install() -> `${ua}\0${acceptLanguages}`. */
const installedSessions = new WeakMap();

/**
 * The `acceptLanguages` argument for `session.setUserAgent(ua, acceptLanguages)` so Chromium
 * emits Chrome's standard `Accept-Language` header (e.g. "en-US,en" -> "en-US,en;q=0.9")
 * instead of Electron's bare single-tag "en-US".
 * Note: do NOT append ";q=0.9" here -- Chromium appends quality weights automatically and
 * produces a malformed ";q=0.9;q=0.9" if one is supplied.
 * @param {string} [locale] e.g. app.getLocale() ("en-US", "fr-FR", "en_US.UTF-8")
 * @returns {string}
 */
function defaultAcceptLanguages(locale) {
  const raw = String(locale || "").trim().split(".")[0].replace(/_/g, "-");
  if (!raw || /^(?:c|posix)$/i.test(raw)) return "en-US,en";
  const m = /^([a-z]{2,3})(?:-([a-z0-9]{2,4}))?/i.exec(raw);
  if (!m) return "en-US,en";
  const lang = m[1].toLowerCase();
  const region = m[2] ? (m[2].length === 2 ? m[2].toUpperCase() : m[2]) : "";
  if (region) return `${lang}-${region},${lang}`;
  if (lang === "en") return "en-US,en";
  return lang;
}

/**
 * The plain Chrome user agent for this build.
 * @param {string} defaultUa Electron's own user agent (session.getUserAgent() / app.userAgentFallback)
 * @returns {string} the same string without the app and Electron tokens; "" when it is not a Chromium user agent
 */
function chromeUserAgent(defaultUa) {
  const ua = String(defaultUa || "").trim();
  // "Mozilla/5.0 (<platform>) AppleWebKit/537.36 (KHTML, like Gecko) <products...>"
  const m = /^(Mozilla\/5\.0 \([^)]*\) AppleWebKit\/[\d.]+ \(KHTML, like Gecko\))((?: \S+)+)$/.exec(ua);
  if (!m) return "";
  const products = m[2].trim().split(/\s+/)
    .filter((p) => KEPT_PRODUCTS.includes(p.split("/")[0]))
    .map((p) => p.replace(/^Chrome\/(\d+)\.[\d.]+$/, "Chrome/$1.0.0.0"));
  if (!products.some((p) => p.startsWith("Chrome/")) || !products.some((p) => p.startsWith("Safari/"))) return "";
  return `${m[1]} ${products.join(" ")}`;
}

/** True when a user agent names Electron or any product a real Chrome does not send. */
function namesTheApp(ua) {
  const text = String(ua || "");
  return /Electron\//i.test(text) || chromeUserAgent(text) !== text;
}

/**
 * Put the plain Chrome user agent and Accept-Language list on one page session and the
 * plain UA on the app-wide fallback. Safe to call for every session; a user agent this
 * module cannot read is left alone.
 * @param {{getUserAgent: Function, setUserAgent: Function}} ses
 * @param {{userAgentFallback: string, getLocale?: Function}} app
 * @returns {string} the user agent now in force ("" = nothing was changed)
 */
function install(ses, app) {
  let source;
  try { source = (app && app.userAgentFallback) || (ses && ses.getUserAgent()) || ""; } catch { source = ""; }
  const ua = chromeUserAgent(source);
  if (!ua) return "";
  let locale = "";
  try { if (app && typeof app.getLocale === "function") locale = app.getLocale(); } catch { locale = ""; }
  const acceptLanguages = defaultAcceptLanguages(locale);
  try { if (app && app.userAgentFallback !== ua) app.userAgentFallback = ua; } catch { /* the sessions still get it */ }
  const sig = `${ua}\0${acceptLanguages}`;
  try {
    if (ses && (installedSessions.get(ses) !== sig || ses.getUserAgent() !== ua)) {
      ses.setUserAgent(ua, acceptLanguages);
      installedSessions.set(ses, sig);
    }
  } catch { return ""; }
  return ua;
}

module.exports = { KEPT_PRODUCTS, chromeUserAgent, defaultAcceptLanguages, install, namesTheApp };
