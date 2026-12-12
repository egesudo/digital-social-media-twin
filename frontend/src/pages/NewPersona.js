import { html, useId, useState } from '../lib/html.js';
import { api } from '../lib/api.js';
import { useI18n } from '../lib/i18n.js';
import { href, navigate } from '../lib/router.js';
import { setFlash } from '../lib/flash.js';
import { ErrorNotice } from '../components/Notice.js';
import { LanguageChoice } from './Profile.js';

export function NewPersona() {
  const { t } = useI18n();
  const id = useId();
  const [form, setForm] = useState({ name: '', description: '', url: '', languages: ['tr', 'en'] });
  const [nameError, setNameError] = useState('');
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const set = (k) => (e) => setForm({ ...form, [k]: e.currentTarget.value });

  async function submit(e) {
    e.preventDefault();
    if (!form.name.trim()) {
      setNameError(t('new.nameRequired'));
      document.getElementById(`${id}-name`).focus();
      return;
    }
    setBusy(true);
    setError(null);
    let persona;
    try {
      persona = await api.createPersona({
        name: form.name.trim(), description: form.description.trim(), languages: form.languages,
      });
    } catch (err) {
      setError(err);
      setBusy(false);
      return;
    }
    if (form.url.trim()) {
      try {
        const res = await api.addSource(persona.id, form.url.trim());
        if (res.added.length) await api.ingest(persona.id, {});  // progress shows in the library
      } catch (err) {
        setFlash({ kind: 'error', error: err });
      }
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
          <label for=${`${id}-name`}>${t('field.name')}</label>
          <input id=${`${id}-name`} class="input" value=${form.name} onInput=${(e) => { set('name')(e); setNameError(''); }}
            maxLength="120" autoComplete="off" aria-invalid=${nameError ? 'true' : undefined}
            aria-describedby=${nameError ? `${id}-name-err` : undefined} />
          ${nameError && html`<p class="field__error" id=${`${id}-name-err`}>${nameError}</p>`}
        </div>

        <div class="field">
          <label for=${`${id}-desc`}>${t('field.description')} <span class="optional">${t('field.optional')}</span></label>
          <textarea id=${`${id}-desc`} class="input" rows="3" value=${form.description}
            onInput=${set('description')} maxLength="2000" aria-describedby=${`${id}-desc-hint`}></textarea>
          <p class="field__hint" id=${`${id}-desc-hint`}>${t('field.descriptionHint')}</p>
        </div>

        <div class="field">
          <label for=${`${id}-url`}>${t('field.firstLink')} <span class="optional">${t('field.optional')}</span></label>
          <input id=${`${id}-url`} class="input" type="url" inputMode="url" value=${form.url}
            onInput=${set('url')} placeholder="https://www.youtube.com/@…" aria-describedby=${`${id}-url-hint`} />
          <p class="field__hint" id=${`${id}-url-hint`}>${t('field.linkHint')}</p>
        </div>

        <${LanguageChoice} value=${form.languages} onChange=${(languages) => setForm({ ...form, languages })} />

        <${ErrorNotice} error=${error} />
        <div class="form__actions">
          <button class="btn btn--primary" type="submit" disabled=${busy} aria-busy=${busy ? 'true' : undefined}>
            ${busy ? t('new.creating') : t('new.submit')}
          </button>
          <a class="btn btn--quiet" href=${href('/')}>${t('common.cancel')}</a>
        </div>
      </form>
    </section>`;
}
