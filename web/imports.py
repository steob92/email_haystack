import asyncio
import json
import logging
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import httpx
from fastapi import HTTPException, UploadFile

logger = logging.getLogger(__name__)


class ImportFailure(Exception):
    pass


class Imports:
    def __init__(
        self, directory: Path, parser_url: str, index_url: str,
        max_bytes: int, batch_size: int,
    ):
        self.directory = directory
        self.parser_url = parser_url
        self.index_url = index_url
        self.max_bytes = max_bytes
        self.batch_size = batch_size
        self.ready = asyncio.Event()

    def connect(self):
        connection = sqlite3.connect(self.directory / 'imports.sqlite3', isolation_level=None)
        connection.row_factory = sqlite3.Row
        return closing(connection)

    def initialize(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute('''
                CREATE TABLE IF NOT EXISTS imports (
                    id TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    index_name TEXT,
                    status TEXT NOT NULL,
                    total INTEGER,
                    processed INTEGER NOT NULL DEFAULT 0,
                    position INTEGER NOT NULL DEFAULT 0,
                    error TEXT,
                    created_at TEXT NOT NULL
                )
            ''')
            db.execute("UPDATE imports SET status = 'queued' WHERE status IN ('parsing', 'indexing')")

    @staticmethod
    def public_job(job):
        return {key: job[key] for key in job.keys() if key != 'position'}

    def list_jobs(self):
        with self.connect() as db:
            return [self.public_job(row) for row in db.execute(
                'SELECT * FROM imports ORDER BY created_at DESC LIMIT 50'
            )]

    def get_job(self, job_id: str):
        with self.connect() as db:
            job = db.execute('SELECT * FROM imports WHERE id = ?', (job_id,)).fetchone()
        if job is None:
            raise HTTPException(404, 'Import not found.')
        return self.public_job(job)

    async def submit(self, file: UploadFile, index_name: str | None):
        filename = Path(file.filename or '').name
        if not filename.lower().endswith('.mbox'):
            raise HTTPException(422, 'Choose an .mbox archive.')
        if file.size is not None and file.size > self.max_bytes:
            raise HTTPException(413, 'The archive exceeds the upload size limit.')
        job_id = uuid4().hex
        archive = self.directory / f'{job_id}.mbox'
        try:
            with archive.open('xb') as destination:
                remaining = self.max_bytes
                while chunk := await file.read(256 * 1024):
                    remaining -= len(chunk)
                    if remaining < 0:
                        raise HTTPException(413, 'The archive exceeds the upload size limit.')
                    await asyncio.to_thread(destination.write, chunk)
            with self.connect() as db:
                db.execute('''
                    INSERT INTO imports (id, filename, index_name, status, created_at)
                    VALUES (?, ?, ?, 'queued', ?)
                ''', (job_id, filename, index_name, datetime.now(timezone.utc).isoformat()))
        except BaseException:
            archive.unlink(missing_ok=True)
            raise
        self.ready.set()
        return self.get_job(job_id)

    def retry(self, job_id: str):
        self.get_job(job_id)
        with self.connect() as db:
            result = db.execute(
                "UPDATE imports SET status = 'queued', error = NULL WHERE id = ? AND status = 'failed'",
                (job_id,),
            )
        if not result.rowcount:
            raise HTTPException(409, 'Only failed imports can be retried.')
        self.ready.set()
        return self.get_job(job_id)

    async def work(self, client: httpx.AsyncClient):
        while True:
            self.ready.clear()
            with self.connect() as db:
                job = db.execute("""
                    SELECT * FROM imports WHERE status = 'queued' ORDER BY created_at LIMIT 1
                """).fetchone()
            if job is None:
                await self.ready.wait()
                continue
            try:
                await self.process(job, client)
            except Exception as exc:
                if not isinstance(exc, ImportFailure):
                    logger.error('Import %s failed (%s)', job['id'], type(exc).__name__)
                message = str(exc) if isinstance(exc, ImportFailure) else 'Import interrupted. Retry to resume.'
                with self.connect() as db:
                    db.execute("UPDATE imports SET status = 'failed', error = ? WHERE id = ?", (message, job['id']))

    async def process(self, job, client: httpx.AsyncClient):
        job_id = job['id']
        archive = self.directory / f'{job_id}.mbox'
        staged = self.directory / f'{job_id}.jsonl'
        total = job['total']
        if total is None:
            with self.connect() as db:
                db.execute("UPDATE imports SET status = 'parsing' WHERE id = ?", (job_id,))
            with archive.open('rb') as original:
                try:
                    parsed = await client.post(
                        f'{self.parser_url}/emails', files={'file': (job['filename'], original)}
                    )
                except httpx.RequestError as exc:
                    raise ImportFailure('The mailbox parser could not be reached. Retry the import.') from exc
            if parsed.status_code == 422:
                raise ImportFailure('This file could not be read as an mbox archive.')
            if not parsed.is_success:
                raise ImportFailure('The mailbox parser failed. Retry the import.')
            total = await asyncio.to_thread(self.stage, parsed, staged)
            with self.connect() as db:
                db.execute('UPDATE imports SET total = ? WHERE id = ?', (total, job_id))

        processed, position = job['processed'], job['position']
        with self.connect() as db:
            db.execute("UPDATE imports SET status = 'indexing' WHERE id = ?", (job_id,))
        params = {'index_name': job['index_name']} if job['index_name'] is not None else {}
        with staged.open('rb') as emails:
            emails.seek(position)
            while processed < total:
                batch = await asyncio.to_thread(self.read_batch, emails, min(self.batch_size, total - processed))
                try:
                    indexed = await client.post(f'{self.index_url}/emails', params=params, json=batch)
                except httpx.RequestError as exc:
                    raise ImportFailure('The index builder did not respond. Retry to resume this batch.') from exc
                if indexed.status_code == 404:
                    raise ImportFailure('The selected index no longer exists. Upload the archive to an available index.')
                if indexed.status_code == 502:
                    try:
                        payload = indexed.json()
                    except ValueError:
                        payload = None
                    if isinstance(payload, dict) and isinstance(payload.get('detail'), str) and payload['detail']:
                        raise ImportFailure(payload['detail'])
                if not indexed.is_success:
                    raise ImportFailure('The index builder rejected this batch. Retry after checking the index service.')
                processed += len(batch)
                with self.connect() as db:
                    db.execute('UPDATE imports SET processed = ?, position = ? WHERE id = ?', (
                        processed, emails.tell(), job_id,
                    ))
        with self.connect() as db:
            db.execute("UPDATE imports SET status = 'completed' WHERE id = ?", (job_id,))
        for temporary in (archive, staged):
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                logger.warning('Could not remove completed import file for %s', job_id)

    @staticmethod
    def stage(response: httpx.Response, path: Path):
        try:
            records = response.json()
        except ValueError as exc:
            raise ImportFailure('The mailbox parser returned an unexpected response.') from exc
        if not isinstance(records, list):
            raise ImportFailure('The mailbox parser returned an unexpected response.')
        pending = path.with_suffix('.tmp')
        try:
            with pending.open('w', encoding='utf-8') as output:
                for record in records:
                    output.write(json.dumps(record, ensure_ascii=False) + '\n')
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)
        return len(records)

    @staticmethod
    def read_batch(emails, count: int):
        return [json.loads(emails.readline()) for _ in range(count)]
