import { html, useEffect, useId, useRef, useState } from '../lib/html.js';
import { api } from '../lib/api.js';
import { useI18n } from '../lib/i18n.js';
import { takeFlash } from '../lib/flash.js';
import { fmtDate, fmtDateTime, fmtDuration } from '../lib/format.js';
import { useAsync } from '../lib/useAsync.js';
import { Icon } from '../components/Icon.js';
import { ErrorNotice, Notice } from '../components/Notice.js';
import { ProgressBar } from '../components/ProgressBar.js';
import { STATUS_GROUP, StatusPill } from '../components/StatusPill.js';
import { TranscriptDialog } from '../components/TranscriptDialog.js';
import { useToast } from '../components/Toast.js';

const ACTIVE = ['queued', 'running'];
const PAGE = 50;
const ROW_TOPICS = 3;
const fold = (s) => s.toLocaleLowerCase('tr').normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/ı/g, 'i');

/** A video "has a problem" if it failed, or was fetched but could not be indexed. */
const groupOf = (v) => (v.status === 'processed' && v.error_code ? 'problem' : STATUS_GROUP[v.status] || 'waiting');

/** Latest ingestion job + polling while it runs. Calls onSettled once a job finishes. */
function useIngestion(personaId, onTick, onSettled) {
  const jobs = useAsync(() => api.jobs(personaId), [personaId]);
  const latest = jobs.data && jobs.data[0];
  const running = Boolean(latest && ACTIVE.includes(latest.status));
  const [finished, setFinished] = useState(null);
  const wasRunning = useRef(false);

  useEffect(() => {
    if (!running) {
      if (wasRunning.current && latest) {
        setFinished(latest);
        onSettled();
      }
      wasRunning.current = false;
      return undefined;
    }
    wasRunning.current = true;
    const timer = setInterval(() => { jobs.reload(); onTick(); }, 1500);
    return () => clearInterval(timer);
  }, [running, latest && latest.id]);

  return { latest, running, finished, dismiss: () => setFinished(null), reload: jobs.reload };
}

