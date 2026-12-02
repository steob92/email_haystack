export interface Index {
  index_name: string | null;
  collection: string;
}

export type QuestionKind = 'noul' | 'score' | 'choice';
export type EntryIdField = 'message_id' | 'subject';

export interface Question {
  id: string;
  text: string;
  kind: QuestionKind;
  choices: string[];
  levels: string[];
}

export interface Questionnaire {
  class_name: string;
  questions: Question[];
  id_field: EntryIdField | null;
}

export interface ImportJob {
  id: string;
  filename: string;
  index_name: string | null;
  status: 'queued' | 'parsing' | 'indexing' | 'completed' | 'failed';
  total: number | null;
  processed: number;
  error: string | null;
  created_at: string;
}

export interface Source {
  id: string;
  number?: number;
  subject: string;
  sender: string | null;
  date: string | null;
  excerpt: string;
}

export type ChatEvent =
  | { type: 'start'; run_id: string; conversation_id: string }
  | { type: 'activity'; label: string; phase?: string; task_id?: string }
  | { type: 'delta'; text: string }
  | { type: 'done'; text: string; sources: Source[] }
  | { type: 'error'; message: string };

export function indexLabel(indexName: string | null) {
  return indexName ?? 'Default index';
}

function indexQuery(indexName: string | null) {
  if (indexName === null) return '';
  if (typeof indexName !== 'string' || !indexName.trim()) throw new Error('Select an available index.');
  return `?${new URLSearchParams({ index_name: indexName })}`;
}

function detailMessage(payload: unknown, fallback: string): string {
  if (typeof payload !== 'object' || payload === null || !('detail' in payload)) return fallback;
  const detail = payload.detail;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    const messages = detail.flatMap((item: { msg?: string }) => item.msg ? [item.msg] : []);
    if (messages.length > 0) return messages.join('. ');
  }
  return fallback;
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(path, options);
  const data: unknown = await response.json().catch(() => null);
  if (!response.ok) throw new Error(detailMessage(data, `Request failed (${response.status}).`));
  return data as T;
}

export const getIndexes = (signal?: AbortSignal) => request<Index[]>('/api/indexes', { signal });

export const createIndex = (name: string, questionnaire: Questionnaire) => (
  request<Index>(`/api/questionnaire${indexQuery(name)}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(questionnaire),
  })
);

export const getJobs = (signal?: AbortSignal) => request<ImportJob[]>('/api/imports', { signal });
export const retryJob = (id: string) => request<ImportJob>(`/api/imports/${encodeURIComponent(id)}/retry`, { method: 'POST' });

export function uploadArchive(
  file: File, indexName: string | null, onProgress: (percent: number) => void,
): Promise<ImportJob> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', `/api/imports${indexQuery(indexName)}`);
    xhr.responseType = 'json';
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(Math.floor(event.loaded / event.total * 100));
    };
    xhr.onerror = () => reject(new Error('The upload connection was interrupted. Try again.'));
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300 && xhr.response) {
        resolve(xhr.response as ImportJob);
        return;
      }
      reject(new Error(detailMessage(xhr.response, `Upload failed (${xhr.status}).`)));
    };
    const form = new FormData();
    form.append('file', file);
    xhr.send(form);
  });
}

function parseEvent(frame: string): ChatEvent | undefined {
  let type = '';
  const lines: string[] = [];
  for (const line of frame.split(/\r?\n/)) {
    if (line.startsWith('event:')) type = line.slice(6).trim();
    if (line.startsWith('data:')) lines.push(line.slice(5).replace(/^ /, ''));
  }
  if (!lines.length || !['start', 'activity', 'delta', 'done', 'error'].includes(type)) return;
  return { ...JSON.parse(lines.join('\n')), type } as ChatEvent;
}

export async function streamChat(
  message: string,
  indexName: string | null,
  conversationId: string | undefined,
  signal: AbortSignal,
  onEvent: (event: ChatEvent) => void,
) {
  const response = await fetch('/api/chat/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify({ message, index_name: indexName, conversation_id: conversationId }),
    signal,
  });
  if (!response.ok) {
    const detail: unknown = await response.json().catch(() => null);
    throw new Error(detailMessage(detail, `Chat request failed (${response.status}).`));
  }
  if (!response.body || !response.headers.get('content-type')?.startsWith('text/event-stream')) {
    throw new Error('The chat stream was unavailable. Try again.');
  }

  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = '';
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) throw new Error('The chat connection closed before the answer arrived. Try again.');
      buffer += value;
      const frames = buffer.split(/\r?\n\r?\n/);
      buffer = frames.pop() ?? '';
      for (const frame of frames) {
        const event = parseEvent(frame);
        if (!event) continue;
        if (event.type === 'error') throw new Error(event.message);
        onEvent(event);
        if (event.type === 'done') return;
      }
    }
  } finally {
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}

export function messageFrom(error: unknown) {
  return error instanceof Error ? error.message : 'Something went wrong. Try again.';
}
