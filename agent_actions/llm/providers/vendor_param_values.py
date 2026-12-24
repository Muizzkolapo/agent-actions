"""Checks the values of ``vendor_params`` against the request types of the vendor's SDK."""

import logging
import reprlib
import warnings
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from enum import Enum
from types import GenericAlias, UnionType
from typing import (
    Annotated,
    Any,
    Literal,
    NotRequired,
    Required,
    Union,
    get_args,
    get_origin,
    get_type_hints,
)

from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError
from pydantic.errors import PydanticUserError
from pydantic_core import to_jsonable_python

from agent_actions.llm.providers.generation_params import VendorParamSpec

logger = logging.getLogger(__name__)

# What pydantic says of a value that "valid values" says already.
_LISTED_ERRORS = frozenset({"literal_error", "enum", "bool_type", "bool_parsing"})


@dataclass(frozen=True)
class _Record:
    """The names a TypedDict or a pydantic model of an SDK takes."""

    fields: dict[str, Any]
    required: frozenset[str]
    aliases: dict[str, str] = field(default_factory=dict)
    # Whether a name that is not in *fields* is a mistake.
    closed: bool = True


def value_defects(spec: VendorParamSpec, vendor_params: Mapping[str, Any]) -> list[str]:
    """One message for each value or nested name the installed SDK's request type lacks.

    A key of the request itself is not named here: ``VendorParamSpec.defects`` refuses it.
    """
    if spec.request_type is None:
        return []
    problems: list[str] = []
    # The JSON form, as sent: YAML can give a number as a key, which JSON writes as text.
    params = to_jsonable_python(dict(vendor_params), bytes_mode="base64", fallback=str)
    try:
        hints = get_type_hints(spec.request_type, include_extras=True)
        for key, value in params.items():
            if key in hints and key not in spec.reserved:
                problems += _defects(value, hints[key], key)
    except (PydanticUserError, NameError, TypeError) as exc:
        logger.debug("The SDK's types cannot check vendor_params: %s", exc, exc_info=True)
    return problems


def _defects(value: Any, annotation: Any, path: str) -> list[str]:
    """What is wrong with *value* for the branch of *annotation* it fits best."""
    records: list[_Record] = []
    others: list[Any] = []
    fits: list[list[str]] = []
    for branch in _branches(annotation):
        entries = _entries(value, branch)
        record = _record(branch) if isinstance(value, dict) else None
        if record is not None:
            records.append(record)
        elif entries is not None:
            entry_type = get_args(branch)[-1]
            fits.append([p for name, v in entries for p in _defects(v, entry_type, path + name)])
        else:
            others.append(branch)
    if records:
        found = _record_defects(value, records, path)
        # Ollama's options may also be any mapping; the options it declares still count.
        if not any(record.closed for record in records):
            return found
        fits.append(found)
    if others:
        plain = _plain_defects(value, others, path)
        if not plain or not fits:
            return plain
    return min(fits, key=len)


def _branches(annotation: Any) -> Iterator[Any]:
    """The members of a union, or the annotation itself, each without its qualifiers."""
    origin = get_origin(annotation)
    if origin in (Required, NotRequired, Annotated):
        yield from _branches(get_args(annotation)[0])
    elif origin in (Union, UnionType):
        for member in get_args(annotation):
            yield from _branches(member)
    else:
        yield annotation


def _union(members: Iterable[Any]) -> Any:
    return Union[tuple(members)]  # noqa: UP007


def _entries(value: Any, branch: Any) -> list[tuple[str, Any]] | None:
    """The entries of a dict or a list that *branch* types one by one, with their paths."""
    origin = get_origin(branch)
    if not isinstance(origin, type) or not issubclass(origin, Iterable):
        return None
    if issubclass(origin, Mapping):
        return [(f".{k}", v) for k, v in value.items()] if isinstance(value, dict) else None
    return [(f"[{i}]", v) for i, v in enumerate(value)] if isinstance(value, list) else None


