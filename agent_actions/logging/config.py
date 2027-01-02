"""Logging configuration dataclasses."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from typing import Any, Literal, cast

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

VALID_LOG_LEVELS: frozenset[str] = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})

ROOT_LOGGER_NAME = "agent_actions"

DEFAULT_LOG_MAX_BYTES = 52_428_800  # 50 MB
DEFAULT_LOG_RETAIN_RUNS = 5

# The keys of agent_actions.yml's logging: block that a handler reads. Anything else
# under it is reported at boot rather than accepted silently.
PROJECT_LOGGING_KEYS: frozenset[str] = frozenset({"level", "module_levels", "file"})
PROJECT_LOGGING_FILE_KEYS: frozenset[str] = frozenset({"max_bytes", "backup_count"})

# Env vars that once claimed to move, disable, re-level or re-format the run log. The run
# log is always <output_dir>/logs/events.json at DEBUG, so these configure nothing.
UNREAD_LOGGING_ENV_VARS: tuple[str, ...] = (
    "AGENT_ACTIONS_LOG_FILE",
    "AGENT_ACTIONS_LOG_DIR",
    "AGENT_ACTIONS_NO_LOG_FILE",
    "AGENT_ACTIONS_FILE_LOG_LEVEL",
    "AGENT_ACTIONS_LOG_FORMAT",
)


def report_unread_env_vars() -> None:
    """Name each set logging env var that nothing reads, so it is not silently accepted."""
    for name in UNREAD_LOGGING_ENV_VARS:
        if name in os.environ:
            sys.stderr.write(
                f"agent_actions: ignoring {name}: not read and configures nothing; unset it "
                "(the run log is always <output_dir>/logs/events.json at DEBUG)\n"
            )


def _project_mapping(value: object, key: str) -> dict:
    """Return *value* as the mapping at *key* of ``agent_actions.yml``; report anything else."""
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    sys.stderr.write(
        f"agent_actions: ignoring {key}: expected a mapping, got {type(value).__name__}: "
        f"{value!r}\n"
    )
    return {}


def _report_unread_keys(block: dict, read: frozenset[str], prefix: str) -> None:
    """Name each key under *prefix* that no handler reads, so it is not silently accepted."""
    stray = [str(k) for k in block if str(k) not in read and not str(k).startswith("x-")]
    for key in sorted(stray):
        sys.stderr.write(
            f"agent_actions: ignoring {prefix}.{key}: not read and configures nothing; "
            f"remove it (keys read under {prefix}: {', '.join(sorted(read))})\n"
        )


def _project_int(block: dict, key: str, default: int, minimum: int) -> int:
    """Read an integer from the ``logging.file`` block; report and use *default* otherwise."""
    raw = block.get(key)
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < minimum:
        sys.stderr.write(
            f"agent_actions: ignoring logging.file.{key}={raw!r}: must be an integer "
            f">= {minimum}; using {default}\n"
        )
        return default
    return int(raw)


def _env_int(name: str, default: int, minimum: int) -> int:
    """Read an integer env var; report and use *default* when it is not an int >= *minimum*."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        value = minimum - 1
    if value < minimum:
        sys.stderr.write(
            f"agent_actions: ignoring {name}={raw!r}: must be an integer >= {minimum}; "
            f"using {default}\n"
        )
        return default
    return value


def valid_module_levels(module_levels: dict) -> dict[str, LogLevel]:
    """Return the entries a logger can take, levels normalized; report each other one."""
    valid: dict[str, LogLevel] = {}
    for name, level in module_levels.items():
        prefix = f"agent_actions: ignoring logging.module_levels[{name!r}]={level!r}: "
        if not isinstance(name, str):
            sys.stderr.write(f"{prefix}keys must be str, got {type(name).__name__}\n")
            continue
        if name == ROOT_LOGGER_NAME or name.startswith(ROOT_LOGGER_NAME + "."):
            sys.stderr.write(
                f"{prefix}overrides on {ROOT_LOGGER_NAME!r} or its children would "
                "break events.json; use logging.level for CLI-visible levels.\n"
            )
            continue
        normalized = LoggingConfig.normalize_log_level(level)
        if normalized is None:
            sys.stderr.write(
                f"{prefix}value must be one of {sorted(VALID_LOG_LEVELS)} "
                f"(got {type(level).__name__})\n"
            )
            continue
        valid[name] = normalized
    return valid


