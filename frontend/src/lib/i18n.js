// TR (default) / EN. Strings live in /locales/*.json so they can be checked for parity.
import { createContext, html, useContext } from './html.js';

export const LANGS = ['tr', 'en'];
const STORAGE_KEY = 'twin.lang';
const cache = {};

export function initialLang() {
  const saved = localStorage.getItem(STORAGE_KEY);
  return LANGS.includes(saved) ? saved : 'tr';
}

export async function loadLang(lang) {
  if (!cache[lang]) {
    const res = await fetch(`/locales/${lang}.json`);
    cache[lang] = await res.json();
  }
  localStorage.setItem(STORAGE_KEY, lang);
  document.documentElement.lang = lang;
  return cache[lang];
}

/** t("dash.ready", {n: 3}) → interpolates {n}; picks dash.ready_one / dash.ready_other by n. */
export function makeT(dict) {
  return (key, vars = {}) => {
    let s;
    if (typeof vars.n === 'number') s = dict[`${key}_${vars.n === 1 ? 'one' : 'other'}`];
    if (s === undefined) s = dict[key];
    if (s === undefined) return key;
    return s.replace(/\{(\w+)\}/g, (m, k) => (vars[k] !== undefined ? String(vars[k]) : m));
  };
}

const I18nContext = createContext(null);

export function I18nProvider({ value, children }) {
  return html`<${I18nContext.Provider} value=${value}>${children}<//>`;
}

/** → { t, lang, setLang, errorText } */
export function useI18n() {
  return useContext(I18nContext);
}
