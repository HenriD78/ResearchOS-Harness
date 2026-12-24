from researchos.core.events import Stop
from researchos.core.workspace import READ_LIMIT, Workspace, digest
from researchos.evidence.pdf import require_pymupdf

from .types import FileContent


def read(workspace: Workspace, path: str, start_line=1, end_line=None, page=None, offset=0):
    path = workspace.relative(path)
    data = workspace.snapshot(path)
    if data is None:
        raise Stop("Workspace file not found.", "needs_input")

    if path.lower().endswith(".pdf"):
        if start_line != 1 or end_line is not None:
            raise Stop("Use page numbers for PDFs.", "needs_input")
        page = page or 1
        pymupdf = require_pymupdf()
        try:
            with pymupdf.open(stream=data, filetype="pdf") as document:
                if document.needs_pass or page > len(document):
                    raise Stop("PDF page unavailable.", "needs_input")
                content = document[page - 1].get_text()
                next_page = page + 1 if page < len(document) else None
        except (RuntimeError, ValueError):
            raise Stop("Cannot extract PDF text.", "insufficient") from None
        if not content.strip():
            raise Stop("PDF page has no extractable text.", "insufficient")
        start_line = end_line = None
    else:
        if page is not None:
            raise Stop("Use line ranges for text files.", "needs_input")
        try:
            lines = data.decode("utf-8").splitlines(keepends=True)
        except UnicodeDecodeError:
            raise Stop("File is not UTF-8 text.") from None
        if start_line > max(1, len(lines)):
            raise Stop("Line range is outside the file.", "needs_input")
        end_line = min(end_line or len(lines), len(lines))
        content = "".join(lines[start_line - 1:end_line])
        next_page = None

    if offset > len(content):
        raise Stop("Read offset is outside the selected content.", "needs_input")
    remaining = content[offset:].encode("utf-8")
    truncated = len(remaining) > READ_LIMIT
    text = remaining[:READ_LIMIT].decode("utf-8", errors="ignore")
    return FileContent(path=path, content=text, version=digest(data),
                       start_line=start_line, end_line=end_line, page=page,
                       truncated=truncated, next_offset=offset + len(text) if truncated else None,
                       next_page=None if truncated else next_page)
