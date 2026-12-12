import { html, useId } from '../lib/html.js';

/**
 * Determinate when `max` > 0, otherwise indeterminate (no aria-valuenow, per ARIA).
 * `valueText` is what screen readers announce ("8 of 20 videos").
 */
export function ProgressBar({ label, value = 0, max = 0, valueText, hint, compact = false }) {
  const id = useId();
  const determinate = max > 0;
  const pct = determinate ? Math.min(100, Math.round((value / max) * 100)) : 0;
  return html`
    <div class=${`progress${compact ? ' progress--compact' : ''}`}>
      <div class="progress__head">
        <span id=${`${id}-l`} class="progress__label">${label}</span>
        ${determinate && html`<span class="progress__count" aria-hidden="true">${value} / ${max}</span>`}
      </div>
      <div class=${`progress__track${determinate ? '' : ' progress__track--busy'}`} role="progressbar"
        aria-labelledby=${`${id}-l`} aria-valuemin=${determinate ? 0 : undefined}
        aria-valuemax=${determinate ? max : undefined} aria-valuenow=${determinate ? value : undefined}
        aria-valuetext=${valueText}>
        <div class="progress__fill" style=${determinate ? `width:${pct}%` : ''}></div>
      </div>
      ${hint && html`<p class="progress__hint">${hint}</p>`}
    </div>`;
}
