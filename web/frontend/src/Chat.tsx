import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import {
  Activity, Check, ChevronDown, Copy, Mail, MailSearch, MessageSquare, Plus, RotateCcw, Send, Square,
} from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import { indexLabel, messageFrom, streamChat } from './api';
import type { ChatEvent, Index, Source } from './api';
import { Alert, IndexEmpty } from './ui';

type ActivityEvent = Extract<ChatEvent, { type: 'activity' }>;

interface Turn {
  id: number;
  prompt: string;
  answer: string;
  sources: Source[];
  status: 'running' | 'completed' | 'failed' | 'stopped';
  error?: string;
}

const suggestions = [
  'Summarize the main topics in this archive.',
  'Which emails mention deadlines or next steps?',
  'Find recent emails that ask for a reply.',
];

const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' });

function sourceDate(date: string | null) {
  if (!date) return '';
  const timestamp = new Date(date);
  return Number.isNaN(timestamp.valueOf()) ? '' : dateFormat.format(timestamp);
}

function Sources({ sources }: { sources: Source[] }) {
  if (!sources.length) return null;
  return (
    <details className="sources">
      <summary><Mail size={16} aria-hidden="true" />{sources.length} email {sources.length === 1 ? 'source' : 'sources'}<ChevronDown size={16} className="summary-chevron" aria-hidden="true" /></summary>
      <ol className="source-list">
        {sources.map((source, offset) => (
          <li key={source.id} className="source-card">
            <span className="source-number" aria-label={`Source ${source.number ?? offset + 1}`}>{source.number ?? offset + 1}</span>
            <div>
              <h3>{source.subject || '(No subject)'}</h3>
              <p className="source-meta">{[source.sender, sourceDate(source.date)].filter(Boolean).join(' · ')}</p>
              {source.excerpt && <blockquote>{source.excerpt}</blockquote>}
            </div>
          </li>
        ))}
      </ol>
    </details>
  );
}

function CopyAnswer({ answer }: { answer: string }) {
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState(false);
  const timeout = useRef<number>(0);
  useEffect(() => () => window.clearTimeout(timeout.current), []);

  async function copy() {
    try {
      await navigator.clipboard.writeText(answer);
      setCopied(true);
      setError(false);
    } catch {
      setError(true);
    }
    window.clearTimeout(timeout.current);
    timeout.current = window.setTimeout(() => { setCopied(false); setError(false); }, 1800);
  }

  return (
    <button className="text-button copy-button" type="button" onClick={() => { void copy(); }}>
      {copied ? <Check size={15} aria-hidden="true" /> : <Copy size={15} aria-hidden="true" />}
      {copied ? 'Copied' : error ? 'Copy unavailable' : 'Copy'}
    </button>
  );
}