@dataclass
class FileHandlerSettings:
    """Size limits of the per-run log file."""

    # Per run file: past this many bytes, DEBUG rows are no longer written. 0 = no cap.
    max_bytes: int = DEFAULT_LOG_MAX_BYTES
    # Earlier runs kept beside the current one, as events.1.json ... events.N.json.
    backup_count: int = DEFAULT_LOG_RETAIN_RUNS


@dataclass
class LoggingConfig:
    """Central logging configuration."""

    default_level: LogLevel = "INFO"
    # Validated by ``valid_module_levels`` when applied; ``from_project_config``
    # already drops the invalid entries, so the CLI reports them once.
    module_levels: dict[Any, Any] = field(default_factory=dict)
    file_handler: FileHandlerSettings = field(default_factory=FileHandlerSettings)

    @classmethod
    def from_project_config(cls, config: dict) -> LoggingConfig:
        """Build from the ``logging:`` block of ``agent_actions.yml``; keys nothing reads are
        reported."""
        logging_config = _project_mapping(config.get("logging"), "logging")
        file_config = _project_mapping(logging_config.get("file"), "logging.file")
        _report_unread_keys(logging_config, PROJECT_LOGGING_KEYS, "logging")
        _report_unread_keys(file_config, PROJECT_LOGGING_FILE_KEYS, "logging.file")

        file_settings = FileHandlerSettings(
            max_bytes=_project_int(file_config, "max_bytes", DEFAULT_LOG_MAX_BYTES, 0),
            backup_count=_project_int(file_config, "backup_count", DEFAULT_LOG_RETAIN_RUNS, 1),
        )

        raw_module_levels = logging_config.get("module_levels", {})
        if not isinstance(raw_module_levels, dict):
            sys.stderr.write(
                "agent_actions: ignoring logging.module_levels "
                f"(expected dict, got {type(raw_module_levels).__name__}: "
                f"{raw_module_levels!r})\n"
            )
            raw_module_levels = {}

        raw_level = logging_config.get("level")
        level = cls.normalize_log_level(raw_level) if raw_level is not None else None
        if raw_level is not None and level is None:
            sys.stderr.write(
                f"agent_actions: ignoring logging.level={raw_level!r}: must be one of "
                f"{sorted(VALID_LOG_LEVELS)}; using INFO\n"
            )

        return cls(
            default_level=level or "INFO",
            module_levels=valid_module_levels(raw_module_levels),
            file_handler=file_settings,
        )

    @staticmethod
    def normalize_log_level(value: object) -> LogLevel | None:
        """Return canonical LogLevel; None for non-string or unrecognized."""
        if not isinstance(value, str):
            return None
        upper = value.upper()
        if upper == "WARN":
            upper = "WARNING"
        if upper not in VALID_LOG_LEVELS:
            return None
        return cast(LogLevel, upper)

    @classmethod
    def _validate_log_level(cls, value: object, default: str) -> LogLevel:
        """Validate and return a LogLevel; fall back to default if invalid."""
        normalized = cls.normalize_log_level(value)
        return normalized if normalized is not None else cast(LogLevel, default)

    @classmethod
    def from_environment(cls, base: LoggingConfig | None = None) -> LoggingConfig:
        """Overlay the AGENT_ACTIONS_* env vars on *base* (the defaults when None).

        An unset variable keeps the base value, so a project's ``logging:`` block
        passed as *base* is overridden only where the environment says so.
        ``module_levels`` has no env form.
        """
        base = base or cls()
        file_base = base.file_handler
        debug_mode = os.environ.get("AGENT_ACTIONS_DEBUG", "0") == "1"

        if debug_mode:
            level: LogLevel = "DEBUG"
        else:
            level = cls._validate_log_level(
                os.environ.get("AGENT_ACTIONS_LOG_LEVEL", base.default_level), base.default_level
            )

        file_settings = FileHandlerSettings(
            max_bytes=_env_int("AGENT_ACTIONS_LOG_MAX_BYTES", file_base.max_bytes, 0),
            backup_count=_env_int("AGENT_ACTIONS_LOG_RETAIN_RUNS", file_base.backup_count, 1),
        )

        return cls(
            default_level=level,
            module_levels=dict(base.module_levels),
            file_handler=file_settings,
        )
