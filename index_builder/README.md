# Index Builder

The index builder classifies parsed emails with a questionnaire and stores the messages, answers, and embeddings in Chroma. The chat agent searches these collections for evidence. [Stack setup](../README.md) · [Chat agent](../chat_agent/README.md)

## How indexing works

```mermaid
flowchart TD
    Questionnaire["Register a questionnaire"] --> Catalog["Save the index catalog"]
    Catalog --> Select["Resolve the collection for the selected index"]
    Emails["Submit a batch of parsed emails"] --> Deduplicate["Keep the first email for each ID in the batch"]
    Deduplicate --> Classify["Classify each email with the selected questionnaire"]
    Select --> Classify
    Classify --> Store[("Chroma collection")]
    Select --> Query["Search by text or filters"]
    Store --> Query
    Query --> Results["Return matching documents and metadata"]
```

## Run the service

| Mode | Command | API address |
| --- | --- | --- |
| Compose, from the repository root | `docker compose up --build -d index-builder` | `http://127.0.0.1:8000` |
| Standalone, from `index_builder/` | `uv run --locked uvicorn api:app --port 8000` | `http://127.0.0.1:8000` |

Standalone runs require `uv` and Python 3.14. Run one index builder worker so requests share the in-memory catalog. In Compose, `INDEX_BUILDER_PORT` sets the host port. For a different standalone port, pass it to Uvicorn and set `INDEX_BUILDER_PORT` in the root `.env` so local callers use it. Compose services use `http://index-builder:8000`. [Interactive API docs](http://127.0.0.1:8000/docs)

### Model configuration

Set the following in the root `.env`. The configured provider receives the questionnaire's answer schema, sender email address, subject, and a compacted message body. Compaction extracts readable text from HTML, normalizes whitespace, and shortens long URLs. Chroma stores the original subject and body and generates embeddings locally. [.env template](../.env.template)

| Backend | Required settings |
| --- | --- |
| OpenAI Decisions | `INDEX_BUILDER_PROVIDER=OPENAI` and `OPENAI_API_KEY`. The service requests `gpt-6-luna`. |
| OpenAI-compatible local server | `INDEX_BUILDER_PROVIDER=LOCAL`, `INDEX_BUILDER_LOCAL_LLM_BASE_URL`, and `INDEX_BUILDER_LOCAL_LLM_MODEL`. Use a server and model that support structured JSON output. Set `INDEX_BUILDER_LOCAL_LLM_API_KEY` if required. |
| System One | `INDEX_BUILDER_PROVIDER=LOCAL`, `INDEX_BUILDER_SYSTEM_ONE_BASE_URL`, and `INDEX_BUILDER_SYSTEM_ONE_MODEL`. Leave the OpenAI-compatible local URL blank so the service selects System One. Set `INDEX_BUILDER_SYSTEM_ONE_API_KEY` if required. |

Include the port and any API path in the base URL, such as `http://localhost:8081/v1`. If Compose needs a different address for a host-based server, set `INDEX_BUILDER_DOCKER_LOCAL_LLM_BASE_URL` or `INDEX_BUILDER_DOCKER_SYSTEM_ONE_BASE_URL`. Use an address the container can reach, such as `http://host.docker.internal:8081/v1`.

Use the exact model ID exposed by that endpoint. If ingestion returns `502` with a model-not-found error, compare the configured ID with the target server's model list and check the provider URL. For OpenAI-compatible local servers, the model list is usually at `/v1/models`. Apply the updated settings to the running service and retry the import.

### Storage

| Data | Compose | Standalone |
| --- | --- | --- |
| Index catalog | `/state/questionnaire.json` in the `index_state` volume | `index_builder/questionnaire.json`. Override with `INDEX_BUILDER_QUESTIONNAIRE_PATH`. |
| Chroma collections | `chroma:8000` with the `chroma_data` volume | `index_builder/db/` by default. Override the path with `INDEX_BUILDER_CHROMA_PATH`. |
| Downloaded embedding model | `embedding_cache` volume | `~/.cache/chroma/onnx_models/` |

Set `INDEX_BUILDER_CHROMA_HOST` and `INDEX_BUILDER_CHROMA_PORT` to connect to an external Chroma server. With no Chroma host configured, standalone runs use an embedded database. To preserve existing indexes, keep the catalog and its corresponding Chroma collections together. A fresh Compose deployment uses its own volumes.

## HTTP API

| Method and path | What it does |
| --- | --- |
| `POST /questionnaire` | Saves a questionnaire and returns its collection name. |
| `GET /indexes` | Lists index names and collection names. The default index, when configured, has `index_name: null`. |
| `POST /emails` | Classifies and stores a nonempty JSON array of parsed emails. Returns `indexed` and `ids`. |
| `POST /query` | Returns Chroma results for a similarity search, filters, or both. |
| `GET /schema` | Describes document and metadata fields, including questionnaire choices and score levels. |

Pass `index_name` as a query parameter to select a named index on questionnaire, ingestion, query, and schema requests. The API accepts names of 1 to 128 characters with no leading or trailing whitespace. Omit `index_name` to select the default index. Ingestion, query, and schema requests return `404` for an unregistered name. With no default questionnaire, default ingestion and query requests return `409`, and `/schema` returns the built-in fields with `collection: null`.

Submitting the same questionnaire to the same name is safe to repeat. A different questionnaire for an existing name returns `409`, so use a new name for a revised questionnaire. The default index selects the collection for its current questionnaire. Submitting an earlier default questionnaire again selects its earlier collection.

### Register a questionnaire

Supply a `class_name` for the generated answer model and a `questions` array. Each question requires an `id`, a `kind`, and nonblank `text`. IDs must be unique Python identifiers. Email metadata names such as `subject` and `timestamp`, Pydantic `BaseModel` attribute names, and names beginning with `_` are reserved. With `id_field: "message_id"`, `message_id` is also reserved. A questionnaire cannot contain both `priority` and its generated confidence field `priority_confidence` as question IDs.

Set `id_field` to `message_id` for the email's Message-ID header or `subject` for its subject. Distinct messages with the same subject share one record when you choose `subject`. Omitting `id_field`, setting it to `null`, or importing an email with a blank value uses the generated ID. The schema endpoint reports the selected source under `id.field`.

| `kind` | Additional field | Stored answer |
| --- | --- | --- |
| `noul` | None | Boolean |
| `choice` | Nonempty `choices` array | String from the supplied choices |
| `score` | Nonempty ordered `levels` array | Zero-based integer pointing to the selected level |

```sh
curl --fail-with-body 'http://127.0.0.1:8000/questionnaire?index_name=demo-mail' \
  -H 'Content-Type: application/json' --data-binary @- <<'JSON'
{
  "class_name": "EmailQuestions",
  "id_field": "message_id",
  "questions": [
    {"id": "has_invoice", "kind": "noul", "text": "Does this email mention an invoice?"},
    {"id": "team", "kind": "choice", "text": "Which team should handle this?", "choices": ["Finance", "Operations"]},
    {"id": "priority", "kind": "score", "text": "How soon should someone respond?", "levels": ["Routine", "Soon", "Urgent"]}
  ]
}
JSON
```

### Index a batch

The mailbox parser emits the JSON array accepted by `/emails`. Each email requires `subject` and `body` strings. The optional fields are `sender_name`, `sender_email`, `message_id`, and `date`. A date string must include a timezone offset or `Z`. You can submit a parsed array with `--data-binary @emails.json`. [Mailbox parser](../mailbox_parser/README.md)

If a model server reports a supported physical batch size error, the index builder retries classification with shorter excerpts from the start of the email. If the questionnaire and headers still exceed the limit, ingestion returns `502`. Increase the server's physical batch size and retry. The index stores the full message when classification succeeds.

```sh
curl --fail-with-body 'http://127.0.0.1:8000/emails?index_name=demo-mail' \
  -H 'Content-Type: application/json' --data-binary @- <<'JSON'
[
  {
    "subject": "Invoice 1042",
    "message_id": "<invoice-1042@example.com>",
    "sender_email": "alex@example.com",
    "date": "2026-01-15T14:30:00Z",
    "body": "Please review the January invoice by Friday."
  }
]
JSON
```

| Item | Stored or returned value |
| --- | --- |
| Document | `{subject}: {body}`, embedded by Chroma. The embedding model may download on first use. |
| Metadata | Original email fields, Unix timestamp in seconds when a date is present, questionnaire answers, and optional `<question_id>_confidence` values between `0` and `1`. |
| Document ID | The selected field's trimmed value when present. A generated ID is the SHA-256 of the UTC timestamp, sender email, and subject, with missing dates and sender addresses encoded as JSON `null`. |
| Duplicate ID | The first occurrence in a request is used. Subsequent requests classify the message again. Chroma keeps an existing document by default. Add `upsert=true` to replace it. |
| Ingestion count | `indexed` counts unique IDs in the submitted batch, including IDs already in the collection. |

The service classifies the entire request before writing to Chroma. Writes are split at Chroma's batch limit, so an error during a later write can leave earlier chunks stored. Retrying the request with the default `upsert=false` keeps records already written.

### Search the collection

```sh
curl --fail-with-body 'http://127.0.0.1:8000/query?index_name=demo-mail' \
  -H 'Content-Type: application/json' --data-binary @- <<'JSON'
{
  "query_texts": ["January invoice"],
  "n_results": 5,
  "where": {"sender_email": "alex@example.com"}
}
JSON
```

| Field | Behavior |
| --- | --- |
| `query_texts` | Ranks matches by similarity to one or more search strings. Omit it for a filter-only lookup. |
| `where` | Filters metadata such as sender address, Unix timestamp, and questionnaire answers. |
| `where_document` | Filters the indexed document text. |
| `n_results` | Limits the results per search string or per filter-only lookup. Defaults to `10`. |

Supply search text or at least one filter. The response includes parallel `ids`, `documents`, and `metadatas` arrays. With `query_texts`, they contain a group for each search string in request order, and `distances` gives the distance for each match. Filter-only lookups return flat arrays. Call `/schema` on the same index to discover the metadata keys and types, including the integer for each score level. [Chroma metadata filters](https://docs.trychroma.com/docs/querying-collections/metadata-filtering)

## Run the API tests

From `index_builder/`, run the unit tests with mocked Chroma and model clients. They cover questionnaire compatibility, ID selection, and classification failures without credentials or mailbox data.

```sh
uv run --locked python -m unittest discover -s tests
```

Run `uv run --locked python test_chromadb.py` to check a Chroma write and query using synthetic data in memory. The check runs locally with a supplied embedding vector.

Run `uv run --locked python main.py` to exercise the configured model with synthetic inputs. To classify a parsed mailbox export, pass its path with `--input`. The script sends the email text to the configured model and writes a copy with the original text only when you supply `--output`.
