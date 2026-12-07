"""Parser protocol (SPEC FR-PAR-1). Parsers run only inside the worker child."""

from __future__ import annotations

from typing import Protocol

from app.domain import ParsedDocument
from app.pipeline import JobSpec, Report


class DocumentParser(Protocol):
    name: str
    version: str

    def supports(self, spec: JobSpec) -> bool: ...

    def parse(self, spec: JobSpec, report: Report) -> ParsedDocument:
        """Raise ``PipelineError`` with a SPEC §7 code for any deterministic failure."""
        ...