def _record(annotation: Any) -> _Record | None:
    if not isinstance(annotation, type):
        return None
    if issubclass(annotation, BaseModel):
        annotation.model_rebuild()  # An SDK can defer the build that names the aliases.
        fields = annotation.model_fields
        hints = get_type_hints(annotation, include_extras=True)
        return _Record(
            fields={name: hints[name] for name in fields},
            required=frozenset(name for name, info in fields.items() if info.is_required()),
            aliases={info.alias: name for name, info in fields.items() if info.alias},
            closed=annotation.model_config.get("extra") == "forbid",
        )
    if hasattr(annotation, "__required_keys__"):
        hints = get_type_hints(annotation, include_extras=True)
        # A class in a module of postponed annotations misses its Required[...] keys.
        required = {name for name, hint in hints.items() if get_origin(hint) is Required}
        optional = {name for name, hint in hints.items() if get_origin(hint) is NotRequired}
        return _Record(hints, frozenset((annotation.__required_keys__ | required) - optional))
    return None


def _record_defects(value: dict[str, Any], records: list[_Record], path: str) -> list[str]:
    """What is wrong with *value* for the record whose ``type`` it names."""
    fitting: list[_Record] = []
    other_tags: list[str] = []
    for record in records:
        other_tag = _other_tag(value, record)
        if other_tag is None:
            fitting.append(record)
        else:
            other_tags.append(other_tag)
    if fitting:
        return min((_one_record_defects(value, record, path) for record in fitting), key=len)
    tag = other_tags[0]
    tags = _union([record.fields[tag] for record in records if tag in record.fields])
    return _defects(value[tag], tags, f"{path}.{tag}")


def _other_tag(value: dict[str, Any], record: _Record) -> str | None:
    """The key of *value*, such as ``type``, whose value says that it is another record."""
    for name in value:
        branches = list(_branches(record.fields.get(name)))
        if len(branches) == 1 and get_origin(branches[0]) is Literal:
            words = get_args(branches[0])
            if len(words) == 1 and value[name] != words[0]:
                return name
    return None


def _one_record_defects(value: dict[str, Any], record: _Record, path: str) -> list[str]:
    problems: list[str] = []
    names = {name: record.aliases.get(name, name) for name in value}
    for key, name in names.items():
        if name in record.fields:
            problems += _defects(value[key], record.fields[name], f"{path}.{key}")
        elif record.closed:
            valid = ", ".join(record.fields)
            problems.append(f"'{key}' is not a name in {path}; valid names: {valid}")
    missing = sorted(record.required - set(names.values()))
    return problems + [f"{path} needs '{name}'" for name in missing]


def _plain_defects(value: Any, branches: list[Any], path: str) -> list[str]:
    """What pydantic says of *value*, which no branch types entry by entry."""
    # In a list, since a TypeAdapter takes no config for a type that has its own.
    adapter: TypeAdapter[Any] = TypeAdapter(
        GenericAlias(list, (_union(branches),)), config=ConfigDict(arbitrary_types_allowed=True)
    )
    listed = ", ".join(filter(None, _listed_values(branches)))
    reasons = [f"valid values: {listed}"] if listed else []
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            adapter.validate_python([value])
        except ValidationError as exc:
            errors = exc.errors(include_url=False)
            reasons += [error["msg"] for error in errors if error["type"] not in _LISTED_ERRORS]
        except AttributeError as exc:
            # google-genai reads each enum value as text: YAML's OFF, which is false, fails.
            reasons = reasons or [str(exc)]
        else:
            # google-genai takes an enum value it does not know, with a UserWarning.
            unknown = [str(w.message) for w in caught if w.category is UserWarning]
            if not unknown:
                return []
            reasons = reasons or unknown
    said = "; ".join(dict.fromkeys(reasons))
    return [f"{path}: {reprlib.repr(value)} is not a value the installed SDK knows; {said}"]


def _listed_values(branches: list[Any]) -> Iterator[str]:
    for branch in branches:
        if get_origin(branch) is Literal:
            yield from map(str, get_args(branch))
        elif branch is bool:
            yield from ("true", "false")
        elif isinstance(branch, type) and issubclass(branch, Enum):
            yield from (str(member.value) for member in branch)
