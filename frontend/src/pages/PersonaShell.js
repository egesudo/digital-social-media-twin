import { html } from '../lib/html.js';
import { api } from '../lib/api.js';
import { useI18n } from '../lib/i18n.js';
import { href } from '../lib/router.js';
import { useAsync } from '../lib/useAsync.js';
import { ErrorNotice } from '../components/Notice.js';

const TABS = [
  { name: 'chat', path: '' },
  { name: 'library', path: '/library' },
  { name: 'profile', path: '/profile' },
];

/** Persona header + section tabs; children receive the loaded persona and reload(). */
export function PersonaShell({ id, active, children }) {
  const { t } = useI18n();
  const persona = useAsync(() => api.persona(id), [id]);
  const p = persona.data;

  if (persona.error) {
    return html`<section class="page">
      <h1 class="page__title" data-page-heading tabindex="-1">${t('persona.missing')}</h1>
      <${ErrorNotice} error=${persona.error}
        action=${html`<a class="btn btn--quiet" href=${href('/')}>${t('nav.allPersonas')}</a>`} />
    </section>`;
  }
  if (!p) return html`<section class="page"><p class="muted">${t('common.loading')}</p></section>`;

  return html`
    <div class=${`persona persona--${active}`}>
      <header class="persona__head">
        <a class="back" href=${href('/')}>${t('nav.allPersonas')}</a>
        <h1 class="persona__name" data-page-heading tabindex="-1">${p.name}</h1>
        ${p.description && html`<p class="persona__desc">${p.description}</p>`}
        <nav class="tabs" aria-label=${t('nav.personaSections')}>
          ${TABS.map((tab) => html`
            <a class="tabs__link" href=${href(`/p/${id}${tab.path}`)}
              aria-current=${tab.name === active ? 'page' : undefined}>${t(`nav.${tab.name}`)}</a>`)}
        </nav>
      </header>
      ${children(p, persona.reload, persona.setData)}
    </div>`;
}
