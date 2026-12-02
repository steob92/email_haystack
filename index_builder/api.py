import hashlib
import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from typing import Annotated, Any

import chromadb
from chromadb.errors import InvalidArgumentError
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query as QueryParam
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from pydantic_ai.exceptions import ModelHTTPError, ModelNotFoundError

from src.agent import DecisionInputTooLarge, classify_email, initialize_agent
from src.models import EntryIdField, Questionaire

ROOT = Path(__file__).resolve().parent
logger = logging.getLogger(__name__)


class Email(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject: str
    sender_name: str | None = None
    sender_email: str | None = None
    date: AwareDatetime | None = None
    body: str
    message_id: str | None = None

    def document_id(self, id_field: EntryIdField | None = None) -> str:
        if id_field is not None and (value := getattr(self, id_field)) and value.strip():
            return value.strip()
        timestamp = self.date.astimezone(timezone.utc).isoformat() if self.date else None
        identity = json.dumps([timestamp, self.sender_email, self.subject])
        return hashlib.sha256(identity.encode("utf-8")).hexdigest()


class Questionnaire(Questionaire):
    @model_validator(mode="after")
    def validate_fields(self):
        reserved = {*Email.model_fields, "timestamp", *dir(BaseModel)}
        if self.id_field != "message_id":
            # Older questionnaires could use this name for a classification answer.
            reserved.remove("message_id")
        used = set()
        for question in self.questions:
            name = question.id
            if not name.isidentifier() or name.startswith("_") or name in reserved:
                raise ValueError(f"Invalid or reserved question ID: {name}")
            if name in used:
                raise ValueError(f"Duplicate question ID: {name}")
            used.add(name)
        for name in used:
            if f"{name}_confidence" in used:
                raise ValueError(f"Question ID conflicts with a confidence field: {name}_confidence")
        return self


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query_texts: list[Annotated[str, Field(min_length=1)]] | None = Field(default=None, min_length=1)
    n_results: int = Field(default=10, ge=1)
    where: dict[str, Any] | None = None
    where_document: dict[str, Any] | None = None

    @model_validator(mode="after")
    def require_query_or_filter(self):
        if self.query_texts is None and not (self.where or self.where_document):
            raise ValueError("Supply query_texts or a filter")
        return self


IndexName = Annotated[str | None, QueryParam(min_length=1, max_length=128, pattern=r"^\S(.*\S)?$")]


class IndexCatalog(BaseModel):
    default: Questionnaire | None = None
    indexes: dict[str, Questionnaire] = Field(default_factory=dict)


def create_app(
    questionnaire_path: Path | None = None,
    db_path: Path | None = None,
) -> FastAPI:
    lock = Lock()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        load_dotenv(ROOT.parent / ".env")
        path = questionnaire_path or Path(
            os.environ.get("INDEX_BUILDER_QUESTIONNAIRE_PATH") or ROOT / "questionnaire.json"
        )
        storage = db_path or Path(os.environ.get("INDEX_BUILDER_CHROMA_PATH") or ROOT / "db")
        app.state.questionnaire_path = path
        data = json.loads(path.read_bytes()) if path.exists() else {}
        app.state.catalog = (
            IndexCatalog(default=Questionnaire.model_validate(data))
            if "questions" in data else IndexCatalog.model_validate(data)
        )
        chroma_host = os.environ.get("INDEX_BUILDER_CHROMA_HOST")
        if db_path is None and chroma_host:
            app.state.client = chromadb.HttpClient(
                host=chroma_host, port=int(os.environ.get("INDEX_BUILDER_CHROMA_PORT") or "8000")
            )
        else:
            app.state.client = chromadb.PersistentClient(path=str(storage))
        yield

    app = FastAPI(title="Email Index Builder", lifespan=lifespan)

    def select_questionnaire(index_name: str | None) -> Questionnaire | None:
        catalog = app.state.catalog
        if index_name is None:
            return catalog.default
        if index_name not in catalog.indexes:
            raise HTTPException(404, f"Unknown index: {index_name}")
        return catalog.indexes[index_name]

    def active_questionnaire(index_name: str | None) -> Questionnaire:
        if (questionnaire := select_questionnaire(index_name)) is None:
            raise HTTPException(409, "Upload a questionnaire first")
        return questionnaire

    def collection_name(questionnaire: Questionnaire, index_name: str | None) -> str:
        # Preserve collection names created before ID fields were configurable.
        spec = questionnaire.model_dump_json(exclude_none=True)
        if index_name is not None:
            spec = json.dumps([index_name, spec])
        version = hashlib.sha256(spec.encode()).hexdigest()
        return f"emails-{version}"

    def collection(questionnaire: Questionnaire, index_name: str | None):
        return app.state.client.get_or_create_collection(
            name=collection_name(questionnaire, index_name)
        )

    @app.post("/questionnaire")
    def save_questionnaire(questionnaire: Questionnaire, index_name: IndexName = None):
        path = app.state.questionnaire_path
        with lock:
            catalog = app.state.catalog.model_copy(deep=True)
            if index_name is None:
                catalog.default = questionnaire
            else:
                previous = catalog.indexes.get(index_name)
                if previous is not None and previous != questionnaire:
                    raise HTTPException(409, f"Index already has a different questionnaire: {index_name}")
                catalog.indexes[index_name] = questionnaire
            path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=path.parent, delete=False) as pending:
                temporary_path = Path(pending.name)
                try:
                    pending.write(catalog.model_dump_json(indent=2).encode())
                    pending.close()
                    temporary_path.replace(path)
                finally:
                    temporary_path.unlink(missing_ok=True)
            app.state.catalog = catalog
        response = {
            "questionnaire": questionnaire,
            "collection": collection_name(questionnaire, index_name),
        }
        if index_name is not None:
            response["index_name"] = index_name
        return response

    @app.get("/indexes")
    def list_indexes():
        catalog = app.state.catalog
        indexes = [
            {"index_name": name, "collection": collection_name(questionnaire, name)}
            for name, questionnaire in sorted(catalog.indexes.items())
        ]
        if catalog.default is not None:
            indexes.insert(0, {
                "index_name": None,
                "collection": collection_name(catalog.default, None),
            })
        return indexes

    @app.post("/emails")
    def index_emails(
        emails: Annotated[list[Email], Field(min_length=1)],
        upsert: bool = False,
        index_name: IndexName = None,
    ):
        questionnaire = active_questionnaire(index_name)
        records = {}
        try:
            agent = initialize_agent(questionnaire)
            for email in emails:
                email_id = email.document_id(questionnaire.id_field)
                if email_id in records:
                    continue
                metadata = email.model_dump(mode="json", exclude_none=True)
                if email.date is not None:
                    metadata["timestamp"] = email.date.astimezone(timezone.utc).timestamp()
                result = classify_email(agent, email.sender_email, email.subject, email.body)
                answers = result.output.model_dump()
                details = result.response.provider_details or {}
                confidence = details.get("confidence")
                if isinstance(confidence, dict):
                    metadata.update({
                        f"{key}_confidence": value
                        for key, value in confidence.items()
                        if key in answers and type(value) in (float, int) and 0 <= value <= 1
                    })
                metadata.update(answers)
                records[email_id] = (f"{email.subject}: {email.body}", metadata)
        except ModelNotFoundError as exc:
            logger.error("Classification provider could not find model %r", exc.model_name)
            raise HTTPException(502, (
                f"The classification provider could not find model {exc.model_name!r}. "
                "Check the index builder's model ID and provider URL, then retry the import."
            )) from exc
        except DecisionInputTooLarge as exc:
            logger.error("Classification input exceeded the model server's batch limit with an empty email body")
            raise HTTPException(502, (
                "The decision model's batch limit is too small for the questionnaire and email headers. "
                "Increase the model server's physical batch size, then retry the import."
            )) from exc
        except ModelHTTPError as exc:
            logger.error("Classification provider returned HTTP %s (%s)", exc.status_code, type(exc).__name__)
            raise HTTPException(502, (
                f"The classification provider returned HTTP {exc.status_code}. "
                "Check the model server, then retry the import."
            )) from exc
        except Exception as exc:
            logger.error("Email classification failed (%s)", type(exc).__name__)
            raise HTTPException(502, "Decision model failed to classify the batch") from exc

        indexed = collection(questionnaire, index_name)
        write = indexed.upsert if upsert else indexed.add
        batch_size = app.state.client.get_max_batch_size()
        ids = list(records)
        for start in range(0, len(ids), batch_size):
            batch = ids[start:start + batch_size]
            write(
                ids=batch,
                documents=[records[key][0] for key in batch],
                metadatas=[records[key][1] for key in batch],
            )
        return {"indexed": len(ids), "ids": ids}

    @app.post("/query")
    def query_database(query: Query, index_name: IndexName = None):
        indexed = collection(active_questionnaire(index_name), index_name)
        filters = {"where": query.where, "where_document": query.where_document}
        try:
            if query.query_texts is None:
                return indexed.get(limit=query.n_results, **filters)
            return indexed.query(
                query_texts=query.query_texts, n_results=query.n_results, **filters
            )
        except (ValueError, InvalidArgumentError) as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/schema")
    def database_schema(index_name: IndexName = None):
        questionnaire = select_questionnaire(index_name)
        metadata = {
            "subject": {"type": "string"},
            "body": {"type": "string"},
            "sender_name": {"type": "string", "optional": True},
            "sender_email": {"type": "string", "optional": True},
            "message_id": {"type": "string", "optional": True},
            "date": {"type": "string", "format": "date-time", "optional": True},
            "timestamp": {"type": "number", "unit": "unix_seconds", "optional": True},
        }
        if questionnaire is not None:
            for question in questionnaire.questions:
                field = {"description": question.text}
                match question.kind:
                    case "noul":
                        field["type"] = "boolean"
                    case "choice":
                        field.update(type="string", enum=question.choices)
                    case "score":
                        field.update(
                            type="integer",
                            levels=dict(enumerate(question.levels)),
                        )
                metadata[question.id] = field
                metadata[f"{question.id}_confidence"] = {
                    "type": "number", "minimum": 0, "maximum": 1, "optional": True
                }
        return {
            "collection": collection_name(questionnaire, index_name) if questionnaire is not None else None,
            "id": {"type": "string", "field": questionnaire.id_field if questionnaire is not None else None},
            "document": {"type": "string", "format": "{subject}: {body}"},
            "metadata": metadata,
        }

    return app


app = create_app()