function ChatSession({ index }: { index: Index }) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [draft, setDraft] = useState('');
  const [activities, setActivities] = useState<ActivityEvent[]>([]);
  const [activityOpen, setActivityOpen] = useState(false);
  const conversationId = useRef<string>(undefined);
  const controllerRef = useRef<AbortController>(undefined);
  const nextId = useRef(0);
  const composer = useRef<HTMLTextAreaElement>(null);
  const transcript = useRef<HTMLDivElement>(null);
  const followTranscript = useRef(true);
  const lastTurn = turns.at(-1);
  const running = lastTurn?.status === 'running';

  useEffect(() => () => {
    const controller = controllerRef.current;
    controllerRef.current = undefined;
    controller?.abort();
  }, []);

  useLayoutEffect(() => {
    const pane = transcript.current;
    if (pane && followTranscript.current) pane.scrollTop = pane.scrollHeight;
  }, [turns]);

  function reset() {
    const controller = controllerRef.current;
    controllerRef.current = undefined;
    controller?.abort();
    conversationId.current = undefined;
    setTurns([]);
    setActivities([]);
    setDraft('');
    followTranscript.current = true;
    composer.current?.focus();
  }

  async function run(prompt: string, retryId?: number) {
    if (controllerRef.current) return;
    const controller = new AbortController();
    controllerRef.current = controller;
    followTranscript.current = true;
    const id = retryId ?? nextId.current++;
    const turn: Turn = { id, prompt, answer: '', sources: [], status: 'running' };
    setTurns((current) => retryId === undefined ? [...current, turn] : current.map((item) => item.id === id ? turn : item));
    setActivities([]);
    let startedConversation: string | undefined;

    const update = (changes: Partial<Turn>) => setTurns((current) => current.map((item) => item.id === id ? { ...item, ...changes } : item));

    try {
      await streamChat(prompt, index.index_name, conversationId.current, controller.signal, (event) => {
        if (controllerRef.current !== controller) return;
        switch (event.type) {
          case 'start':
            startedConversation = event.conversation_id;
            break;
          case 'activity':
            setActivities((current) => {
              const last = current.at(-1);
              if (last?.label === event.label && last?.task_id === event.task_id) return current;
              return [...current, event];
            });
            break;
          case 'delta':
            setTurns((current) => current.map((item) => item.id === id ? { ...item, answer: item.answer + event.text } : item));
            break;
          case 'done':
            conversationId.current = startedConversation ?? conversationId.current;
            update({ answer: event.text, sources: event.sources, status: 'completed' });
            break;
        }
      });
    } catch (error) {
      if (controllerRef.current !== controller) return;
      if (controller.signal.aborted) update({ status: 'stopped' });
      else update({ status: 'failed', error: messageFrom(error) });
    } finally {
      if (controllerRef.current === controller) controllerRef.current = undefined;
    }
  }

  function submit(event?: FormEvent<HTMLFormElement>) {
    event?.preventDefault();
    const prompt = draft.trim();
    if (!prompt || controllerRef.current) return;
    setDraft('');
    void run(prompt);
  }

  const latestActivity = activities.at(-1)?.label;

  return (
    <div className="chat-workspace">
      <section className="surface chat-card" aria-label="Conversation">
        <div className="chat-toolbar">
          <h2><MessageSquare size={18} aria-hidden="true" /> Conversation</h2>
          <button className="button button-secondary new-chat" type="button" onClick={reset} disabled={!turns.length && !draft}>
            <Plus size={16} aria-hidden="true" />New chat
          </button>
        </div>
        <div className="transcript" ref={transcript} onScroll={(event) => {
          const pane = event.currentTarget;
          followTranscript.current = pane.scrollHeight - pane.scrollTop - pane.clientHeight < 80;
        }}>
          {!turns.length && (
            <div className="chat-empty">
              <div className="empty-icon"><MailSearch size={27} aria-hidden="true" /></div>
              <h3>Ask a question about your email</h3>
              <p>Search <strong>{indexLabel(index.index_name)}</strong> for details, themes, and follow-ups.</p>
              <ul className="suggestions">
                {suggestions.map((suggestion) => <li key={suggestion}>
                  <button type="button" className="suggestion" onClick={() => { setDraft(suggestion); composer.current?.focus(); }}>{suggestion}</button>
                </li>)}
              </ul>
            </div>
          )}
          {turns.map((turn) => (
            <article className="turn" aria-label="Chat turn" key={turn.id}>
              <div className="user-turn"><p>{turn.prompt}</p></div>
              <div className="assistant-turn">
                <span className="assistant-avatar"><MailSearch size={18} aria-hidden="true" /></span>
                <div className="assistant-message">
                  <span className="message-author">Email Haystack</span>
                  {turn.answer && <div className="markdown"><ReactMarkdown disallowedElements={['img']}>{turn.answer}</ReactMarkdown></div>}
                  {turn.status === 'running' && !turn.answer && <p className="chat-working">{latestActivity ?? 'Getting started…'}</p>}
                  {turn.status === 'completed' && <><Sources sources={turn.sources} /><CopyAnswer answer={turn.answer} /></>}
                  {turn.status === 'failed' && turn.error && <Alert message={turn.error} />}
                  {turn.status === 'stopped' && <p className="muted">Response stopped.</p>}
                  {turn.id === lastTurn?.id && ['stopped', 'failed'].includes(turn.status) && (
                    <button type="button" className="button button-secondary" onClick={() => { void run(turn.prompt, turn.id); }}>
                      <RotateCcw size={15} aria-hidden="true" />Retry response
                    </button>
                  )}
                </div>
              </div>
            </article>
          ))}
        </div>
        <div className="composer-wrap">
          <form className="composer" onSubmit={submit}>
            <label htmlFor="chat-message" className="sr-only">Message</label>
            <textarea id="chat-message" ref={composer} placeholder="Ask about your email…" rows={2} value={draft} maxLength={8000}
              onChange={(event) => setDraft(event.target.value)} onKeyDown={(event) => {
                if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                  event.preventDefault();
                  submit();
                }
              }} />
            {running ? (
              <button className="send-button stop-button" type="button" aria-label="Stop response" title="Stop response" onClick={() => controllerRef.current?.abort()}>
                <Square size={16} fill="currentColor" aria-hidden="true" />
              </button>
            ) : (
              <button className="send-button" type="submit" aria-label="Send message" title="Send message" disabled={!draft.trim()}>
                <Send size={18} strokeWidth={2.2} aria-hidden="true" />
              </button>
            )}
          </form>
          <p className="composer-hint">Enter to send <span aria-hidden="true">·</span> Shift + Enter for a new line</p>
        </div>
        <p className="sr-only" role="status">{running ? latestActivity ?? 'Getting started' : lastTurn?.status === 'completed' ? 'Answer ready' : ''}</p>
      </section>
      <aside className="surface activity-panel" aria-label="Agent activity">
        <h2 className="desktop-activity-title"><Activity size={18} aria-hidden="true" />Activity</h2>
        <button className="mobile-activity-title" type="button" aria-expanded={activityOpen} aria-controls="activity-events" onClick={() => setActivityOpen(!activityOpen)}>
          <Activity size={18} aria-hidden="true" />Activity <ChevronDown size={17} className="summary-chevron" aria-hidden="true" />
        </button>
        <div className={activityOpen ? 'activity-expanded' : 'activity-collapsed'} id="activity-events">
          {activities.length ? <ol className="activity-list">
            {activities.map((event, offset) => <li key={offset} className={running && offset === activities.length - 1 ? 'active' : undefined}>
              <span className="activity-dot" aria-hidden="true" /><span>{event.label}</span>
            </li>)}
          </ol> : <p className="activity-empty">{running ? 'Waiting for the agent…' : 'Search and agent updates will appear here.'}</p>}
        </div>
      </aside>
    </div>
  );
}

export function Chat({ index, loading }: { index?: Index; loading: boolean }) {
  return (
    <section className="page chat-page" aria-labelledby="chat-title">
      <div className="page-heading">
        <h1 id="chat-title">Chat</h1>
        <p>Ask questions and get answers grounded in your indexed email.</p>
      </div>
      {index ? <ChatSession index={index} /> : loading ? <p className="muted" role="status">Loading indexes…</p> : <IndexEmpty>Choose what to look for in your archive before starting a conversation.</IndexEmpty>}
    </section>
  );
}
