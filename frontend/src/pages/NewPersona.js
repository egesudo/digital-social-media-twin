import { html, useId, useState } from '../lib/html.js';
import { api } from '../lib/api.js';
import { useI18n } from '../lib/i18n.js';
import { href, navigate } from '../lib/router.js';
import { ErrorNotice } from '../components/Notice.js';
import { LanguageChoice } from './Profile.js';

/** A placeholder name while the channel is looked up ("@handle" when the link has one). */
function provisionalName(url, fallback) {
  const m = url.match(/youtube\.com\/@([\w.-]+)/i);
  return m ? `@${m[1]}` : fallback;
}

/**
 * Channel first: paste a channel link and the name comes from the channel. The library
 * then collects every video in the background and keeps checking for new ones.
 */
export function NewPersona() {
  const { t } = useI18n();
  const id = useId();
  const [form, setForm] = useState({ url: '', name: '', description: '', languages: ['tr', 'en'] });
  const [fieldError, setFieldError] = useState('');
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const set = (k) => (e) => { setForm({ ...form, [k]: e.currentTarget.value }); setFieldError(''); };

  async function submit(e) {
    e.preventDefault();
    const url = form.url.trim();
    const name = form.name.trim();
    if (!url && !name) {
      setFieldError(t('new.linkOrName'));
      document.getElementById(`${id}-url`).focus();
      return;
    }
    setBusy(true);
    setError(null);
    let persona;
    try {
      persona = await api.createPersona({
        name: name || provisionalName(url, t('new.untitled')),
        description: form.description.trim(), languages: form.languages,
      });
      if (url) {
        let res;
        try {
          res = await api.addSource(persona.id, url);
        } catch (err) {
          // The link is the point of the form: don't leave an empty persona behind.
          await api.deletePersona(persona.id).catch(() => {});
          throw err;
        }
        if (!name && res.source.title) await api.updatePersona(persona.id, { name: res.source.title });
        if (res.added.length) await api.ingest(persona.id, {});  // progress shows in the library
      }
    } catch (err) {
      setError(err);
      setBusy(false);
      return;
    }
    navigate(`/p/${persona.id}/library`);
  }

  return html`
    <section class="page page--narrow">
      <a class="back" href=${href('/')}>${t('nav.allPersonas')}</a>
      <h1 class="page__title" data-page-heading tabindex="-1">${t('new.title')}</h1>
      <p class="lead">${t('new.lead')}</p>

      <form class="form" onSubmit=${submit} noValidate>
        <div class="field">
          <label for=${`${id}-url`}>${t('field.channelLink')}</label>
          <input id=${`${id}-url`} class="input" type="url" inputMode="url" value=${form.url}
            onInput=${set('url')} placeholder="https://www.youtube.com/@…" autoComplete="off"
            aria-invalid=${fieldError ? 'true' : undefined}
            aria-describedby=${`${id}-url-hint${fieldError ? ` ${id}-url-err` : ''}`} />
          ${fieldError && html`<p class="field__error" id=${`${id}-url-err`}>${fieldError}</p>`}
          <p class="field__hint" id=${`${id}-url-hint`}>${t('field.channelLinkHint')}</p>
        </div>

        <div class="field">
          <label for=${`${id}-name`}>${t('field.name')} <span class="optional">${t('field.optional')}</span></label>
          <input id=${`${id}-name`} class="input" value=${form.name} onInput=${set('name')}
            maxLength="120" autoComplete="off" aria-describedby=${`${id}-name-hint`} />
          <p class="field__hint" id=${`${id}-name-hint`}>${t('field.nameHint')}</p>
        </div>

        <div class="field">
          <label for=${`${id}-desc`}>${t('field.description')} <span class="optional">${t('field.optional')}</span></label>
          <textarea id=${`${id}-desc`} class="input" rows="3" value=${form.description}
            onInput=${set('description')} maxLength="2000" aria-describedby=${`${id}-desc-hint`}></textarea>
          <p class="field__hint" id=${`${id}-desc-hint`}>${t('field.descriptionHint')}</p>
        </div>

        <${LanguageChoice} value=${form.languages} onChange=${(languages) => setForm({ ...form, languages })} />

        <${ErrorNotice} error=${error} />
        <div class="form__actions">
          <button class="btn btn--primary" type="submit" disabled=${busy} aria-busy=${busy ? 'true' : undefined}>
            ${busy ? t(form.url.trim() ? 'new.collecting' : 'new.creating') : t('new.submit')}
          </button>
          <a class="btn btn--quiet" href=${href('/')}>${t('common.cancel')}</a>
        </div>
      </form>
    </section>`;
}
