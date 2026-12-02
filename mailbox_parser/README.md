# Mailbox parser

The mailbox parser converts one `.mbox` archive into a JSON array of email records. The web gateway calls the HTTP service during imports. The CLI writes the same array to a file. Use an extracted `.mbox` file from your Gmail export. [Download Gmail with Google Takeout](../README.md#download-gmail-with-google-takeout)

```mermaid
flowchart LR
    Archive["MBOX archive"] --> Extract["Decode MIME and extract message text"]
    Extract --> Filter{"Matches exclusion filter?"}
    Filter -->|Yes| Skip["Skip message"]
    Filter -->|No| Normalize["Normalize dates to UTC"]
    Normalize --> Output["JSON array"]
```

## Run

| Mode | Command | Default access |
| --- | --- | --- |
| Docker Compose from the repository root | `docker compose up --build mailbox-parser` | `http://127.0.0.1:8001` |
| Standalone with Python 3.14 and `uv`, from `mailbox_parser/` | `uv run --locked uvicorn api:app --port 8001` | `http://127.0.0.1:8001` |

In Compose, `MAILBOX_PARSER_PORT` sets the host port. The gateway connects inside Compose at `http://mailbox-parser:8000`. For standalone runs, set `--port` on the parser and `MAILBOX_PARSER_PORT` in the root `.env` to the same value. The standalone gateway uses `MAILBOX_PARSER_URL` if set. Parsing runs without a model. [Interactive API docs](http://127.0.0.1:8001/docs)

## Parse an archive

### HTTP API

Send one archive as multipart form data in the `file` field of `POST /emails`. This example uses a path relative to the repository root.

```sh
curl --fail-with-body --silent --show-error \
  -F 'file=@data/inbox.mbox' \
  http://127.0.0.1:8001/emails
```

| HTTP result | Meaning |
| --- | --- |
| `200` with records | The response contains the parsed messages that passed the filter. |
| `200` with `[]` | The archive was empty or contained no messages that passed the filter. |
| `422` | The multipart `file` field is missing or invalid, or the nonempty file contains no MBOX message separators. Extract a Takeout ZIP before uploading its `.mbox` file. |

The HTTP parser copies the upload to a temporary file, returns the complete JSON array, and removes the temporary copy. The web gateway enforces `WEB_UPLOAD_MAX_BYTES` (25 MiB by default) and sends parsed records to the index builder in batches. [Web gateway import flow](../web/README.md#import-flow)

### CLI

From `mailbox_parser/`, run the CLI with the paths to your archive and output file.

```sh
uv run --locked python main.py \
  --input ../data/inbox.mbox \
  --output ../data/emails.json
```

`--input` (`-i`) is required. `--output` (`-o`) defaults to `emails.json` in the current directory. Choose a separate output file in an existing directory. The CLI replaces an existing output file. If the output is `[]`, check that the input is an extracted MBOX with messages that pass the exclusion filter.

## Email record

| Field | JSON type | Behavior |
| --- | --- | --- |
| `subject` | String | Decoded subject, or an empty string when absent. |
| `sender_name` | String or `null` | Display name of the first sender in the `From` header, when available. |
| `sender_email` | String or `null` | Address of that sender, when available. |
| `message_id` | String or `null` | The `Message-ID` header with surrounding whitespace removed, when available. |
| `date` | UTC date-time string or `null` | Dates without a time zone are interpreted as UTC. Missing or unparseable dates can produce `null`. |
| `body` | String | Plain text when available and nonempty, otherwise text extracted from HTML. Defaults to an empty string when neither supplies text. |

The parser omits attachments, recipient headers, and Gmail labels. Both entry points skip messages whose sender display name, decoded text outside attachments, or extracted body matches the case-insensitive `EXCLUDE_CONTENT` rule defined in `main.py`. Check this rule when investigating missing messages. [Parser implementation](main.py)

After creating an index, submit a nonempty array to the index builder's `POST /emails` endpoint. [Index builder API](../index_builder/README.md)
