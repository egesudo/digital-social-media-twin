import { createContext, html, useCallback, useContext, useRef, useState } from '../lib/html.js';

const ToastContext = createContext(() => {});

/** One polite live region for confirmations ("Saved"). Always in the DOM so it is announced. */
export function ToastProvider({ children }) {
  const [msg, setMsg] = useState('');
  const timer = useRef(0);
  const show = useCallback((text) => {
    clearTimeout(timer.current);
    setMsg('');
    requestAnimationFrame(() => setMsg(text));
    timer.current = setTimeout(() => setMsg(''), 4000);
  }, []);
  return html`<${ToastContext.Provider} value=${show}>
    ${children}
    <div class=${`toast${msg ? ' toast--on' : ''}`} role="status" aria-live="polite">${msg}</div>
  <//>`;
}

export const useToast = () => useContext(ToastContext);
