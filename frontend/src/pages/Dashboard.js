import { html } from '../lib/html.js';
import { api } from '../lib/api.js';
import { useI18n } from '../lib/i18n.js';
import { href } from '../lib/router.js';
import { initials } from '../lib/format.js';
import { useAsync } from '../lib/useAsync.js';
import { EmptyState } from '../components/EmptyState.js';
import { ErrorNotice, Notice } from '../components/Notice.js';
import { Icon } from '../components/Icon.js';

export function readiness(stats) {
  const by = (stats && stats.by_status) || {};
  const ready = by.indexed || 0;
  const working = (by.queued || 0) + (by.fetching || 0);
  return { ready, working, total: (stats && stats.videos_total) || 0 };
}

function StatusLine({ stats }) {
  const { t } = useI18n();
  const { ready, working, total } = readiness(stats);
  if (working) return html`<p class="prow__status prow__status--working">${t('dash.working', { n: working })}</p>`;
  if (ready) return html`<p class="prow__status">${t('dash.ready', { n: ready })}</p>`;
  if (total) return html`<p class="prow__status">${t('dash.notReady')}</p>`;
  return html`<p class="prow__status">${t('dash.noVideos')}</p>`;
}

/** Shown until both keys are in: without them nothing on this page can work yet. */
function SetupBanner() {
  const { t, health } = useI18n();
  if (!health || (health.llm_key_configured && health.youtube_api_key_configured)) return null;
  const missing = [!health.llm_key_configured && 'Claude', !health.youtube_api_key_configured && 'YouTube']
    .filter(Boolean).join(' + ');
  return html`<${Notice} tone="info" title=${t('dash.setupTitle', { missing })}
    action=${html`<a class="btn btn--primary btn--small" href=${href('/setup')}>${t('dash.setupAction')}</a>`}>
    ${t('dash.setupText')}<//>`;
}

export function Dashboard() {
  const { t } = useI18n();
  const personas = useAsync(() => api.personas(), []);
  const list = personas.data || [];

  return html`
    <section class="page">
      <div class="page__head">
        <h1 class="page__title" data-page-heading tabindex="-1">${t('dash.title')}</h1>
        ${list.length > 0 && html`
          <a class="btn btn--primary" href=${href('/new')}><${Icon} name="plus" />${t('dash.new')}</a>`}
      </div>

      <${SetupBanner} />
      <${ErrorNotice} error=${personas.error} />
      ${personas.loading && !personas.data && html`<p class="muted">${t('common.loading')}</p>`}

      ${personas.data && list.length === 0 && html`
        <${EmptyState} title=${t('dash.emptyTitle')} text=${t('dash.emptyText')}
          action=${html`<a class="btn btn--primary" href=${href('/new')}><${Icon} name="plus" />${t('dash.new')}</a>`} />`}

      ${list.length > 0 && html`
        <ul class="plist">
          ${list.map((p) => html`
            <li class="prow">
              <span class="avatar" aria-hidden="true">${initials(p.name)}</span>
              <div class="prow__main">
                <h2 class="prow__name"><a href=${href(`/p/${p.id}`)}>${p.name}</a></h2>
                ${p.description && html`<p class="prow__desc">${p.description}</p>`}
                <${StatusLine} stats=${p.stats} />
              </div>
              <a class="btn btn--quiet prow__action" href=${href(`/p/${p.id}/library`)}
                aria-label=${t('dash.libraryOf', { name: p.name })}>${t('nav.library')}</a>
            </li>`)}
        </ul>`}
    </section>`;
}
