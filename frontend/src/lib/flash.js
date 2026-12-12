// One-shot message handed from one page to the next (e.g. "persona created, but the link failed").
let pending = null;
export const setFlash = (value) => { pending = value; };
export const takeFlash = () => { const v = pending; pending = null; return v; };
