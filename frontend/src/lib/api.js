// Thin client for the FastAPI backend (same origin, so no keys or CORS in the browser).

export class ApiError extends Error {
  constructor(status, code, message, details = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

async function request(method, path, body, { form } = {}) {
  const opts = { method, headers: { Accept: 'application/json' } };
  if (form) {
    opts.body = form;
  } else if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(`/api/v1${path}`, opts);
  } catch (err) {
    throw new ApiError(0, 'OFFLINE', err.message);
  }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const e = (data && data.error) || {};
    throw new ApiError(res.status, e.code || 'INTERNAL', e.message || res.statusText, e.details);
  }
  return data;
}

const enc = encodeURIComponent;

export const api = {
  health: () => request('GET', '/health'),

  // setup screen (answers only from this computer; keys are never sent back)
  setupStatus: () => request('GET', '/setup/status'),
  saveKeys: (body) => request('POST', '/setup/keys', body),
  testClaude: () => request('POST', '/setup/test/claude', {}),
  saveEngine: (provider, ollamaModel) => request('POST', '/setup/engine',
    ollamaModel ? { provider, ollama_model: ollamaModel } : { provider }),
  testOllama: (model) => request('POST', '/setup/test/ollama', { provider: 'ollama', ollama_model: model }),
  testYoutube: (url) => request('POST', '/setup/test/youtube', url ? { url } : {}),
  testTranscript: (url) => request('POST', '/setup/test/transcript', { url }),
  prepareModels: () => request('POST', '/setup/models/prepare', {}),

  personas: () => request('GET', '/personas'),
  persona: (id) => request('GET', `/personas/${enc(id)}`),
  createPersona: (body) => request('POST', '/personas', body),
  updatePersona: (id, body) => request('PATCH', `/personas/${enc(id)}`, body),
  deletePersona: (id) => request('DELETE', `/personas/${enc(id)}`),

  addSource: (id, url) => request('POST', `/personas/${enc(id)}/sources`, { url }),
  sources: (id) => request('GET', `/personas/${enc(id)}/sources`),
  updateSource: (sid, body) => request('PATCH', `/sources/${enc(sid)}`, body),
  syncSource: (sid) => request('POST', `/sources/${enc(sid)}/sync`),
  topics: (id) => request('GET', `/personas/${enc(id)}/topics`),
  uploadSubtitle: (id, form) => request('POST', `/personas/${enc(id)}/sources/subtitle`, undefined, { form }),
  videos: (id) => request('GET', `/personas/${enc(id)}/videos`),
  ingest: (id, body = {}) => request('POST', `/personas/${enc(id)}/videos/ingest`, body),
  jobs: (id) => request('GET', `/personas/${enc(id)}/jobs`),
  transcript: (videoId) => request('GET', `/videos/${enc(videoId)}/transcript`),
  deleteVideo: (videoId) => request('DELETE', `/videos/${enc(videoId)}`),
  reindex: (id) => request('POST', `/personas/${enc(id)}/reindex`),

  conversations: (id) => request('GET', `/personas/${enc(id)}/conversations`),
  createConversation: (id) => request('POST', `/personas/${enc(id)}/conversations`, {}),
  conversation: (cid) => request('GET', `/conversations/${enc(cid)}`),
  deleteConversation: (cid) => request('DELETE', `/conversations/${enc(cid)}`),
  ask: (cid, content, filters) => request('POST', `/conversations/${enc(cid)}/messages`,
    filters ? { content, filters } : { content }),
};
