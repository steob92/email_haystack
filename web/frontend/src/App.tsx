import { useEffect, useState } from 'react';
import {
  ChevronDown, Database, LayoutGrid, MailSearch, MessageSquare, Plus, UploadCloud,
} from 'lucide-react';
import { getIndexes, indexLabel, messageFrom } from './api';
import type { Index } from './api';
import { CreateIndex } from './CreateIndex';
import { Upload } from './Upload';
import { Chat } from './Chat';
import { Alert } from './ui';

const views = [
  { id: 'create', label: 'Create index', Icon: Plus },
  { id: 'upload', label: 'Upload files', Icon: UploadCloud },
  { id: 'chat', label: 'Chat', Icon: MessageSquare },
] as const;

type View = typeof views[number]['id'];

function currentView(): View {
  return views.find(({ id }) => location.hash === `#${id}`)?.id ?? 'create';
}

export function App() {
  const [view, setView] = useState<View>(currentView);
  const [indexes, setIndexes] = useState<Index[]>([]);
  const [selection, setSelection] = useState(() => sessionStorage.getItem('haystack.active-index') ?? '');
  const [indexError, setIndexError] = useState('');
  const [loading, setLoading] = useState(true);
  const [refresh, setRefresh] = useState(0);
  const selected = indexes.find((index) => index.collection === selection) ?? indexes[0];

  useEffect(() => {
    const change = () => setView(currentView());
    window.addEventListener('hashchange', change);
    return () => window.removeEventListener('hashchange', change);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    getIndexes(controller.signal)
      .then((result) => { setIndexes(result); setIndexError(''); })
      .catch((error: unknown) => { if (!controller.signal.aborted) setIndexError(messageFrom(error)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [refresh]);

  useEffect(() => {
    if (selected) sessionStorage.setItem('haystack.active-index', selected.collection);
  }, [selected]);

  function onCreated(index: Index) {
    setIndexes((existing) => [...existing.filter((value) => value.index_name !== index.index_name), index]);
    setSelection(index.collection);
    setIndexError('');
    setRefresh((current) => current + 1);
  }

  return (
    <div className="app-shell">
      <a href="#main-content" className="skip-link" onClick={(event) => {
        event.preventDefault();
        document.getElementById('main-content')?.focus();
      }}>Skip to content</a>
      <aside className="sidebar" aria-label="Workspace navigation">
        <a href="#create" className="brand">
          <span className="brand-icon"><MailSearch size={23} strokeWidth={2} aria-hidden="true" /></span>
          <span>Email <strong>Haystack</strong></span>
        </a>
        <nav className="nav" aria-label="Main navigation">
          {views.map(({ id, label, Icon }) => (
            <a key={id} className="nav-link" href={`#${id}`} aria-current={view === id ? 'page' : undefined}>
              <Icon size={19} strokeWidth={1.85} aria-hidden="true" />
              <span>{label}</span>
            </a>
          ))}
        </nav>
        <div className="sidebar-footer"><span className="local-dot" />Local workspace</div>
      </aside>

      <div className="app-body">
        <header className="topbar">
          <span className="topbar-label"><LayoutGrid size={17} aria-hidden="true" /> Workspace</span>
          <div className="index-control">
            <label htmlFor="active-index">Active index</label>
            <div className="select-wrap select-with-icon">
              <Database className="select-icon" size={16} aria-hidden="true" />
              <select id="active-index" value={selected?.collection ?? ''} onChange={(event) => setSelection(event.target.value)} disabled={!indexes.length}>
                {!indexes.length && <option value="">{loading ? 'Loading indexes…' : 'No index selected'}</option>}
                {indexes.map((index) => <option key={index.collection} value={index.collection}>{indexLabel(index.index_name)}</option>)}
              </select>
              <ChevronDown className="select-chevron" size={16} aria-hidden="true" />
            </div>
          </div>
        </header>
        <main id="main-content" tabIndex={-1} className="workspace">
          {indexError && (
            <div className="catalog-error">
              <Alert message={indexError} />
              <button className="button button-secondary" type="button" onClick={() => { setLoading(true); setRefresh((n) => n + 1); }}>Reload indexes</button>
            </div>
          )}
          <div hidden={view !== 'create'}><CreateIndex onCreated={onCreated} /></div>
          <div hidden={view !== 'upload'}><Upload index={selected} loading={loading} active={view === 'upload'} /></div>
          <div hidden={view !== 'chat'}><Chat key={selected?.collection ?? 'no-index'} index={selected} loading={loading} /></div>
        </main>
      </div>
    </div>
  );
}
