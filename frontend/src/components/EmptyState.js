import { html } from '../lib/html.js';

export function EmptyState({ title, text, action }) {
  return html`
    <div class="empty">
      <h2 class="empty__title">${title}</h2>
      ${text && html`<p class="empty__text">${text}</p>`}
      ${action && html`<div class="empty__action">${action}</div>`}
    </div>`;
}
