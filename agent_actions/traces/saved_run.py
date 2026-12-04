"""One run of one action saved to a file, so a later diff can read it past retention."""

from __future__ import annotations

import gzip
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
# The fields of a trace that the diff reads; a saved trace holds these and no other.
FIELDS = (
    "action_name",
    "record_id",
    "source_guid",
    "run_id",
    "attempt",
    "model_vendor",
    "model_name",
    "run_mode",
    "prompt_length",
    "context_length",
    "response_length",
    "compiled_prompt",
    "llm_context",
    "response_text",
    "created_at",
)


class SavedRunError(ValueError):
    """A file that is not a saved run this agac can read."""


@dataclass(frozen=True)
class SavedRun:
    action: str
    run: str
    label: str | None
    traces: list[dict[str, Any]]


def save_run(path: Path, run: SavedRun) -> int:
    """Write the run to ``path`` (gzip when it ends in ``.gz``); the number of traces."""
    document = {
        "schema_version": SCHEMA_VERSION,
        "action": run.action,
        "run": run.run,
        "label": run.label,
        "saved_at": datetime.now(UTC).isoformat(),
        "traces": [{name: trace.get(name) for name in FIELDS} for trace in run.traces],
    }
    data = json.dumps(document, ensure_ascii=False, indent=1).encode("utf-8")
    path.write_bytes(gzip.compress(data) if path.suffix.lower() == ".gz" else data)
    return len(run.traces)


def load_run(path: Path) -> SavedRun:
    try:
        raw = path.read_bytes()
        # By its magic bytes, so a gzip file is read whatever its name.
        document = json.loads(gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw)
    except (OSError, ValueError, EOFError) as e:
        raise SavedRunError(f"{path} is not a saved run: {e}") from None
    if not isinstance(document, dict) or "schema_version" not in document:
        raise SavedRunError(f"{path} is not a saved run: it has no schema_version")
    version = document["schema_version"]
    if version != SCHEMA_VERSION:
        raise SavedRunError(
            f"{path} is a saved run of schema_version {version}; this agac reads "
            f"schema_version {SCHEMA_VERSION}"
        )
    traces = document.get("traces")
    if not isinstance(traces, list) or not all(isinstance(t, dict) for t in traces):
        raise SavedRunError(f"{path} is not a saved run: 'traces' is not a list of traces")
    return SavedRun(
        action=str(document.get("action") or ""),
        run=str(document.get("run") or path.name),
        label=document.get("label"),
        traces=traces,
    )
