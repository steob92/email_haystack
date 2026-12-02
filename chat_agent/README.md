# Chat Agent

The Chat Agent answers questions about a selected email index and streams its progress, response text, and citations as Server-Sent Events (SSE). [Project setup](../README.md) · [Index Builder](../index_builder/README.md)

## Request flow

```mermaid
sequenceDiagram
    participant Browser
    participant Web as Web gateway
    participant Chat as Chat orchestrator
    participant Database as Database agent
    participant Index as Index Builder
    participant Editor
    Browser->>Web: POST /api/chat/stream with index and message
    Web->>Index: GET /schema to check the selected index
    Index-->>Web: Index schema
    Web->>Chat: POST /chat/stream
    Chat-->>Web: start and activity events
    Web-->>Browser: Stream events as they arrive
    opt Search the selected inbox
        Chat->>Database: Delegate retrieval
        Database->>Index: GET /schema and POST /query
        Index-->>Database: Matching emails and metadata
        Database-->>Chat: Findings with citation numbers
    end
    opt Prepare a draft
        Chat->>Editor: Draft from retrieved evidence
        Editor-->>Chat: Draft answer
    end
    Chat-->>Web: delta events and done with cited sources
    Web-->>Browser: Answer text and email citations
```

| Role or tool | Responsibility |
| --- | --- |
| Orchestrator | Carries the selected `index_name` through the turn and optionally delegates retrieval or drafting. |
| Database agent | Looks up fields and allowed questionnaire values with `get_index_schema`. It calls `search_emails` with a similarity query, a metadata filter (`where`), a document text filter (`where_document`), or a combination. Search defaults to 10 matches and accepts up to 25 per call. |
| Editor | Drafts readable answers from the evidence the orchestrator passes in. |

Python callers can pass `DatabaseContext(index_name="work-mail")` as `deps` when running `get_orchestrator(model)`. The diagnostic CLI and this Python entry point give the database agent access to CodeMode. Setting `CHAT_AGENT_ALLOW_WEB_SEARCH=true` also adds a DuckDuckGo researcher in those modes. The HTTP service uses the database tools directly and limits retrieval to the selected email index.

## Run the service

| Mode | Client address | Notes |
| --- | --- | --- |
| Docker Compose | `http://127.0.0.1:8080/api/chat/stream` | Start the stack from the repo root. The gateway reaches the chat service at `http://chat-agent:8000/chat/stream` on the Compose network. |
| Standalone | `http://127.0.0.1:8002/chat/stream` | Start the index builder as well. `INDEX_BUILDER_URL` overrides its address. The default is loopback on `INDEX_BUILDER_PORT` or port `8000`. |

From `chat_agent/`, start the standalone service with `uv` and Python 3.14 or later. Use the value of `CHAT_AGENT_PORT` for `--port` if you changed it.

```sh
uv run --locked uvicorn api:app --port 8002
```

### Model settings

Set these values in the root `.env`. Local models need streamed text responses and tool calling. When the model server runs on the Docker host, use `host.docker.internal` in the Docker override and keep the server's port and API path. [Environment template](../.env.template)

| Setting | Use |
| --- | --- |
| `CHAT_AGENT_PROVIDER` | `LOCAL` for an OpenAI-compatible server or `OPENAI` for OpenAI. Compose defaults to `LOCAL` when unset. Standalone runs default to `OPENAI`. |
| `OPENAI_API_KEY` | Shared credential for OpenAI. The agent uses `gpt-6-luna` in this mode. |
| `CHAT_AGENT_LOCAL_LLM_BASE_URL` | Local server address with port and API path, for example `http://localhost:8082/v1`. |
| `CHAT_AGENT_LOCAL_LLM_MODEL` | Model identifier served by the local endpoint. |
| `CHAT_AGENT_DOCKER_LOCAL_LLM_BASE_URL` | Optional Compose override, for example `http://host.docker.internal:8082/v1` for a host-based model. |
| `CHAT_AGENT_LOCAL_LLM_API_KEY` | Optional credential for the local endpoint. |

