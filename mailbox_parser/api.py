from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from typing import Annotated

from fastapi import FastAPI, File, HTTPException, UploadFile

from main import Email, parse_mbox

app = FastAPI(title="Mailbox Parser")


@app.post("/emails")
def upload_mbox(file: Annotated[UploadFile, File(description="Mbox archive")]) -> list[Email]:
    with TemporaryDirectory() as directory:
        path = Path(directory) / "upload.mbox"
        with path.open("wb") as destination:
            copyfileobj(file.file, destination)
        emails = parse_mbox(path)
        if not emails and path.stat().st_size:
            with path.open("rb") as archive:
                if not any(line.startswith(b"From ") for line in archive):
                    raise HTTPException(422, "The file contains no mbox message separators")
        return emails
