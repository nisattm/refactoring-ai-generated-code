"""First import stage: document layout and the shape of every record (LIB-IO-03, LIB-IO-10)."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from lms.audit.exchange_schemas import FORMAT_VERSION, LISTS, RECORD_MODELS
from lms.audit.import_support import Problems, field_path


def _error_field(name: str, index: int, loc: tuple[Any, ...]) -> str:
    return field_path(name, index, ".".join(str(part) for part in loc) or None)


def _check_header(data: dict[str, Any], problems: Problems) -> None:
    """``format_version`` and unknown top-level keys."""
    version = data.get("format_version")
    if "format_version" not in data:
        problems.add("format_version", "field required")
    elif isinstance(version, bool) or version != FORMAT_VERSION:
        problems.add("format_version", f"format_version must be {FORMAT_VERSION}")
    for key in data:
        if key != "format_version" and key not in LISTS:
            problems.add(str(key), "unknown field")


def _parse_records(name: str, items: list[Any], problems: Problems) -> list[Any]:
    """One entry per item: the validated record, or ``None`` if it is invalid."""
    model = RECORD_MODELS[name]
    records: list[Any] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            problems.add(field_path(name, index), "must be an object")
            records.append(None)
            continue
        try:
            records.append(model.model_validate(item))
        except ValidationError as exc:
            records.append(None)
            seen: set[str] = set()
            for err in exc.errors():
                field = _error_field(name, index, tuple(err["loc"]))
                if field not in seen:
                    seen.add(field)
                    problems.add(field, str(err["msg"]))
    return records


def parse_dataset(data: Any, problems: Problems) -> dict[str, list[Any]]:
    """Validate the document layout and every record on its own. Returns the valid records
    (``None`` in place of an invalid one, so list positions stay meaningful)."""
    parsed: dict[str, list[Any]] = {name: [] for name in LISTS}
    if not isinstance(data, dict):
        problems.add("body", "the dataset must be a JSON object")
        return parsed
    _check_header(data, problems)
    for name in LISTS:
        if name not in data:
            problems.add(name, "field required")
            continue
        items = data[name]
        if not isinstance(items, list):
            problems.add(name, "must be a list")
            continue
        parsed[name] = _parse_records(name, items, problems)
    return parsed
