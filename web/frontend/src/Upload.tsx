import { useEffect, useRef, useState } from 'react';
import type { DragEvent, FormEvent } from 'react';
import { Archive, CheckCircle2, FileArchive, LoaderCircle, RotateCcw, UploadCloud, X } from 'lucide-react';
import { getJobs, indexLabel, messageFrom, retryJob, uploadArchive } from './api';
import type { ImportJob, Index } from './api';
import { Alert, IndexEmpty } from './ui';

const number = new Intl.NumberFormat();
const jobLabels: Record<ImportJob['status'], string> = {
  queued: 'Queued', parsing: 'Parsing', indexing: 'Indexing', completed: 'Completed', failed: 'Failed',
};

const dateTime = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });

function fileSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function jobSummary(job: ImportJob) {
  if (job.total === null) {
    if (job.status === 'parsing') return 'Reading the archive and counting emails.';
    if (job.status === 'queued') return 'Waiting to start.';
    return '';
  }
  if (job.total === 0 && job.status === 'completed') return 'The archive contained no indexable emails.';
  return `${number.format(job.processed)} of ${number.format(job.total)} emails processed`;
}

function Job({ job, retry, onRetry }: { job: ImportJob; retry: boolean; onRetry: () => void }) {
  const summary = jobSummary(job);
  const date = new Date(job.created_at);
  return (
    <li className="surface import-job">
      <div className="job-header">
        <span className="file-icon"><Archive size={19} aria-hidden="true" /></span>
        <div className="job-name">
          <h3>{job.filename}</h3>
          <p>{indexLabel(job.index_name)} <span aria-hidden="true">·</span> <time dateTime={job.created_at}>{dateTime.format(date)}</time></p>
        </div>
        <span className={`status status-${job.status}`}>
          {job.status === 'completed' && <CheckCircle2 size={14} aria-hidden="true" />}{jobLabels[job.status]}
        </span>
      </div>
      {job.status === 'parsing' || (job.total === null && job.status === 'queued') ? (
        <progress className="progress" aria-label={`${jobLabels[job.status]} ${job.filename}`} />
      ) : job.total !== null && job.total > 0 && (
        <progress className="progress" value={job.processed} max={job.total} aria-label={`${job.filename} indexing progress`} />
      )}
      {summary && <p className="job-summary" role="status">{summary}</p>}
      {job.status === 'failed' && (
        <div className="job-retry">
          {job.error && <p className="field-error">{job.error}</p>}
          <button className="button button-secondary" type="button" disabled={retry} onClick={onRetry}>
            <RotateCcw size={15} aria-hidden="true" />{retry ? 'Retrying…' : 'Retry import'}
          </button>
        </div>
      )}
    </li>
  );
}

