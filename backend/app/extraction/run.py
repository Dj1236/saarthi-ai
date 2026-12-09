"""Child-process entry point of an extraction job (SPEC FR-JOB-2; docs/M4-PLAN.md §5.3).

The parent loads the run's blocks and the stored schema into an ``ExtractionSpec``. The
child compiles the schema and runs every user pattern here, under the same timeout and
``RLIMIT_AS`` as a processing job (SECURITY T12), and never touches the database.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from app.config import Limits
from app.extraction.engine import SourceBlock, extract_rule_based
from app.extraction.schema import SchemaDefinition
from app.pipeline import PipelineError, Report


@dataclass(frozen=True)
class ExtractionSpec:
    run_id: str
    limits: Limits
    definition: dict[str, Any]
    blocks: tuple[SourceBlock, ...]


def extract(spec: ExtractionSpec, report: Report) -> dict[str, Any]:
    try:
        definition = SchemaDefinition.model_validate(spec.definition)
    except ValidationError:
        raise PipelineError("invalid_schema") from None
    report(stage="extracting")
    try:
        return extract_rule_based(definition, list(spec.blocks))
    except MemoryError:
        raise
    # A bug must not read as a parser failure: one stable code, never the text (SPEC §7).
    except Exception:  # noqa: BLE001
        raise PipelineError("extraction_failed") from None
