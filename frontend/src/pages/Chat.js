import { html, useEffect, useId, useRef, useState } from '../lib/html.js';
import { api } from '../lib/api.js';
import { useI18n } from '../lib/i18n.js';
import { href, navigate } from '../lib/router.js';
import { useAsync } from '../lib/useAsync.js';
import { Answer } from '../components/Answer.js';
import { EmptyState } from '../components/EmptyState.js';
import { Icon } from '../components/Icon.js';
import { ErrorNotice, Notice } from '../components/Notice.js';
import { ProgressBar } from '../components/ProgressBar.js';
import { readiness } from './Dashboard.js';

const MAX_LEN = 2000;
const STARTER_TOPICS = 8;
const reduceMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

function ConversationList({ persona, items, activeId, onNew, onDelete }) {
  const { t } = useI18n();
  return html`
    <nav class="convs" aria-label=${t('chat.conversations')}>
      <button type="button" class="btn btn--quiet convs__new" onClick=${onNew}>
        <${Icon} name="plus" />${t('chat.new')}
      </button>
      ${items.length > 0 && html`
        <ul class="convs__list">
          ${items.map((c) => html`
            <li class=${`convs__item${c.id === activeId ? ' is-active' : ''}`}>
              <a class="convs__link" href=${href(`/p/${persona.id}/chat/${c.id}`)}
                aria-current=${c.id === activeId ? 'page' : undefined}>${c.title || t('chat.untitled')}</a>
              <button type="button" class="icon-btn icon-btn--small" onClick=${() => onDelete(c)}
                aria-label=${t('chat.delete', { title: c.title || t('chat.untitled') })}>
                <${Icon} name="trash" size=${16} />
              </button>
            </li>`)}
        </ul>`}
    </nav>`;
}

/** Optional scope: answer only from videos labelled with one topic. */
function TopicScope({ topics, value, onChange }) {
  const { t } = useI18n();
  const id = useId();
  if (!topics.length) return null;
  return html`
    <div class="scope">
      <label for=${`${id}-topic`}>${t('topics.scope')}</label>
      <select id=${`${id}-topic`} class="input input--compact" value=${value}
        onChange=${(e) => onChange(e.currentTarget.value)}>
        <option value="">${t('topics.allVideos')}</option>
        ${topics.map((x) => html`<option value=${x.label}>${t('topics.option', { topic: x.label, n: x.videos })}</option>`)}
      </select>
    </div>`;
}

function Composer({ value, onChange, onSend, busy, disabled, children }) {
  const { t } = useI18n();
  const id = useId();
  const ref = useRef(null);

  useEffect(() => {  // grow with the text, up to the CSS max-height
    const el = ref.current;
    el.style.height = 'auto';
    el.style.height = `${el.scrollHeight}px`;
  }, [value]);

  const onKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      onSend();
    }
  };

  return html`
    <form class="composer" onSubmit=${(e) => { e.preventDefault(); onSend(); }}>
      ${children}
      <label class="sr-only" for=${`${id}-q`}>${t('chat.questionLabel')}</label>
      <textarea id=${`${id}-q`} ref=${ref} class="composer__input" rows="1" value=${value}
        maxLength=${MAX_LEN} placeholder=${t('chat.placeholder')} disabled=${disabled}
        aria-describedby=${`${id}-hint`} onInput=${(e) => onChange(e.currentTarget.value)} onKeyDown=${onKeyDown}></textarea>
      <button class="btn btn--primary composer__send" type="submit" aria-label=${t('chat.send')} disabled=${disabled || busy || !value.trim()}>
        <${Icon} name="send" /><span>${t('chat.send')}</span>
      </button>
      <p class="composer__hint" id=${`${id}-hint`}>${t('chat.keysHint')}</p>
    </form>`;
}

