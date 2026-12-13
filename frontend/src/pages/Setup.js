import { html, useEffect, useId, useState } from '../lib/html.js';
import { api } from '../lib/api.js';
import { useI18n } from '../lib/i18n.js';
import { href } from '../lib/router.js';
import { fmtTime } from '../lib/format.js';
import { useAsync } from '../lib/useAsync.js';
import { ErrorNotice, Notice } from '../components/Notice.js';
import { useToast } from '../components/Toast.js';

/**
 * First-run setup, free by default, in the order it has to happen: YouTube key, a real
 * caption fetch from this computer, the local search models, then who writes answers
 * (free excerpts, a free local model, or paid Claude). Keys go to the .env file on this
 * computer; the server never sends them back, only their last four characters.
 */

function KeyStep({ kind, info, onChanged, nested = false }) {
  const { t } = useI18n();
  const toast = useToast();
  const id = useId();
  const [value, setValue] = useState('');
  const [busy, setBusy] = useState('');
  const [error, setError] = useState(null);
  const [result, setResult] = useState(null);
  const field = kind === 'claude' ? 'anthropic_api_key' : 'youtube_api_key';
  const clearName = kind === 'claude' ? 'anthropic' : 'youtube';

  async function run(what, fn) {
    setBusy(what);
    setError(null);
    setResult(null);
    try {
      return await fn();
    } catch (err) {
      setError(err);
      return null;
    } finally {
      setBusy('');
    }
  }

  async function save(e) {
    e.preventDefault();
    if (!value.trim()) {
      document.getElementById(`${id}-key`).focus();
      setError({ code: 'VALIDATION_ERROR' });
      return;
    }
    const status = await run('save', () => api.saveKeys({ [field]: value }));
    if (!status) return;
    setValue('');
    toast(t('setup.key.saved'));
    onChanged(status);
    // a fresh key is only useful if it works: check it straight away, but only when the
    // check is free (a Claude check is a billed request, so it waits for a click)
    if (kind === 'youtube') test();
  }

  async function test() {
    const res = await run('test', () => (kind === 'claude' ? api.testClaude() : api.testYoutube()));
    if (res) setResult(res);
  }

  async function remove() {
    if (!confirm(t('setup.key.removeConfirm'))) return;
    const status = await run('remove', () => api.saveKeys({ clear: [clearName] }));
    if (status) { toast(t('setup.key.removed')); onChanged(status); }
  }

  const source = info.source && t(`setup.source.${info.source}`);
  const body = html`
      ${nested
        ? html`<h3 class="step__subtitle">${t(`setup.${kind}.title`)}</h3>`
        : html`<h2 class="step__title">${t(`setup.${kind}.title`)}</h2>`}
      <p class="step__text">${t(`setup.${kind}.why`)}</p>
      <p class=${`step__state${info.configured ? ' step__state--ok' : ''}`}>
        ${info.configured
          ? t('setup.key.set', { hint: info.hint || '', source: source || '' })
          : t('setup.key.notSet')}
      </p>
      ${info.environment_override && html`
        <${Notice} tone="info">${t('setup.key.envOverride', { name: kind === 'claude' ? 'ANTHROPIC_API_KEY' : 'YOUTUBE_API_KEY' })}<//>`}

      <form class="keyform" onSubmit=${save} noValidate>
        <div class="field">
          <label for=${`${id}-key`}>${t(info.configured ? 'setup.key.replace' : 'setup.key.label')}</label>
          <div class="keyform__row">
            <input id=${`${id}-key`} class="input" type="password" value=${value}
              onInput=${(e) => setValue(e.currentTarget.value)} autoComplete="off"
              spellCheck=${false} autoCapitalize="off" maxLength="400"
              placeholder=${kind === 'claude' ? 'sk-ant-…' : 'AIza…'}
              aria-describedby=${`${id}-hint`} />
            <button class="btn btn--primary" type="submit" disabled=${!!busy}
              aria-busy=${busy === 'save' ? 'true' : undefined}>
              ${busy === 'save' ? t('setup.key.saving') : t('setup.key.save')}</button>
          </div>
          <p class="field__hint" id=${`${id}-hint`}>${t(`setup.${kind}.where`)}</p>
        </div>
      </form>

      <div class="step__actions">
        <button class="btn btn--quiet btn--small" type="button" onClick=${test}
          disabled=${!!busy || !info.configured} aria-busy=${busy === 'test' ? 'true' : undefined}>
          ${busy === 'test' ? t('setup.testing') : t(kind === 'claude' ? 'setup.testPaid' : 'setup.test')}</button>
        ${info.source === 'env_file' && html`
          <button class="btn btn--danger btn--small" type="button" onClick=${remove} disabled=${!!busy}>
            ${t('setup.key.remove')}</button>`}
      </div>

      <${ErrorNotice} error=${error} />
      ${result && html`<${Notice} tone="success" title=${t(`setup.${kind}.ok`)}>
        ${kind === 'claude'
          ? t('setup.claude.okText', { model: result.model, seconds: (result.latency_ms / 1000).toFixed(1) })
          : t('setup.youtube.okText', { title: result.channel_title })}<//>`}`;
  return nested ? html`<div class="engine__claude">${body}</div>` : html`<li class="step">${body}</li>`;
}

const ENGINES = ['none', 'ollama', 'claude'];

function EngineStep({ s, onChanged }) {
  const { t } = useI18n();
  const toast = useToast();
  const id = useId();
  const engine = s.engine;
  const ollama = engine.ollama || { models: [], running: false, model: '' };
  const [choice, setChoice] = useState(engine.provider);
  const [model, setModel] = useState(ollama.model || ollama.models[0] || '');
  const [busy, setBusy] = useState('');
  const [error, setError] = useState(null);
  const [result, setResult] = useState(null);
  const unchanged = choice === engine.provider && (choice !== 'ollama' || model === ollama.model);

  async function run(what, fn) {
    setBusy(what); setError(null); setResult(null);
    try { return await fn(); } catch (err) { setError(err); return null; } finally { setBusy(''); }
  }
  async function save() {
    const status = await run('save', () => api.saveEngine(choice, choice === 'ollama' ? model : undefined));
    if (status) { toast(t('setup.engine.saved')); onChanged(status); }
  }
  async function test() {
    const res = await run('test', () => api.testOllama(model));
    if (res) setResult(res);
  }

  return html`
    <li class="step">
      <h2 class="step__title">${t('setup.engine.title')}</h2>
      <p class="step__text">${t('setup.engine.why')}</p>
      <p class=${`step__state${engine.ready ? ' step__state--ok' : ''}`}>
        ${t('setup.engine.current', { name: t(`setup.engine.${engine.provider}.name`) })}
        ${!engine.ready ? ` ${t('setup.engine.notReady')}` : ''}</p>
      <fieldset class="fieldset engine">
        <legend>${t('setup.engine.legend')}</legend>
        ${ENGINES.map((e) => html`
          <label class="check check--block engine__opt">
            <input type="radio" name=${`${id}-engine`} value=${e} checked=${choice === e}
              onChange=${() => { setChoice(e); setResult(null); setError(null); }}
              aria-describedby=${`${id}-${e}-hint`} />
            <span>
              <span class="engine__name">${t(`setup.engine.${e}.name`)}</span>
              <span class="field__hint engine__hint" id=${`${id}-${e}-hint`}>${t(`setup.engine.${e}.hint`)}</span>
            </span>
          </label>`)}
      </fieldset>

      ${choice === 'ollama' && html`
        <div class="engine__ollama">
          <p class=${`step__state${ollama.running ? ' step__state--ok' : ''}`}>
            ${ollama.running ? t('setup.ollama.running', { n: ollama.models.length }) : t('setup.ollama.notRunning')}</p>
          ${!ollama.running && html`<p class="field__hint">${t('setup.ollama.install')}</p>`}
          <div class="field">
            <label for=${`${id}-model`}>${t('setup.ollama.model')}</label>
            ${ollama.models.length > 0
              ? html`<select id=${`${id}-model`} class="input" value=${model}
                  onChange=${(e) => setModel(e.currentTarget.value)}>
                  ${ollama.models.map((m) => html`<option value=${m}>${m}</option>`)}</select>`
              : html`<input id=${`${id}-model`} class="input" value=${model} placeholder="qwen2.5:7b"
                  onInput=${(e) => setModel(e.currentTarget.value)} autoComplete="off" spellCheck=${false} />`}
            <p class="field__hint">${t('setup.ollama.modelHint')}</p>
          </div>
          <div class="step__actions">
            <button class="btn btn--quiet btn--small" type="button" onClick=${test}
              disabled=${!!busy || !model || !ollama.running} aria-busy=${busy === 'test' ? 'true' : undefined}>
              ${busy === 'test' ? t('setup.testing') : t('setup.test')}</button>
          </div>
        </div>`}

      ${choice === 'claude' && html`<${KeyStep} kind="claude" info=${s.claude} onChanged=${onChanged} nested />`}

      <div class="step__actions">
        <button class="btn btn--primary btn--small" type="button" onClick=${save}
          disabled=${!!busy || unchanged || (choice === 'ollama' && !model)}
          aria-busy=${busy === 'save' ? 'true' : undefined}>
          ${busy === 'save' ? t('setup.key.saving') : t('setup.engine.use')}</button>
      </div>
      <${ErrorNotice} error=${error} />
      ${result && html`<${Notice} tone="success" title=${t('setup.ollama.ok')}>
        ${t('setup.ollama.okText', { model: result.model, seconds: (result.latency_ms / 1000).toFixed(1) })}<//>`}
    </li>`;
}

function TranscriptStep() {
  const { t } = useI18n();
  const id = useId();
  const [url, setUrl] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [result, setResult] = useState(null);

  async function submit(e) {
    e.preventDefault();
    if (!url.trim()) { document.getElementById(`${id}-url`).focus(); return; }
    setBusy(true); setError(null); setResult(null);
    try {
      setResult(await api.testTranscript(url.trim()));
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return html`
    <li class="step">
      <h2 class="step__title">${t('setup.transcript.title')}</h2>
      <p class="step__text">${t('setup.transcript.why')}</p>
      <form class="keyform" onSubmit=${submit} noValidate>
        <div class="field">
          <label for=${`${id}-url`}>${t('setup.transcript.label')}</label>
          <div class="keyform__row">
            <input id=${`${id}-url`} class="input" type="url" inputMode="url" value=${url}
              onInput=${(e) => setUrl(e.currentTarget.value)} autoComplete="off"
              placeholder="https://www.youtube.com/@…" aria-describedby=${`${id}-hint`} />
            <button class="btn btn--primary" type="submit" disabled=${busy} aria-busy=${busy ? 'true' : undefined}>
              ${busy ? t('setup.testing') : t('setup.transcript.run')}</button>
          </div>
          <p class="field__hint" id=${`${id}-hint`}>${t('setup.transcript.hint')}</p>
        </div>
      </form>
      <${ErrorNotice} error=${error} />
      ${result && html`
        <${Notice} tone="success" title=${t('setup.transcript.ok')}>
          ${t(result.auto_generated ? 'setup.transcript.okAuto' : 'setup.transcript.okManual', {
            title: result.title || result.video_id, lang: result.language, n: result.segments })}<//>
        <ol class="captions" aria-label=${t('setup.transcript.sample')}>
          ${result.sample.map((s) => html`
            <li class="captions__line"><span class="captions__time">${fmtTime(s.start)}</span>${s.text}</li>`)}
        </ol>`}
    </li>`;
}

function ModelsStep({ models, onPoll }) {
  const { t } = useI18n();
  const [error, setError] = useState(null);
  const prep = models.prepare;
  const running = prep.state === 'running';
  const allLoaded = models.embedding.loaded && (!models.reranker || models.reranker.loaded);

  useEffect(() => {
    if (!running) return undefined;
    const timer = setInterval(onPoll, 1500);
    return () => clearInterval(timer);
  }, [running]);

  async function start() {
    setError(null);
    try { onPoll(await api.prepareModels()); } catch (err) { setError(err); }
  }

  const row = (label, m) => html`
    <div class="facts__row">
      <dt>${label}</dt>
      <dd>${m ? html`<span class="facts__mono">${m.name}</span>
        <span class=${m.loaded ? 'facts__ok' : 'muted'}>${t(m.loaded ? 'setup.models.loaded' : 'setup.models.notLoaded')}</span>`
        : t('setup.models.off')}</dd>
    </div>`;

  return html`
    <li class="step">
      <h2 class="step__title">${t('setup.models.title')}</h2>
      <p class="step__text">${t('setup.models.why')}</p>
      <dl class="facts">
        ${row(t('setup.models.embedding'), models.embedding)}
        ${row(t('setup.models.reranker'), models.reranker)}
      </dl>
      <div class="step__actions">
        <button class="btn btn--primary btn--small" type="button" onClick=${start}
          disabled=${running || allLoaded} aria-busy=${running ? 'true' : undefined}>
          ${running ? t('setup.models.running') : allLoaded ? t('setup.models.ready') : t('setup.models.run')}</button>
      </div>
      <p class="sr-only" role="status">${running ? t('setup.models.running') : ''}</p>
      <${ErrorNotice} error=${error} />
      ${prep.state === 'done' && html`<${Notice} tone="success" title=${t('setup.models.done', { seconds: prep.seconds })} />`}
      ${prep.state === 'error' && html`
        <${Notice} tone="error" title=${t('setup.models.failed')}>${prep.error}<//>`}
    </li>`;
}

function SystemFacts({ s }) {
  const { t } = useI18n();
  const yes = (b) => t(b ? 'setup.system.running' : 'setup.system.stopped');
  return html`
    <section class="system" aria-labelledby="setup-system">
      <h2 class="section__title" id="setup-system">${t('setup.system.title')}</h2>
      <dl class="facts">
        <div class="facts__row"><dt>${t('setup.system.version')}</dt><dd>${s.version}</dd></div>
        <div class="facts__row"><dt>${t('setup.system.answerModel')}</dt><dd class="facts__mono">${
          s.engine.provider === 'claude' ? s.claude.answer_model
            : s.engine.provider === 'ollama' ? `ollama: ${(s.engine.ollama && s.engine.ollama.model) || '–'}`
              : t('setup.engine.none.name')}</dd></div>
        <div class="facts__row"><dt>${t('setup.system.worker')}</dt><dd>${yes(s.worker_alive)}</dd></div>
        <div class="facts__row"><dt>${t('setup.system.scheduler')}</dt><dd>${yes(s.scheduler_alive)}</dd></div>
        <div class="facts__row"><dt>${t('setup.system.languages')}</dt><dd>${s.transcript_languages.join(', ')}</dd></div>
        <div class="facts__row"><dt>${t('setup.system.dataDir')}</dt>
          <dd><span class="facts__mono">${s.storage.data_dir}</span>
          ${s.storage.free_gb != null && html` <span class="muted">${t('setup.system.free', { gb: s.storage.free_gb })}</span>`}</dd></div>
      </dl>
    </section>`;
}

export function Setup() {
  const { t, reloadHealth } = useI18n();
  const status = useAsync(() => api.setupStatus(), []);
  const s = status.data;
  const changed = (next) => { status.setData(next); reloadHealth(); };
  const poll = async (next) => {
    if (next) { status.setData(next); return; }
    try { changed(await api.setupStatus()); } catch { /* the next tick retries */ }
  };
  const ready = s && s.youtube.configured && s.engine.ready;

  return html`
    <section class="page page--narrow">
      <a class="back" href=${href('/')}>${t('nav.allPersonas')}</a>
      <h1 class="page__title" data-page-heading tabindex="-1">${t('setup.title')}</h1>
      <p class="lead">${t('setup.lead')}</p>

      ${status.error && status.error.code === 'FORBIDDEN'
        ? html`<${Notice} tone="error" title=${t('err.FORBIDDEN.title')}>${t('err.FORBIDDEN.text')}<//>`
        : html`<${ErrorNotice} error=${status.error} />`}
      ${status.loading && !s && html`<p class="muted">${t('common.loading')}</p>`}

      ${s && html`
        <ol class="steps">
          <${KeyStep} kind="youtube" info=${s.youtube} onChanged=${changed} />
          <${TranscriptStep} />
          <${ModelsStep} models=${s.models} onPoll=${poll} />
          <${EngineStep} s=${s} onChanged=${changed} />
        </ol>
        ${ready && html`<p class="setup__done"><a class="btn btn--primary" href=${href('/')}>${t('setup.toPersonas')}</a></p>`}
        <${SystemFacts} s=${s} />`}
    </section>`;
}