export function Upload({ index, loading, active }: { index?: Index; loading: boolean; active: boolean }) {
  const [jobs, setJobs] = useState<ImportJob[]>([]);
  const [loadingJobs, setLoadingJobs] = useState(true);
  const [jobError, setJobError] = useState('');
  const [file, setFile] = useState<File>();
  const [dragging, setDragging] = useState(false);
  const [percent, setPercent] = useState<number>();
  const [uploading, setUploading] = useState(false);
  const [actionError, setActionError] = useState('');
  const [retrying, setRetrying] = useState<Set<string>>(() => new Set());
  const [revision, setRevision] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const dragDepth = useRef(0);

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    let timer: number;
    async function poll() {
      let delay = 6000;
      try {
        const current = await getJobs(controller.signal);
        if (controller.signal.aborted) return;
        setJobError('');
        setJobs(current);
        if (current.some((job) => ['queued', 'parsing', 'indexing'].includes(job.status))) delay = 1200;
      } catch (error) {
        if (!controller.signal.aborted) setJobError(messageFrom(error));
      } finally {
        if (!controller.signal.aborted) {
          setLoadingJobs(false);
          timer = window.setTimeout(poll, delay);
        }
      }
    }
    void poll();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [active, revision]);

  function chooseFiles(files: FileList | null) {
    if (!files?.length) return;
    if (files.length > 1) {
      setActionError('Choose one archive per import.');
      return;
    }
    const chosen = files[0];
    if (!chosen.name.toLowerCase().endsWith('.mbox')) {
      setActionError('Choose a file ending in .mbox.');
      return;
    }
    setFile(chosen);
    setActionError('');
  }

  function drop(event: DragEvent) {
    event.preventDefault();
    setDragging(false);
    dragDepth.current = 0;
    if (!uploading) chooseFiles(event.dataTransfer.files);
  }

  function showJob(job: ImportJob) {
    setJobs((current) => {
      const exists = current.some(({ id }) => id === job.id);
      return exists ? current.map((item) => item.id === job.id ? job : item) : [job, ...current];
    });
    setRevision((previous) => previous + 1);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!file || !index || uploading) return;
    setUploading(true);
    setPercent(undefined);
    setActionError('');
    try {
      showJob(await uploadArchive(file, index.index_name, setPercent));
      setFile(undefined);
    } catch (error) {
      setActionError(messageFrom(error));
    } finally {
      setUploading(false);
    }
  }

  async function retry(id: string) {
    setRetrying((pending) => new Set([...pending, id]));
    setActionError('');
    try {
      showJob(await retryJob(id));
    } catch (error) {
      setActionError(messageFrom(error));
    } finally {
      setRetrying((pending) => {
        const remaining = new Set(pending);
        remaining.delete(id);
        return remaining;
      });
    }
  }

  return (
    <section className="page upload-page" aria-labelledby="upload-title">
      <div className="page-heading">
        <h1 id="upload-title">Upload files</h1>
        <p>Import a mailbox archive into your selected index.</p>
      </div>
      {loading && !index ? <p className="muted" role="status">Loading indexes…</p> : index ? (
        <form className="surface upload-card" onSubmit={submit}>
          <div className="upload-heading">
            <h2>Mailbox archive</h2>
            <p>Destination <strong>{indexLabel(index.index_name)}</strong></p>
          </div>
          <div className={`drop-zone${dragging ? ' is-dragging' : ''}`}
            onDragEnter={(event) => {
              event.preventDefault();
              dragDepth.current += 1;
              if (!uploading) setDragging(true);
            }}
            onDragOver={(event) => { event.preventDefault(); event.dataTransfer.dropEffect = uploading ? 'none' : 'copy'; }}
            onDragLeave={(event) => {
              event.preventDefault();
              dragDepth.current = Math.max(0, dragDepth.current - 1);
              if (!dragDepth.current) setDragging(false);
            }} onDrop={drop}>
            <div className="empty-icon"><UploadCloud size={27} aria-hidden="true" /></div>
            <p>Drag and drop an .mbox file here</p>
            <button className="button button-secondary" type="button" disabled={uploading} onClick={() => input.current?.click()}>Browse files</button>
            <input ref={input} type="file" hidden accept=".mbox,application/mbox" onChange={(event) => {
              chooseFiles(event.currentTarget.files);
              event.currentTarget.value = '';
            }} />
          </div>
          {file && (
            <div className="selected-file">
              <span className="file-icon"><FileArchive size={18} aria-hidden="true" /></span>
              <div className="job-name"><strong>{file.name}</strong><p>{fileSize(file.size)}</p></div>
              <button type="button" className="icon-button" aria-label="Remove selected file" disabled={uploading} onClick={() => setFile(undefined)}><X size={18} aria-hidden="true" /></button>
            </div>
          )}
          {uploading && (
            <div className="upload-progress">
              <progress className="progress" max={100} value={percent} aria-label="Uploading archive" />
              <p className="job-summary" role="status">{percent === undefined ? 'Uploading…' : percent === 100 ? 'Finishing upload…' : `Uploading ${percent}%`}</p>
            </div>
          )}
          <div className="form-actions">
            <button className="button button-primary" type="submit" disabled={!file || uploading}>
              {uploading ? <LoaderCircle className="spin" size={17} aria-hidden="true" /> : <UploadCloud size={17} aria-hidden="true" />}
              {uploading ? 'Uploading…' : 'Upload and index'}
            </button>
          </div>
        </form>
      ) : <IndexEmpty>Set up a questionnaire before importing email.</IndexEmpty>}
      {actionError && <Alert message={actionError} />}
      <section className="imports" aria-labelledby="imports-title">
        <h2 id="imports-title">Recent imports</h2>
        {jobError && <div className="imports-error"><Alert message={jobError} />
          <button type="button" className="button button-secondary" onClick={() => setRevision((value) => value + 1)}>Refresh imports</button></div>}
        {loadingJobs ? <p className="muted" role="status">Loading imports…</p> : jobs.length ? (
          <ul className="job-list">
            {jobs.map((job) => <Job key={job.id} job={job} retry={retrying.has(job.id)} onRetry={() => { void retry(job.id); }} />)}
          </ul>
        ) : !jobError && <p className="surface imports-empty"><Archive size={19} aria-hidden="true" />No imports yet.</p>}
      </section>
    </section>
  );
}
