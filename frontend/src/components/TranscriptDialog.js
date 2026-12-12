import { html, useEffect, useRef, useState } from '../lib/html.js';
import { api } from '../lib/api.js';
import { useI18n } from '../lib/i18n.js';
import { fmtTime } from '../lib/format.js';
import { ErrorNotice } from './Notice.js';
import { Icon } from './Icon.js';

/** Native <dialog>: focus trap, Esc to close and focus return come from the browser. */
export function TranscriptDialog({ video, onClose }) {
  const { t } = useI18n();
  const ref = useRef(null);
  const [state, setState] = useState({ data: null, error: null });

  useEffect(() => {
    ref.current.showModal();
    api.transcript(video.id).then((data) => setState({ data, error: null }),
      (error) => setState({ data: null, error }));
  }, [video.id]);

  const base = video.youtube_video_id ? `https://www.youtube.com/watch?v=${video.youtube_video_id}` : null;
  return html`
    <dialog ref=${ref} class="dialog" aria-labelledby="tr-title" onClose=${onClose}>
      <div class="dialog__head">
        <h2 id="tr-title" class="dialog__title">${video.title}</h2>
        <button type="button" class="icon-btn" onClick=${() => ref.current.close()} aria-label=${t('common.close')}>
          <${Icon} name="close" />
        </button>
      </div>
      <div class="dialog__body">
        ${!state.data && !state.error && html`<p class="muted">${t('common.loading')}</p>`}
        <${ErrorNotice} error=${state.error} />
        ${video.summary && html`
          <div class="ai-summary">
            <p class="ai-summary__label">${t('topics.aiSummary')}</p>
            <p>${video.summary}</p>
            ${video.topics.length > 0 && html`
              <ul class="tags" aria-label=${t('topics.ofVideo')}>
                ${video.topics.map((x) => html`<li><span class="tag">${x}</span></li>`)}
              </ul>`}
          </div>`}
        ${state.data && html`
          <ol class="transcript">
            ${state.data.segments.map((s) => html`
              <li class="transcript__row">
                ${base
                  ? html`<a class="transcript__time" href=${`${base}&t=${Math.floor(s.start)}s`}
                      target="_blank" rel="noopener noreferrer">${fmtTime(s.start)}</a>`
                  : html`<span class="transcript__time">${fmtTime(s.start)}</span>`}
                <span class="transcript__text">${s.text}</span>
              </li>`)}
          </ol>`}
      </div>
    </dialog>`;
}
