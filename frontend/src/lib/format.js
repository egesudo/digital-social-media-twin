export function fmtTime(sec) {
  const s = Math.max(0, Math.floor(sec || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const ss = String(s % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`;
}

const locale = (lang) => (lang === 'tr' ? 'tr-TR' : 'en-GB');

export function fmtDate(iso, lang) {
  if (!iso) return '';
  return new Intl.DateTimeFormat(locale(lang), { day: 'numeric', month: 'short', year: 'numeric' })
    .format(new Date(iso));
}

export function fmtDateTime(iso, lang) {
  if (!iso) return '';
  return new Intl.DateTimeFormat(locale(lang), { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
    .format(new Date(iso));
}

export function fmtDuration(sec, lang) {
  if (!sec) return '';
  const m = Math.round(sec / 60);
  return lang === 'tr' ? `${m} dk` : `${m} min`;
}

export function initials(name) {
  return (name || '?').trim().split(/\s+/).slice(0, 2).map((w) => w[0]).join('').toLocaleUpperCase();
}
