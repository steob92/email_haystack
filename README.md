# Email Haystack

Turn an `.mbox` archive into a searchable email index and ask questions with citations to matching messages. Each index has a questionnaire that tells the indexing model what to extract from each email.

## Start locally

Install Docker with Compose. In the repository root, create `.env` on first setup using the [.env.template](.env.template).

```sh
test -f .env || cp .env.template .env
```

Choose the indexing and chat providers independently in `.env`.

| Setting | What it controls |
| --- | --- |
| `INDEX_BUILDER_PROVIDER` | Defaults to `OPENAI`, which uses OpenAI Decisions. `LOCAL` supports System One or an OpenAI-compatible model with structured output. [Index builder setup](index_builder/README.md#model-configuration) |
| `CHAT_AGENT_PROVIDER` | Defaults to `LOCAL`, which needs a model URL and model ID. Choose `OPENAI` to use the shared API key. The chat model needs streaming and tool calling. [Chat agent setup](chat_agent/README.md#model-settings) |
| `OPENAI_API_KEY` | Shared credential for services using `OPENAI`. |

For a model server on the Docker host, set the corresponding Docker URL override to a full URL such as `http://host.docker.internal:8081/v1`, using your server's port and API path.

```sh
docker compose up --build
```

The published ports bind to loopback. If you change `WEB_PORT`, use the configured port in your browser. [Open Email Haystack](http://127.0.0.1:8080)

## Download Gmail with Google Takeout

1. Open Takeout and sign in to the Google account whose Gmail you want to export. [Google Takeout](https://takeout.google.com/)
2. Choose **Deselect all**, then select **Mail**. To export specific Gmail labels, open **All Mail data included** and select the labels you want.
3. Choose **Next step**. Select a one-time export, choose **Send download link via email**, and select `.zip` as the file type. Choose **Create export**.
4. When Google emails you that the export is ready, download every archive part it provides and extract each ZIP file.
5. Look in the extracted `Takeout/Mail/` folder for the `.mbox` files. Use those files in Email Haystack, one per upload.

Work or school accounts may have export restrictions set by their administrator. [Google Takeout instructions](https://support.google.com/accounts/answer/3024190?hl=en) · [What Gmail exports include](https://support.google.com/mail/answer/10016932?hl=en)

## Import and search your email

1. In **Create index**, give the index a name and add at least one questionnaire field. For example, name a **Yes / No** field `requires_reply` and ask “Does this message ask the recipient to reply?”
2. Set **Active index** to the destination. In **Upload files**, choose an extracted `.mbox` file and click **Upload and index**. Watch **Recent imports** for **Completed**.
3. Open **Chat** with the same index selected and ask a question about the imported mail. Expand the email sources below the answer to see cited subjects and excerpts.

The upload limit defaults to 25 MiB per extracted `.mbox` file. To import a larger file, set `WEB_UPLOAD_MAX_BYTES` in the root `.env` to a byte limit that fits the file and rerun `docker compose up -d web` to apply it. Another option is to export a smaller set of Gmail labels. [Import flow and troubleshooting](web/README.md#import-flow)

The indexing model receives the sender address, subject, and a compacted version of the message body. The chat model receives your question and can receive matching email text and metadata. With `OPENAI` selected for a service, that service sends its model inputs to OpenAI.

## Service documentation

| Service | Role | Default access |
| --- | --- | --- |
| [Web app and gateway](web/README.md) | Create indexes, track imports, and chat | `127.0.0.1:8080` via `WEB_PORT` |
| [Mailbox parser](mailbox_parser/README.md) | Convert `.mbox` messages to JSON | `127.0.0.1:8001` via `MAILBOX_PARSER_PORT` |
| [Index builder](index_builder/README.md) | Classify, store, and search emails | `127.0.0.1:8000` via `INDEX_BUILDER_PORT` |
| [Chat agent](chat_agent/README.md) | Stream answers and email citations | `chat-agent:8000` inside Compose, `127.0.0.1:8002` when run directly |
