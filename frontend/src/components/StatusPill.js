import { html } from '../lib/html.js';
import { useI18n } from '../lib/i18n.js';

export const STATUS_GROUP = {
  indexed: 'ready',
  processed: 'working', queued: 'working', fetching: 'working',
  discovered: 'waiting',
  failed: 'problem',
};

export function StatusPill({ status }) {
  const { t } = useI18n();
  const group = STATUS_GROUP[status] || 'waiting';
  return html`<span class=${`pill pill--${group}`}>${t(`status.${group}`)}</span>`;
}