## Chat API

| Method and path | Returns |
| --- | --- |
| `GET /health` | JSON with `status` set to `ready` or `configuration_required`, based on whether the service constructed the agent at startup. The route skips calls to the model and index services. |
| `POST /chat/stream` | SSE stream for one turn. Through the web gateway, use `POST /api/chat/stream`. |

Choose an index from the index builder's `GET /indexes` endpoint. The request uses its exact `index_name`, or `null` for the default index.

| Request field | Value |
| --- | --- |
| `index_name` | Required. A name of 1–128 characters or `null`. |
| `message` | Required. 1–10,000 characters after trimming. |
| `conversation_id` | Optional UUID. Omit it for a new conversation. For a follow-up, send the ID from `start` and reuse the same `index_name`. |

Replace `work-mail` with an index you have populated.

```sh
curl --no-buffer --fail-with-body http://127.0.0.1:8002/chat/stream \
  -H 'Content-Type: application/json' \
  --data '{"index_name":"work-mail","message":"Who sent the receipt?"}'
```

### Stream events

Each named event carries JSON in its `data` field.

| Event | Payload | When |
| --- | --- | --- |
| `start` | `run_id`, `conversation_id` | First event. Use the conversation ID for follow-ups. |
| `activity` | `label`, `phase`, optional `task_id` | Reports `thinking`, `responding`, `tool_called`, `task_started`, `task_finished`, or `task_failed`. |
| `delta` | `text` | Incremental text chunk. |
| `done` | `text`, `sources` | Successful terminal event with the full answer and sources referenced by its numbered citations. |
| `error` | `message` | Terminal event if a run times out, fails after streaming starts, or the gateway loses the upstream connection. |

Use the full `done.text` as the final answer. A source includes `id`, citation `number`, `subject`, `sender`, `date`, and a body `excerpt` of up to 300 characters. `sender` and `date` can be `null`. The agent resolves `[1]`-style citations against up to 200 recent email sources per conversation and returns matching sources in order of first mention.

### Conversation limits and errors

| Item | Behavior |
| --- | --- |
| History | The last 12 successful turns per conversation are kept in the chat service process. A restart clears them. |
| Capacity | Up to 64 conversations. Inactive sessions expire after an hour. At capacity, opening a new session evicts the oldest inactive one. |
| Turns | One active turn per conversation, with a 240-second timeout and a 20-request model budget. |
| Cancel | Closing the response stream cancels the active turn and releases the conversation for retry. |
| HTTP `404` | Conversation ID is unknown or expired. Start a new conversation. The gateway also uses `404` for a missing named index. |
| HTTP `409` | The conversation is active or belongs to another index. The gateway also uses `409` if the default index has yet to be configured. |
| HTTP `422` | The request body failed validation. |
| HTTP `502` | The gateway could not verify the index or received an invalid upstream response. |
| HTTP `503` | The model configuration is unavailable or all conversation slots are active. The gateway also uses `503` if it cannot reach the Index Builder or Chat Agent. |

## Diagnostics and tests

From the repo root, start Jaeger and send a question through the chat orchestrator. Replace `work-mail` with a populated index or omit `--index-name` to use the default. The CLI can delegate to the database agent with CodeMode, the editor, and the web researcher when enabled.

```sh
docker compose --profile diagnostics up -d jaeger
docker compose run --build --rm \
  -e OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://jaeger:4318/v1/traces \
  chat-agent python main.py --index-name work-mail "Who sent the most recent receipt?"
```

Find traces under the service name `OTEL_SERVICE_NAME`, which defaults to `chat-agent`. For a standalone CLI run from `chat_agent/`, use `uv run --locked main.py --index-name work-mail "Who sent the most recent receipt?"` and set `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://127.0.0.1:4318/v1/traces` to export to Jaeger. [Jaeger UI](http://127.0.0.1:16686)

Run the API and CLI tests from `chat_agent/`.

```sh
uv run --locked python -m unittest discover -s tests -v
```
