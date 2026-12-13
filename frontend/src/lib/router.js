// Hash router: works when the app is opened from any path and needs no server rules.
import { useEffect, useState } from './html.js';

function parse(hash) {
  const parts = hash.replace(/^#\/?/, '').split('/').filter(Boolean).map(decodeURIComponent);
  const [a, id, b, cid] = parts;
  if (parts.length === 0) return { name: 'dashboard' };
  if (a === 'new' && parts.length === 1) return { name: 'new' };
  if (a === 'setup' && parts.length === 1) return { name: 'setup' };
  if (a === 'p' && id) {
    if (!b) return { name: 'chat', id };
    if (b === 'chat' && cid) return { name: 'chat', id, cid };
    if (b === 'library' && !cid) return { name: 'library', id };
    if (b === 'profile' && !cid) return { name: 'profile', id };
  }
  return { name: 'notfound' };
}

export function useRoute() {
  const [hash, setHash] = useState(location.hash);
  useEffect(() => {
    const onChange = () => setHash(location.hash);
    addEventListener('hashchange', onChange);
    return () => removeEventListener('hashchange', onChange);
  }, []);
  return { ...parse(hash), key: hash };
}

export const href = (path) => `#${path}`;

export function navigate(path, { replace = false } = {}) {
  if (replace) history.replaceState(null, '', `#${path}`);
  else location.hash = path;
}