function AddLink({ persona, onAdded }) {
  const { t } = useI18n();
  const id = useId();
  const [url, setUrl] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [result, setResult] = useState(null);

  async function submit(e) {
    e.preventDefault();
    if (!url.trim()) return;
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const res = await api.addSource(persona.id, url.trim());
      if (res.added.length) await api.ingest(persona.id, {});
      setResult({ added: res.added.length, present: res.already_present.length });
      setUrl('');
      onAdded();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return html`
    <form class="addlink" onSubmit=${submit}>
      <label class="addlink__label" for=${`${id}-url`}>${t('lib.addLabel')}</label>
      <div class="addlink__row">
        <input id=${`${id}-url`} class="input" type="url" inputMode="url" value=${url} required
          placeholder="https://www.youtube.com/watch?v=…" aria-describedby=${`${id}-hint`}
          onInput=${(e) => setUrl(e.currentTarget.value)} />
        <button class="btn btn--primary" type="submit" disabled=${busy || !url.trim()}>
          ${busy ? t('lib.adding') : t('lib.add')}
        </button>
      </div>
      <p class="field__hint" id=${`${id}-hint`}>${t('field.linkHint')}</p>
      <${ErrorNotice} error=${error} />
      ${result && result.added === 0 && html`<${Notice}>${t('lib.alreadyThere')}<//>`}
    </form>`;
}

function UploadSubtitle({ persona, prefill, onUploaded }) {
  const { t } = useI18n();
  const id = useId();
  const toast = useToast();
  const detailsRef = useRef(null);
  const [form, setForm] = useState({ language: persona.languages[0] || 'tr', title: '', youtube_url: '', rights: false });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    if (!prefill) return;
    setForm((f) => ({ ...f, youtube_url: prefill.url }));
    detailsRef.current.open = true;
    detailsRef.current.scrollIntoView({ block: 'start' });
    document.getElementById(`${id}-file`).focus();
  }, [prefill]);

  async function submit(e) {
    e.preventDefault();
    const fileInput = document.getElementById(`${id}-file`);
    if (!fileInput.files.length) {
      fileInput.focus();
      return;
    }
    const body = new FormData();
    body.append('file', fileInput.files[0]);
    body.append('language', form.language);
    body.append('title', form.title);
    if (form.youtube_url.trim()) body.append('youtube_url', form.youtube_url.trim());
    body.append('rights_confirmed', String(form.rights));
    setBusy(true);
    setError(null);
    try {
      await api.uploadSubtitle(persona.id, body);
      toast(t('lib.uploaded'));
      fileInput.value = '';
      setForm({ ...form, title: '', youtube_url: '', rights: false });
      detailsRef.current.open = false;
      onUploaded();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return html`
    <details class="disclosure" ref=${detailsRef}>
      <summary>${t('lib.uploadToggle')}</summary>
      <form class="form form--inset" onSubmit=${submit}>
        <p class="muted">${t('lib.uploadLead')}</p>
        <div class="field">
          <label for=${`${id}-file`}>${t('lib.file')}</label>
          <input id=${`${id}-file`} class="input input--file" type="file" accept=".srt,.vtt" required />
        </div>
        <div class="field-row">
          <div class="field">
            <label for=${`${id}-lang`}>${t('lib.fileLanguage')}</label>
            <select id=${`${id}-lang`} class="input" value=${form.language}
              onChange=${(e) => setForm({ ...form, language: e.currentTarget.value })}>
              <option value="tr">${t('lang.tr')}</option>
              <option value="en">${t('lang.en')}</option>
            </select>
          </div>
          <div class="field field--grow">
            <label for=${`${id}-title`}>${t('lib.fileTitle')} <span class="optional">${t('field.optional')}</span></label>
            <input id=${`${id}-title`} class="input" value=${form.title} maxLength="300"
              onInput=${(e) => setForm({ ...form, title: e.currentTarget.value })} />
          </div>
        </div>
        <div class="field">
          <label for=${`${id}-yt`}>${t('lib.fileYoutube')} <span class="optional">${t('field.optional')}</span></label>
          <input id=${`${id}-yt`} class="input" type="url" value=${form.youtube_url} aria-describedby=${`${id}-yt-hint`}
            onInput=${(e) => setForm({ ...form, youtube_url: e.currentTarget.value })} />
          <p class="field__hint" id=${`${id}-yt-hint`}>${t('lib.fileYoutubeHint')}</p>
        </div>
        <label class="check check--block">
          <input type="checkbox" checked=${form.rights} required
            onChange=${(e) => setForm({ ...form, rights: e.currentTarget.checked })} />
          <span>${t('lib.rights')}</span>
        </label>
        <${ErrorNotice} error=${error} />
        <div class="form__actions">
          <button class="btn btn--primary" type="submit" disabled=${busy || !form.rights}>
            <${Icon} name="upload" />${busy ? t('lib.uploading') : t('lib.upload')}
          </button>
        </div>
      </form>
    </details>`;
}

/** Channels the background agent keeps up to date: one line each, no numbers beyond the
 * video count. "Check now" asks YouTube straight away instead of waiting for the daily run. */
function Channels({ sources, onSynced }) {
  const { t, lang } = useI18n();
  const toast = useToast();
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState(null);
  const channels = sources.filter((s) => s.type === 'youtube_channel');
  if (!channels.length) return null;

  async function checkNow(src) {
    setBusy(src.id);
    setError(null);
    try {
      const res = await api.syncSource(src.id);
      toast(res.new_videos ? t('src.foundNew', { n: res.new_videos }) : t('src.noneNew'));
    } catch (err) {
      setError(err);
    } finally {
      setBusy(null);
      onSynced();
    }
  }

  async function toggle(src, on) {
    setError(null);
    try { await api.updateSource(src.id, { sync_enabled: on }); } catch (err) { setError(err); }
    onSynced();
  }

  const status = (src) => {
    if (src.last_sync_status && src.last_sync_status !== 'ok') {
      const key = `err.${src.last_sync_status}.title`;
      return html`<span class="channel__problem">${t('src.failed', { reason: t(key) === key ? t('err.generic.title') : t(key) })}</span>`;
    }
    const parts = [t('src.videos', { n: src.video_count })];
    if (src.last_synced_at) parts.push(t('src.checked', { when: fmtDateTime(src.last_synced_at, lang) }));
    if (src.sync_enabled && src.next_sync_at) parts.push(t('src.next', { when: fmtDateTime(src.next_sync_at, lang) }));
    return parts.join(', ');
  };

  return html`
    <section class="panel" aria-labelledby="lib-channels">
      <h2 class="section__title" id="lib-channels">${t('src.title')}</h2>
      <p class="muted">${t('src.lead')}</p>
      <ul class="channels">
        ${channels.map((src) => html`
          <li class="channel" key=${src.id}>
            <div class="channel__main">
              <p class="channel__title">
                ${src.url ? html`<a href=${src.url} target="_blank" rel="noopener noreferrer">${src.title || src.url}</a>` : src.title}
              </p>
              <p class="channel__meta">${status(src)}</p>
            </div>
            <label class="switch">
              <input type="checkbox" role="switch" checked=${src.sync_enabled}
                onChange=${(e) => toggle(src, e.currentTarget.checked)} />
              <span class="switch__track" aria-hidden="true"></span>
              <span class="switch__label">${t('src.auto')}</span>
            </label>
            <button type="button" class="btn btn--quiet btn--small" onClick=${() => checkNow(src)}
              disabled=${busy === src.id} aria-busy=${busy === src.id ? 'true' : undefined}>
              <${Icon} name="retry" />${busy === src.id ? t('src.checking') : t('src.checkNow')}
            </button>
          </li>`)}
      </ul>
      <${ErrorNotice} error=${error} />
    </section>`;
}

function VideoRow({ video, onOpen, onRetry, onRemove, onUpload, onTopic }) {
  const { t, lang } = useI18n();
  const [thumbFailed, setThumbFailed] = useState(false);  // offline or blocked: show a placeholder
  const group = groupOf(video);
  const meta = [fmtDate(video.published_at, lang), fmtDuration(video.duration_s, lang)].filter(Boolean).join(', ');
  const canRead = video.status === 'indexed' || video.status === 'processed';
  const errKey = `video.err.${video.error_code}`;
  const reason = t(errKey) === errKey ? t('video.err.other') : t(errKey);
  return html`
    <li class="vrow">
      ${video.thumbnail_url && !thumbFailed
        ? html`<img class="vrow__thumb" src=${video.thumbnail_url} alt="" width="112" height="63"
            loading="lazy" decoding="async" onError=${() => setThumbFailed(true)} />`
        : html`<span class="vrow__thumb vrow__thumb--none" aria-hidden="true"><${Icon} name="doc" /></span>`}
      <div class="vrow__main">
        <p class="vrow__title">
          ${video.url
            ? html`<a href=${video.url} target="_blank" rel="noopener noreferrer">${video.title}</a>`
            : video.title}
        </p>
        ${meta && html`<p class="vrow__meta">${meta}</p>`}
        ${video.summary && (video.classify_model === 'keywords'
          ? html`<p class="vrow__summary vrow__summary--quote">“${video.summary}”</p>`
          : html`<p class="vrow__summary">${video.summary}</p>`)}
        ${video.topics.length > 0 && html`
          <ul class="tags" aria-label=${t('topics.ofVideo')}>
            ${video.topics.slice(0, ROW_TOPICS).map((topic) => html`
              <li><button type="button" class="tag" onClick=${() => onTopic(topic)}
                aria-label=${t('topics.filterBy', { topic })}>${topic}</button></li>`)}
          </ul>`}
        ${group === 'problem' && html`
          <p class="vrow__problem">${reason}</p>`}
      </div>
      <${StatusPill} status=${group === 'problem' ? 'failed' : video.status} />
      <div class="vrow__actions">
        ${canRead && html`<button type="button" class="icon-btn" onClick=${() => onOpen(video)}
          aria-label=${t('lib.readTranscript', { title: video.title })} title=${t('lib.readTranscriptShort')}>
          <${Icon} name="doc" /></button>`}
        ${group === 'problem' && video.error_code === 'NO_TRANSCRIPT' && video.url && html`
          <button type="button" class="icon-btn" onClick=${() => onUpload(video.url)}
            aria-label=${t('lib.uploadFor', { title: video.title })} title=${t('lib.uploadForShort')}>
            <${Icon} name="upload" /></button>`}
        ${group === 'problem' && video.error_code !== 'NO_TRANSCRIPT' && html`
          <button type="button" class="icon-btn" onClick=${() => onRetry(video)}
            aria-label=${t('lib.retry', { title: video.title })} title=${t('lib.retryShort')}>
            <${Icon} name="retry" /></button>`}
        <button type="button" class="icon-btn icon-btn--danger" onClick=${() => onRemove(video)}
          aria-label=${t('lib.remove', { title: video.title })} title=${t('lib.removeShort')}>
          <${Icon} name="trash" /></button>
      </div>
    </li>`;
}

export function Library({ persona, reloadPersona }) {
  const { t } = useI18n();
  const toast = useToast();
  const videos = useAsync(() => api.videos(persona.id), [persona.id]);
  const sources = useAsync(() => api.sources(persona.id), [persona.id]);
  const ingestion = useIngestion(persona.id, videos.reload, () => { videos.reload(); reloadPersona(); });
  const [topic, setTopic] = useState(null);
  const [flash] = useState(takeFlash);
  const [filter, setFilter] = useState('all');
  const [limit, setLimit] = useState(PAGE);
  const [reading, setReading] = useState(null);
  const [uploadFor, setUploadFor] = useState(null);
  const [actionError, setActionError] = useState(null);

  const list = videos.data || [];
  const counts = list.reduce((acc, v) => { acc[groupOf(v)] = (acc[groupOf(v)] || 0) + 1; return acc; }, {});
  const shown = list.filter((v) => (filter === 'all' || groupOf(v) === filter)
    && (!topic || v.topics.some((x) => fold(x) === fold(topic))));
  const waiting = counts.waiting || 0;
  const job = ingestion.latest;

  const refresh = () => { videos.reload(); sources.reload(); ingestion.reload(); reloadPersona(); };
  const pickTopic = (x) => { setTopic(x); setLimit(PAGE); };

  async function run(fn) {
    setActionError(null);
    try { await fn(); } catch (err) { setActionError(err); }
    refresh();
  }

  const retry = (v) => run(() => (v.status === 'processed' ? api.reindex(persona.id) : api.ingest(persona.id, { video_ids: [v.id] })));
  const fetchWaiting = () => run(() => api.ingest(persona.id, {}));
  const remove = (v) => {
    if (!confirm(t('lib.removeConfirm', { title: v.title }))) return;
    run(async () => { await api.deleteVideo(v.id); toast(t('lib.removed')); });
  };

  const filters = [
    ['all', t('lib.filterAll'), list.length],
    ['ready', t('status.ready'), counts.ready || 0],
    ['working', t('status.working'), counts.working || 0],
    ['problem', t('status.problem'), counts.problem || 0],
  ].filter(([key, , n]) => key === 'all' || n > 0);

  return html`
    <div class="library">
      <section class="panel" aria-labelledby="lib-add">
        <h2 class="section__title" id="lib-add">${t('lib.addTitle')}</h2>
        ${flash && flash.kind === 'error' && html`<${ErrorNotice} error=${flash.error} />`}
        <${AddLink} persona=${persona} onAdded=${refresh} />
        <${UploadSubtitle} persona=${persona} prefill=${uploadFor} onUploaded=${refresh} />
      </section>

      <${Channels} sources=${sources.data || []} onSynced=${refresh} />

      ${ingestion.running && job && html`
        <section class="panel panel--progress" aria-label=${t('lib.progressAria')}>
          <${ProgressBar} label=${job.status === 'queued' ? t('lib.queued') : t('lib.fetching')}
            value=${job.done} max=${job.total} valueText=${t('lib.progressText', { done: job.done, n: job.total })}
            hint=${t('lib.progressHint')} />
        </section>`}

      ${!ingestion.running && ingestion.finished && html`
        <${Notice} tone=${ingestion.finished.failed ? 'info' : 'success'} title=${t('lib.doneTitle')}
          action=${html`<button type="button" class="btn btn--quiet btn--small" onClick=${ingestion.dismiss}>${t('common.dismiss')}</button>`}>
          ${ingestion.finished.succeeded > 0 && t('lib.doneText', { n: ingestion.finished.succeeded })}
          ${ingestion.finished.failed > 0 && html` ${t('lib.doneProblems', { n: ingestion.finished.failed })}`}
        <//>`}

      ${!ingestion.running && waiting > 0 && html`
        <${Notice} title=${t('lib.waitingTitle', { n: waiting })}
          action=${html`<button type="button" class="btn btn--primary btn--small" onClick=${fetchWaiting}>${t('lib.fetchNow')}</button>`}>
          ${t('lib.waitingText')}
        <//>`}

      <${ErrorNotice} error=${actionError} />

      <section aria-labelledby="lib-videos">
        <div class="list-head">
          <h2 class="section__title" id="lib-videos">${t('lib.videosTitle')}</h2>
          ${list.length > 0 && html`
            <div class="segmented" role="radiogroup" aria-label=${t('lib.filterAria')}>
              ${filters.map(([key, label, n]) => html`
                <label class=${`segmented__opt${filter === key ? ' is-on' : ''}`}>
                  <input type="radio" name="vfilter" value=${key} checked=${filter === key}
                    onChange=${() => { setFilter(key); setLimit(PAGE); }} />
                  <span>${label} <span class="segmented__n">${n}</span></span>
                </label>`)}
            </div>`}
        </div>

        ${topic && html`
          <p class="active-filter">
            <span>${t('topics.showing', { topic })}</span>
            <button type="button" class="btn btn--quiet btn--small" onClick=${() => pickTopic(null)}>
              <${Icon} name="close" size=${16} />${t('topics.clear')}
            </button>
          </p>`}
        <${ErrorNotice} error=${videos.error} />
        ${videos.loading && !videos.data && html`<p class="muted">${t('common.loading')}</p>`}
        ${videos.data && list.length === 0 && html`<p class="muted empty-line">${t('lib.empty')}</p>`}

        ${shown.length > 0 && html`
          <ul class="vlist">
            ${shown.slice(0, limit).map((v) => html`
              <${VideoRow} key=${v.id} video=${v} onOpen=${setReading} onRetry=${retry} onRemove=${remove}
                onUpload=${(url) => setUploadFor({ url })} onTopic=${pickTopic} />`)}
          </ul>`}
        ${shown.length > limit && html`
          <button type="button" class="btn btn--quiet more" onClick=${() => setLimit(limit + PAGE)}>
            ${t('lib.showMore', { n: Math.min(PAGE, shown.length - limit) })}
          </button>`}
      </section>

      ${reading && html`<${TranscriptDialog} video=${reading} onClose=${() => setReading(null)} />`}
    </div>`;
}
