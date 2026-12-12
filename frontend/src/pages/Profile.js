import { html, useId, useState } from '../lib/html.js';
import { api } from '../lib/api.js';
import { useI18n } from '../lib/i18n.js';
import { navigate } from '../lib/router.js';
import { ErrorNotice } from '../components/Notice.js';
import { useToast } from '../components/Toast.js';

/** Which caption languages to fetch. At least one must stay selected. */
export function LanguageChoice({ value, onChange }) {
  const { t } = useI18n();
  const toggle = (lang) => {
    const next = value.includes(lang) ? value.filter((l) => l !== lang) : [...value, lang];
    if (next.length) onChange(['tr', 'en'].filter((l) => next.includes(l)));
  };
  return html`
    <fieldset class="field fieldset">
      <legend>${t('field.languages')}</legend>
      <p class="field__hint">${t('field.languagesHint')}</p>
      <div class="checks">
        ${['tr', 'en'].map((lang) => html`
          <label class="check">
            <input type="checkbox" checked=${value.includes(lang)} onChange=${() => toggle(lang)}
              disabled=${value.length === 1 && value.includes(lang)} />
            <span>${t(`lang.${lang}`)}</span>
          </label>`)}
      </div>
    </fieldset>`;
}

export function Profile({ persona, setPersona }) {
  const { t } = useI18n();
  const toast = useToast();
  const id = useId();
  const [form, setForm] = useState({
    name: persona.name, description: persona.description,
    languages: persona.languages, allow_general_knowledge: persona.allow_general_knowledge,
  });
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  async function save(e) {
    e.preventDefault();
    if (!form.name.trim()) {
      setError({ code: 'VALIDATION_ERROR' });
      return;
    }
    setBusy(true);
    setError(null);
    try {
      setPersona(await api.updatePersona(persona.id, { ...form, name: form.name.trim() }));
      toast(t('profile.saved'));
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (!confirm(t('profile.deleteConfirm', { name: persona.name }))) return;
    try {
      await api.deletePersona(persona.id);
      toast(t('profile.deleted', { name: persona.name }));
      navigate('/');
    } catch (err) {
      setError(err);
    }
  }

  return html`
    <section class="page page--narrow" aria-labelledby=${`${id}-h`}>
      <h2 class="section__title" id=${`${id}-h`}>${t('profile.title')}</h2>
      <form class="form" onSubmit=${save} noValidate>
        <div class="field">
          <label for=${`${id}-name`}>${t('field.name')}</label>
          <input id=${`${id}-name`} class="input" value=${form.name} maxLength="120"
            onInput=${(e) => setForm({ ...form, name: e.currentTarget.value })} />
        </div>
        <div class="field">
          <label for=${`${id}-desc`}>${t('field.description')} <span class="optional">${t('field.optional')}</span></label>
          <textarea id=${`${id}-desc`} class="input" rows="3" value=${form.description} maxLength="2000"
            onInput=${(e) => setForm({ ...form, description: e.currentTarget.value })}></textarea>
        </div>
        <${LanguageChoice} value=${form.languages} onChange=${(languages) => setForm({ ...form, languages })} />
        <div class="field">
          <label class="check check--block">
            <input type="checkbox" checked=${form.allow_general_knowledge} aria-describedby=${`${id}-gk`}
              onChange=${(e) => setForm({ ...form, allow_general_knowledge: e.currentTarget.checked })} />
            <span>${t('field.generalKnowledge')}</span>
          </label>
          <p class="field__hint field__hint--indent" id=${`${id}-gk`}>${t('field.generalKnowledgeHint')}</p>
        </div>
        <${ErrorNotice} error=${error} />
        <div class="form__actions">
          <button class="btn btn--primary" type="submit" disabled=${busy}>${t('profile.save')}</button>
        </div>
      </form>

      <div class="danger">
        <h2 class="section__title">${t('profile.deleteTitle')}</h2>
        <p class="muted">${t('profile.deleteText')}</p>
        <button type="button" class="btn btn--danger" onClick=${remove}>${t('profile.delete')}</button>
      </div>
    </section>`;
}
