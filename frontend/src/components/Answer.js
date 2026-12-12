import { html } from '../lib/html.js';
import { useI18n } from '../lib/i18n.js';
import { fmtTime } from '../lib/format.js';
import { Icon } from './Icon.js';

// Mirrors backend ABSTAIN_TEXT: shown in the language the persona answered in.
const ABSTAIN = {
  tr: 'Bu konuyu buraya eklenmiş videolarımda ele almamışım, o yüzden ne düşündüğümü söyleyemem.',
  en: "I haven't talked about this in the videos indexed here, so I can't tell you what I think about it.",
};

function Timestamp({ source }) {
  const { t } = useI18n();
  const time = fmtTime(source.start);
  const label = t('answer.watchAt', { time, title: source.video_title });
  if (!source.url) return html`<span class="ts ts--static">${time}</span>`;
  return html`<a class="ts" href=${source.url} target="_blank" rel="noopener noreferrer"
    aria-label=${label} title=${label}><${Icon} name="play" size=${12} />${time}</a>`;
}

function CiteChips({ ids, bySid }) {
  const { t } = useI18n();
  return ids.filter((sid) => bySid[sid]).map((sid) => {
    const { n, source } = bySid[sid];
    const label = t('answer.sourceN', { n, title: source.video_title, time: fmtTime(source.start) });
    return source.url
      ? html` <a class="cite" href=${source.url} target="_blank" rel="noopener noreferrer"
          aria-label=${label} title=${label}>${n}</a>`
      : html` <span class="cite" aria-label=${label}>${n}</span>`;
  });
}

function Claim({ claim, bySid }) {
  const { t, lang } = useI18n();
  const first = claim.source_ids.map((sid) => bySid[sid]).find(Boolean);
  return html`
    <div class=${`claim claim--${claim.type}`}>
      <p class="claim__label" lang=${lang}>${t(`claim.${claim.type}`)}</p>
      <p class="claim__text">${claim.text}<${CiteChips} ids=${claim.source_ids} bySid=${bySid} /></p>
      ${claim.type === 'direct' && claim.quote && html`
        <blockquote class="claim__quote">
          <p>“${claim.quote}”</p>
          ${first && html`<${Timestamp} source=${first.source} />`}
        </blockquote>`}
    </div>`;
}

export function Answer({ message, onFollowup, showFollowups }) {
  const { t, lang: uiLang } = useI18n();
  const sources = message.sources || [];
  const bySid = Object.fromEntries(sources.map((s, i) => [s.sid, { n: i + 1, source: s }]));
  const claims = message.claims || [];
  const lang = message.language === 'en' ? 'en' : 'tr';

  return html`
    <article class="answer" lang=${lang} aria-label=${t('answer.aria')}>
      ${message.abstained && html`<p class="answer__abstain">${ABSTAIN[lang]}</p>`}
      ${claims.map((c) => html`<${Claim} claim=${c} bySid=${bySid} />`)}
      ${!claims.length && !message.abstained && html`<p class="claim__text">${message.content}</p>`}

      ${sources.length > 0 && html`
        <details class="sources">
          <summary lang=${uiLang}>${t('answer.sources', { n: sources.length })}</summary>
          <ol class="sources__list">
            ${sources.map((s) => html`
              <li class="sources__item">
                <div class="sources__head">
                  <span class="sources__title">${s.video_title}</span>
                  <${Timestamp} source=${s} />
                </div>
                <p class="sources__excerpt">${s.excerpt}${s.excerpt.length >= 400 ? '…' : ''}</p>
              </li>`)}
          </ol>
        </details>`}

      ${showFollowups && message.followups && message.followups.length > 0 && html`
        <div class="followups">
          <p class="followups__label" lang=${uiLang} id=${`fu-${message.id}`}>${t('answer.followups')}</p>
          <ul class="followups__list" aria-labelledby=${`fu-${message.id}`}>
            ${message.followups.map((q) => html`
              <li><button type="button" class="chip-btn" onClick=${() => onFollowup(q)}>${q}</button></li>`)}
          </ul>
        </div>`}
    </article>`;
}
