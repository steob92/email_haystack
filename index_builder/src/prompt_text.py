import re
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urlsplit

BLOCK_TAGS = {
    "address", "article", "blockquote", "br", "caption", "dd", "div", "dl", "dt",
    "footer", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "li", "ol",
    "p", "pre", "section", "table", "tbody", "tfoot", "thead", "tr", "ul",
}
CELL_TAGS = {"td", "th"}
HIDDEN_TAGS = {"head", "script", "style", "template", "title"}
HTML_TAGS = BLOCK_TAGS | CELL_TAGS | HIDDEN_TAGS | {
    "a", "b", "body", "center", "code", "del", "em", "font", "html", "i", "img",
    "link", "mark", "meta", "s", "small", "span", "strong", "sub", "sup", "u",
    "v:roundrect", "v:textbox", "w:anchorlock",
}
HTML_MARKUP = re.compile(
    r"<!--|<!doctype\s|</?(?:" + "|".join(sorted(HTML_TAGS)) + r")(?=[\s/>])",
    re.IGNORECASE,
)
HTML_ENTITY = re.compile(r"&(?:[a-zA-Z][a-zA-Z0-9]+|#\d+|#[xX][a-fA-F0-9]+);")
URL = re.compile(r"""<https?://[^\s<>"']+>|https?://[^\s<>"']+""", re.IGNORECASE)
DIVIDER = re.compile(r"([-=_*~])\1{5,}")
INVISIBLE_FORMATTING = str.maketrans({"\u00ad": None, "\u200b": " ", "\ufeff": None})


class VisibleEmailText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.fragments: list[str] = []
        self.hidden: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in HIDDEN_TAGS:
            self.hidden.append(tag)
        elif not self.hidden:
            if tag in BLOCK_TAGS:
                self.fragments.append("\n")
            elif tag in CELL_TAGS:
                self.fragments.append(" ")
            elif tag == "img":
                if alt := dict(attrs).get("alt"):
                    self.fragments.append(f" {alt} ")
            elif tag not in HTML_TAGS:
                # Text/plain email can mix formatting tags with <addresses> and <https://...>.
                self.fragments.append(self.get_starttag_text())

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag in HIDDEN_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
        elif tag in BLOCK_TAGS:
            self.fragments.append("\n")
        elif tag not in HTML_TAGS:
            self.fragments.append(f"</{tag}>")

    def handle_data(self, data):
        if not self.hidden:
            self.fragments.append(data)


def shorten_link(match: re.Match[str]) -> str:
    original = match[0]
    target = original[1:-1] if original.startswith("<") else original
    target = target.rstrip(".,;:!?)]}")
    if len(target) <= 120:
        return original
    try:
        url = urlsplit(target)
        host = url.hostname
    except ValueError:
        return original
    if not host:
        return original
    # Preserve the host and short path while omitting long tracking queries and redirect payloads.
    path = url.path if len(url.path) <= 64 else ""
    suffix = "" if original.startswith("<") else original[len(target):]
    return f"[link to {host}{path}]{suffix}"


def compact_email_body(body: str) -> str:
    if HTML_MARKUP.search(body):
        parser = VisibleEmailText()
        parser.feed(body)
        parser.close()
        body = "".join(parser.fragments)
    else:
        body = HTML_ENTITY.sub(lambda match: unescape(match[0]), body)
    body = URL.sub(shorten_link, body).translate(INVISIBLE_FORMATTING)
    lines = (" ".join(line.split()) for line in body.splitlines())
    return "\n".join(line for line in lines if line and not DIVIDER.fullmatch(line))