export function Chat({ persona, cid }) {
  const { t, health } = useI18n();
  const convs = useAsync(() => api.conversations(persona.id), [persona.id]);
  const topicList = useAsync(() => api.topics(persona.id), [persona.id]);
  const [topic, setTopic] = useState('');
  const [activeId, setActiveId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [loadError, setLoadError] = useState(null);
  const [draft, setDraft] = useState('');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState(null);
  const endRef = useRef(null);
  const active = useRef(null);
  active.current = activeId;

  function reset() {
    setActiveId(null);
    setMessages([]);
    setError(null);
    setLoadError(null);
  }

  // Follow the URL when the user picks a conversation; ignore the one we just created.
  useEffect(() => {
    if (!cid) { reset(); return; }
    if (cid === active.current) return;
    setActiveId(cid);
    setMessages([]);
    setLoadError(null);
    api.conversation(cid).then((c) => setMessages(c.messages), setLoadError);
  }, [cid]);

  // While waiting, keep the progress line in view; when the answer lands, bring the
  // question and the start of the answer to the top (long answers read top-down).
  useEffect(() => {
    const behavior = reduceMotion() ? 'auto' : 'smooth';
    if (pending) {
      endRef.current?.scrollIntoView({ block: 'center', behavior });
    } else if (messages.length) {
      const questions = document.querySelectorAll('.thread .q');
      questions[questions.length - 1]?.scrollIntoView({ block: 'start', behavior });
    }
  }, [messages.length, pending]);

  async function send(text) {
    const q = (text ?? draft).trim();
    if (!q || pending) return;
    setPending(true);
    setError(null);
    setDraft('');
    setMessages((m) => [...m, { id: 'pending-user', role: 'user', content: q }]);
    try {
      let id = active.current;
      if (!id) {
        const conv = await api.createConversation(persona.id);
        id = conv.id;
        active.current = id;
        setActiveId(id);
        navigate(`/p/${persona.id}/chat/${id}`, { replace: true });
      }
      const res = await api.ask(id, q, topic ? { topics: [topic] } : undefined);
      setMessages((m) => [...m.filter((x) => x.id !== 'pending-user'), res.user_message, res.assistant_message]);
      convs.reload();
    } catch (err) {
      setMessages((m) => m.filter((x) => x.id !== 'pending-user'));
      setDraft(q);
      setError(err);
    } finally {
      setPending(false);
    }
  }

  function startNew() {
    reset();
    navigate(`/p/${persona.id}`, { replace: true });
    document.querySelector('.composer__input')?.focus();
  }

  async function removeConversation(c) {
    if (!confirm(t('chat.deleteConfirm', { title: c.title || t('chat.untitled') }))) return;
    try {
      await api.deleteConversation(c.id);
      if (c.id === active.current) startNew();
      convs.reload();
    } catch (err) {
      setError(err);
    }
  }

  const { ready, working } = readiness(persona.stats);
  const lastAssistant = [...messages].reverse().find((m) => m.role === 'assistant');
  const llmMissing = health && health.answer_engine_ready === false;
  const topics = topicList.data || [];
  const chooseTopic = (x) => {
    setTopic(x);
    document.querySelector('.composer__input')?.focus();
  };

  if (!ready) {
    return html`<${EmptyState}
      title=${working ? t('chat.preparingTitle') : t('chat.noVideosTitle')}
      text=${working ? t('chat.preparingText') : t('chat.noVideosText')}
      action=${html`<a class="btn btn--primary" href=${href(`/p/${persona.id}/library`)}>${t('chat.toLibrary')}</a>`} />`;
  }

  return html`
    <div class="chat">
      <${ConversationList} persona=${persona} items=${convs.data || []} activeId=${activeId}
        onNew=${startNew} onDelete=${removeConversation} />

      <section class="chat__main" aria-label=${t('chat.aria', { name: persona.name })}>
        <p class="chat__disclaimer">${t('chat.disclaimer', { name: persona.name })}</p>
        ${llmMissing && html`<${Notice} title=${t('chat.engineMissingTitle')}
          action=${html`<a class="btn btn--quiet btn--small" href=${href('/setup')}>${t('dash.setupAction')}</a>`}>${t('chat.engineMissingText')}<//>`}
        <${ErrorNotice} error=${loadError} />

        <div class="thread" aria-live="polite" aria-busy=${pending ? 'true' : 'false'}>
          ${messages.length === 0 && !pending && html`
            <div class="starters">
              <p class="starters__title">${t('chat.startTitle', { name: persona.name })}</p>
              <p class="muted">${t('chat.startText')}</p>
              <ul class="followups__list">
                ${['chat.starter1', 'chat.starter2', 'chat.starter3'].map((k) => html`
                  <li><button type="button" class="chip-btn" onClick=${() => send(t(k))}
                    disabled=${llmMissing}>${t(k)}</button></li>`)}
              </ul>
              ${topics.length > 0 && html`
                <p class="starters__sub" id="starter-topics">${t('topics.starterTitle')}</p>
                <ul class="tags" aria-labelledby="starter-topics">
                  ${topics.slice(0, STARTER_TOPICS).map((x) => html`
                    <li><button type="button" class=${`tag${topic === x.label ? ' is-on' : ''}`}
                      aria-pressed=${topic === x.label ? 'true' : 'false'}
                      onClick=${() => chooseTopic(topic === x.label ? '' : x.label)}>${x.label}</button></li>`)}
                </ul>`}
            </div>`}

          ${messages.map((m) => (m.role === 'user'
            ? html`<div class="q" key=${m.id}><p class="q__text">${m.content}</p></div>`
            : html`<${Answer} key=${m.id} message=${m} showFollowups=${m === lastAssistant && !pending}
                onFollowup=${(q) => send(q)} />`))}

          ${pending && html`
            <div class="thinking">
              <${ProgressBar} compact label=${t('chat.thinking')} />
            </div>`}
          <div ref=${endRef}></div>
        </div>

        <${ErrorNotice} error=${error} />
        <${Composer} value=${draft} onChange=${setDraft} onSend=${() => send()} busy=${pending}
          disabled=${llmMissing}>
          <${TopicScope} topics=${topics} value=${topic} onChange=${setTopic} />
        <//>
      </section>
    </div>`;
}
