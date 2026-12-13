import { html, render, useEffect, useMemo, useRef, useState } from './lib/html.js';
import { api } from './lib/api.js';
import { I18nProvider, LANGS, initialLang, loadLang, makeT, useI18n } from './lib/i18n.js';
import { href, useRoute } from './lib/router.js';
import { useAsync } from './lib/useAsync.js';
import { ToastProvider } from './components/Toast.js';
import { Chat } from './pages/Chat.js';
import { Dashboard } from './pages/Dashboard.js';
import { Library } from './pages/Library.js';
import { NewPersona } from './pages/NewPersona.js';
import { PersonaShell } from './pages/PersonaShell.js';
import { Profile } from './pages/Profile.js';
import { Setup } from './pages/Setup.js';

function TopBar({ route }) {
  const { t, lang, setLang } = useI18n();
  return html`
    <header class="topbar">
      <div class="topbar__inner">
        <a class="brand" href=${href('/')}>
          <svg class="brand__mark" viewBox="0 0 32 32" width="28" height="28" aria-hidden="true">
            <rect width="32" height="32" rx="7" fill="currentColor" />
            <path d="M13 7.5v9l7.5-4.5z" fill="#f7f1e3" />
            <rect x="8" y="21" width="16" height="3.5" rx="1.5" fill="#f7f1e3" />
          </svg>
          <span>Digital Twin</span>
        </a>
        <a class="topbar__link" href=${href('/setup')}
          aria-current=${route.name === 'setup' ? 'page' : undefined}>${t('nav.setup')}</a>
        <div class="langs" role="group" aria-label=${t('nav.language')}>
          ${LANGS.map((l) => html`
            <button type="button" class="langs__btn" aria-pressed=${l === lang ? 'true' : 'false'}
              lang=${l} onClick=${() => setLang(l)}>${t(`lang.short.${l}`)}</button>`)}
        </div>
      </div>
    </header>`;
}

function Page({ route }) {
  const { t } = useI18n();
  switch (route.name) {
    case 'dashboard': return html`<${Dashboard} />`;
    case 'new': return html`<${NewPersona} />`;
    case 'setup': return html`<${Setup} />`;
    case 'chat': return html`<${PersonaShell} id=${route.id} active="chat">
      ${(p) => html`<${Chat} persona=${p} cid=${route.cid} />`}<//>`;
    case 'library': return html`<${PersonaShell} id=${route.id} active="library">
      ${(p, reload) => html`<${Library} persona=${p} reloadPersona=${reload} />`}<//>`;
    case 'profile': return html`<${PersonaShell} id=${route.id} active="profile">
      ${(p, reload, setData) => html`<${Profile} persona=${p} setPersona=${setData} />`}<//>`;
    default: return html`<section class="page">
      <h1 class="page__title" data-page-heading tabindex="-1">${t('notFound.title')}</h1>
      <p><a href=${href('/')}>${t('nav.allPersonas')}</a></p></section>`;
  }
}

function App() {
  const { t, lang } = useI18n();
  const route = useRoute();
  const first = useRef(true);
  const mainRef = useRef(null);

  useEffect(() => {
    document.title = `${t(`title.${route.name}`)} | Digital Twin`;
  }, [route.name, lang]);

  // On navigation, move focus to the new page's heading so screen readers announce it.
  // (Not on first load, and not when only the conversation id changes inside the chat.)
  const pageKey = `${route.name}/${route.id || ''}`;
  useEffect(() => {
    if (first.current) { first.current = false; return undefined; }
    let tries = 0;
    const focus = () => {
      const h = document.querySelector('[data-page-heading]');
      if (h) h.focus({ preventScroll: false });
      else if (tries++ < 20) setTimeout(focus, 50);  // persona pages render after a fetch
    };
    focus();
    return undefined;
  }, [pageKey]);

  return html`
    <a class="skip" href="#main" onClick=${(e) => { e.preventDefault(); mainRef.current.focus(); }}>
      ${t('nav.skip')}</a>
    <${TopBar} route=${route} />
    <main id="main" class="main" ref=${mainRef} tabindex="-1"><${Page} route=${route} /></main>`;
}

function Root({ lang: lang0, dict: dict0 }) {
  const [lang, setLangState] = useState(lang0);
  const [dict, setDict] = useState(dict0);
  const health = useAsync(() => api.health(), []);
  const t = useMemo(() => makeT(dict), [dict]);

  const value = useMemo(() => ({
    t,
    lang,
    health: health.data,
    reloadHealth: health.reload,
    async setLang(next) {
      setDict(await loadLang(next));
      setLangState(next);
    },
    /** ApiError → { title, text } in the current language, with what to do next. */
    errorText(error) {
      const code = (error && error.code) || 'INTERNAL';
      const title = t(`err.${code}.title`);
      if (title !== `err.${code}.title`) return { title, text: t(`err.${code}.text`) };
      return { title: t('err.generic.title'), text: t('err.generic.text', { code }) };
    },
  }), [t, lang, health.data]);

  return html`<${I18nProvider} value=${value}><${ToastProvider}><${App} /><//><//>`;
}

async function boot() {
  const lang = initialLang();
  const dict = await loadLang(lang);
  render(html`<${Root} lang=${lang} dict=${dict} />`, document.getElementById('app'));
}

boot();
