import argparse
import mailbox
import re
from datetime import UTC, datetime
from email import policy
from email.errors import HeaderParseError
from email.header import decode_header
from email.headerregistry import Address, BaseHeader
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from html import unescape
from html.parser import HTMLParser
from pathlib import Path

from pydantic import BaseModel, TypeAdapter, field_validator


class Email(BaseModel):
    subject: str
    sender_name: str | None
    sender_email: str | None
    date: datetime | None
    body: str
    message_id: str | None = None

    @field_validator("date", mode="before")
    @classmethod
    def normalize_date(cls, value: str | datetime | None) -> datetime | None:
        if isinstance(value, str):
            try:
                value = parsedate_to_datetime(value)
            except (ValueError, OverflowError):
                try:
                    value = datetime.fromisoformat(value)
                except ValueError:
                    return None

        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


DEFAULT_OUTPUT = Path("emails.json")

# Some senders leave inline formatting in their text/plain alternative.
INLINE_FORMATTING = re.compile(
    r"<(strong|b|em|i|u|s|mark)>(.*?)</\1>", re.IGNORECASE | re.DOTALL
)

# Newsletter preview padding interleaves non-joiners with other invisible characters.
PREVIEW_PADDING = re.compile(
    r"(?:&zwnj;|\u200c)"
    r"(?:(?:[\s\u00ad\u034f\u200b\u200d-\u200f\ufeff]|&#(?:847|8199);)*"
    r"(?:&zwnj;|\u200c))+",
    re.IGNORECASE,
)


# Whole words that exclude an entire message from the export.
EXCLUDE_CONTENT = re.compile(r"\b(?:bmo )\b", re.IGNORECASE)


def remove_preview_padding(body: str) -> str:
    return PREVIEW_PADDING.sub(lambda match: "\n" if "\n" in match[0] else "", body)


def decode_bytes(value: bytes, charset: str | None) -> str:
    if charset and charset.lower() != "unknown-8bit":
        try:
            return value.decode(charset)
        except LookupError:
            pass
        except UnicodeDecodeError:
            try:
                return value.decode("utf-8")
            except UnicodeDecodeError:
                return value.decode(charset, errors="replace")
    return value.decode("utf-8", errors="replace")


def decode_str(header_value: str | None) -> str:
    if header_value is None:
        return ""
    # Headers from policy.default already have their encoded words decoded.
    if isinstance(header_value, BaseHeader):
        return str(header_value)
    try:
        parts = decode_header(header_value)
    except HeaderParseError:
        return header_value
    return "".join(
        decode_bytes(part, charset) if isinstance(part, bytes) else part
        for part, charset in parts
    )


class BodyHTMLParser(HTMLParser):
    blocks = {
        "address", "article", "blockquote", "div", "footer", "h1", "h2",
        "h3", "h4", "h5", "h6", "header", "hr", "li", "ol", "p", "pre",
        "section", "table", "tr", "ul",
    }
    hidden_tags = {"head", "script", "style", "template", "title"}

    def __init__(self):
        super().__init__()
        self.fragments: list[str] = []
        self.hidden: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.hidden_tags:
            self.hidden.append(tag)
        elif not self.hidden:
            if tag in self.blocks or tag == "br":
                self.fragments.append("\n")
            if tag == "li":
                self.fragments.append("- ")

    def handle_endtag(self, tag):
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
        elif tag in self.blocks:
            self.fragments.append("\n")
        elif tag in {"td", "th"}:
            self.fragments.append(" ")

    def handle_data(self, data):
        if not self.hidden:
            self.fragments.append(re.sub(r"\s+", " ", data))

    def text(self) -> str:
        return "\n".join(
            line.strip() for line in "".join(self.fragments).split("\n") if line.strip()
        )


def decode_content(part: EmailMessage) -> str:
    return decode_bytes(part.get_payload(decode=True) or b"", part.get_content_charset())


def has_excluded_content(part: EmailMessage) -> bool:
    if part.get_content_disposition() == "attachment":
        return False
    if part.get_content_maintype() == "multipart":
        return any(has_excluded_content(child) for child in part.iter_parts())
    if part.get_content_maintype() == "text":
        return EXCLUDE_CONTENT.search(decode_content(part)) is not None
    return False


def get_body(message: EmailMessage) -> str:
    part = message.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""

    body = decode_content(part)
    if part.get_content_type() == "text/plain":
        if body.strip():
            cleaned, count = INLINE_FORMATTING.subn(r"\2", body)
            return remove_preview_padding(unescape(cleaned) if count else body)
        part = message.get_body(preferencelist=("html",))
        if part is None:
            return ""
        body = decode_content(part)

    parser = BodyHTMLParser()
    parser.feed(body)
    parser.close()
    return remove_preview_padding(parser.text())


def get_sender(message: EmailMessage) -> Address | None:
    header = message["From"]
    if header is None:
        return None
    return next(iter(header.addresses), None)


def parse_mbox(input_file: Path) -> list[Email]:
    parser = BytesParser(policy=policy.default)
    mbox = mailbox.mbox(input_file, factory=parser.parse, create=False)
    try:
        emails = []
        for message in mbox:
            sender = get_sender(message)
            sender_name = (sender.display_name or None) if sender else None
            if EXCLUDE_CONTENT.search(sender_name or ""):
                continue
            if has_excluded_content(message):
                continue
            body = get_body(message)
            if EXCLUDE_CONTENT.search(body):
                continue
            message_id = str(message["Message-ID"] or "").strip() or None
            emails.append(
                Email(
                    sender_name=sender_name,
                    sender_email=sender.addr_spec if sender and sender.username else None,
                    subject=decode_str(message["Subject"]),
                    date=message["Date"],
                    body=body,
                    message_id=message_id,
                )
            )
    finally:
        mbox.close()

    return emails


def main(input_file: Path, output_file: Path = DEFAULT_OUTPUT):
    emails = parse_mbox(input_file)
    output_file.write_bytes(TypeAdapter(list[Email]).dump_json(emails, indent=4))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(
        description="Export messages from an mbox file to JSON.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    cli.add_argument("-i", "--input", type=Path, required=True, help="input mbox file")
    cli.add_argument("-o", "--output", type=Path, default=DEFAULT_OUTPUT, help="output JSON file")
    args = cli.parse_args()
    if not args.input.is_file():
        cli.error(f"input is not a file: {args.input}")
    if args.output.exists() and args.input.samefile(args.output):
        cli.error("input and output must be different files")
    try:
        main(args.input, args.output)
    except OSError as error:
        cli.exit(1, f"{cli.prog}: {error}\n")
