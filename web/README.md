# Web app and gateway

The React interface handles index setup, archive uploads, and chat. The FastAPI gateway serves the built frontend, coordinates imports, and forwards chat events to the browser.

## User workflow

| Screen | Action | Result |
| --- | --- | --- |
| **Create index** | Name the index, choose an **Entry ID field**, and add Yes / No, Score, or Choice questions. Enter score levels from lowest to highest. | The index builder saves the questionnaire. Answers become searchable fields, and the new index becomes active. |
| **Upload files** | Choose an **Active index**, add one extracted `.mbox` file, and select **Upload and index**. | **Recent imports** shows when the worker is parsing, indexing, or finished. |
| **Chat** | Ask a question about the active index. Expand the email sources list under an answer to see citations and excerpts. | The interface displays streamed answer text and activity. Selecting another index or **New chat** starts a new conversation. |

**Generated ID** derives an entry ID from the message date, sender email address, and subject. **Email Message-ID** and **Subject** use the selected field when populated and fall back to a generated ID when it is missing or blank. Emails with the same ID share one entry, so **Subject** groups messages that have identical subjects. [Index builder](../index_builder/README.md)

For Gmail, extract the downloaded Takeout archive and upload the `.mbox` file inside it. The default limit is 25 MiB per file. For a larger mailbox, increase `WEB_UPLOAD_MAX_BYTES` in the root `.env`. Apply the change with `docker compose up -d web`, or restart the gateway process if you run it directly. [Download Gmail with Google Takeout](../README.md#download-gmail-with-google-takeout)

```mermaid
flowchart LR
    Browser["React frontend"] --> Gateway["FastAPI gateway"]
    Gateway -->|"Register or list indexes"| Index["Index builder"]
    Gateway -->|"Queue an archive"| Worker["Import worker"]
    Worker -->|"Parse mbox"| Parser["Mailbox parser"]
    Worker -->|"Index email batches"| Index
    Gateway -->|"Relay the chat stream"| Chat["Chat agent"]
    Chat -->|"Search the active index"| Index
```

## Import flow

```mermaid
stateDiagram-v2
    [*] --> Queued
    Queued --> Parsing: New archive
    Queued --> Indexing: Parsed records saved
    Parsing --> Indexing: Parser returns records
    Parsing --> Failed: Parser error
    Indexing --> Indexing: Save checkpoint after batch
    Indexing --> Failed: Index request fails
    Indexing --> Completed: All records processed
    Failed --> Queued: Retry import
    Completed --> [*]
```

The gateway verifies the index and saves the upload before returning a job ID. The worker handles one job at a time in submission order. The parser returns one JSON array, which the worker stages as JSON Lines. Progress advances after the index builder acknowledges a batch. `processed` counts all records in acknowledged batches, including duplicates that produce no new indexed documents. An interrupted request can replay the last unacknowledged batch. The index builder uses the same entry IDs on retry.

| Situation | Behavior |
| --- | --- |
| Page refresh | The browser can reload recent jobs and their progress. |
| Gateway restarts | Jobs left in `parsing` or `indexing` return to the queue. The worker resumes from the latest saved checkpoint when parsed data is available. |
| Parsing fails | The job becomes `failed`. **Retry import** runs the parser again. |
| Batch fails | The job becomes `failed`. **Retry import** resumes at the first unacknowledged batch. |
| Import completes | The job record is retained and the worker attempts to remove the staged archive and JSON Lines file. |

Job records are stored in `imports.sqlite3`. The `import_state` volume holds the database and working files in Compose. Standalone runs use `web/state/` by default. Failed jobs retain the working files needed for retry.

## Gateway API

| Method and route | Purpose |
| --- | --- |
| `GET /api/indexes` | List registered indexes. |
| `POST /api/questionnaire` | Create a named index. Supply `index_name` as a query parameter and send the questionnaire as JSON. |
| `POST /api/imports` | Accept one archive as multipart `file`. Supply `index_name` as a query parameter, or omit it for a configured default index. Returns `202` and the job record, `413` if the file is too large, or `422` if the filename has the wrong extension. |
| `GET /api/imports` | List up to 50 recent import jobs across indexes. |
| `GET /api/imports/{job_id}` | Read an import job by ID. `total` is `null` until parsing finishes. |
| `POST /api/imports/{job_id}/retry` | Requeue a failed job. Returns `202` on acceptance or `409` if the job is in another state. |
| `POST /api/chat/stream` | Stream a chat turn as SSE. The JSON body includes `index_name` and `message`, with an optional `conversation_id`. |
| `GET /api/health` | Check that the gateway responds. Returns `204`. |

The gateway serves the built frontend and API from the same origin. **Stop response** closes the chat stream. Reloading the page clears the conversation transcript. [Mailbox parser](../mailbox_parser/README.md) · [Index builder](../index_builder/README.md) · [Chat protocol](../chat_agent/README.md#chat-api)

## Configuration

Use these settings in the root `.env`. [Environment template](../.env.template)

| Variable | Default | Purpose |
| --- | --- | --- |
| `WEB_PORT` | `8080` | Compose host port and default Vite API proxy port. |
| `WEB_UPLOAD_MAX_BYTES` | `26214400` bytes | Maximum archive size of 25 MiB. |
| `WEB_IMPORT_BATCH_SIZE` | `10` | Records sent to the index builder per request. |
| `WEB_IMPORT_STATE_DIR` | `web/state/` for standalone runs | Local job database and working files. Compose uses `/state`. |
| `INDEX_BUILDER_URL`, `MAILBOX_PARSER_URL`, `CHAT_AGENT_URL` | Loopback on the configured service ports in standalone mode | Override upstream URLs for standalone runs. Compose uses its internal service URLs. |
| `WEB_DEV_API_URL` | `http://127.0.0.1` on `WEB_PORT` | Override the Vite development proxy target. |

## Run and develop

For the Compose stack, follow the instructions in the [repository quick start](../README.md#start-locally). To run the gateway directly, start the upstream services and run this from `web/` with `uv` and Python 3.14, matching the container runtime. Match `--port` to `WEB_PORT` if you changed it.

```sh
uv run --python 3.14 --no-project --with-requirements requirements.txt uvicorn api:app --port 8080
```

From `web/frontend/`, use Node.js 20.19+ on the 20.x line or 22.12+ to install dependencies and run the Vite development server. Open the URL Vite prints. It proxies `/api` to the gateway.

```sh
npm ci
npm run dev
```

Run `npm run build` from `web/frontend/` to compile and type-check the frontend. Start or restart the gateway after the build to serve `frontend/dist` directly. Run the gateway tests from `web/`.

```sh
uv run --python 3.14 --no-project --with-requirements requirements.txt python -m unittest discover -s tests -v
```
