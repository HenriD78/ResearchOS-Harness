from typing import Literal

from pydantic import Field, model_validator

from researchos.contracts import Identifier, Record


class Read(Record):
    path: Identifier
    start_line: int = Field(default=1, ge=1)
    end_line: int | None = Field(default=None, ge=1)
    page: int | None = Field(default=None, ge=1)
    offset: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def check_range(self):
        if self.end_line is not None and self.end_line < self.start_line:
            raise ValueError("Invalid line range.")
        if self.page is not None and (self.start_line != 1 or self.end_line is not None):
            raise ValueError("Use either page or line ranges.")
        return self


class Write(Record):
    path: Identifier
    content: str
    overwrite: bool = False


class Edit(Record):
    path: Identifier
    old_text: str = Field(min_length=1)
    new_text: str


class FileContent(Record):
    path: Identifier
    content: str
    version: Identifier
    start_line: int | None = None
    end_line: int | None = None
    page: int | None = None
    truncated: bool = False
    next_offset: int | None = None
    next_page: int | None = None


class FileChange(Record):
    path: Identifier
    operation: Literal["created", "overwritten", "edited"]
    byte_count: int = Field(ge=0)
    version: Identifier


class MutationIntent(Record):
    before: str | None
    result: FileChange
