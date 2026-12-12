import { html } from '../lib/html.js';
import { useI18n } from '../lib/i18n.js';
import { Icon } from './Icon.js';

/** tone: info | error | success. Errors use role=alert so they are announced at once. */
export function Notice({ tone = 'info', title, children, action }) {
  const icon = tone === 'error' ? 'alert' : tone === 'success' ? 'check' : 'info';
  return html`
    <div class=${`notice notice--${tone}`} role=${tone === 'error' ? 'alert' : 'status'}>
      <${Icon} name=${icon} />
      <div class="notice__body">
        ${title && html`<p class="notice__title">${title}</p>`}
        ${children && html`<div class="notice__text">${children}</div>`}
        ${action && html`<div class="notice__action">${action}</div>`}
      </div>
    </div>`;
}

/** Renders an ApiError in the user's language, saying what happened and what to do. */
export function ErrorNotice({ error, action }) {
  const { errorText } = useI18n();
  if (!error) return null;
  const { title, text } = errorText(error);
  return html`<${Notice} tone="error" title=${title} action=${action}>${text}<//>`;
}
