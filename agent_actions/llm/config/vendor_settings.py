"""Settings of one vendor for each action on it: the `vendors:` block of agent_actions.yml.

An action's own value wins, then this block, then anything inherited. The api_key of a
vendor goes only to the server this block names, or to the vendor's own server.
"""

from __future__ import annotations

import difflib
from collections.abc import Mapping
from typing import Any, NoReturn

from pydantic import BaseModel, ConfigDict, SecretStr

from agent_actions.config.schema import refuse_undeclared_keys
from agent_actions.errors import ConfigValidationError
from agent_actions.llm.config.endpoints import project_endpoint
from agent_actions.llm.config.vendor import (
    NON_LLM_VENDORS,
    VENDOR_ALIASES,
    canonical_vendor,
    vendor_names,
    vendor_needs_api_key,
)
from agent_actions.llm.providers.capabilities import sends_to_base_url
from agent_actions.llm.providers.client_base import api_key_env_name

_TEXTS = {
    "api_key": "name the environment variable that holds the key, for example OPENAI_API_KEY",
    "base_url": "give the URL of a server, for example https://gateway.example.com/v1",
}


class VendorSettings(BaseModel):
    """One validated entry of the `vendors:` block; None is a setting the entry leaves out."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    api_key: SecretStr | None = None
    base_url: str | None = None
    vendor_params: dict[str, Any] | None = None


NO_SETTINGS = VendorSettings()

# The block of the project that was loaded last, by vendor.
_PROJECT_SETTINGS: dict[str, VendorSettings] = {}


def load_project_vendor_settings(project_config: Mapping[str, Any]) -> dict[str, VendorSettings]:
    """Validate the project's `vendors:` block and make it what `project_vendor_settings` reads.

    A refused block leaves no settings, nor those of a project loaded earlier.
    """
    clear_project_vendor_settings()
    settings = parse_vendor_settings(project_config.get("vendors"))
    _PROJECT_SETTINGS.update(settings)
    return settings


def project_vendor_settings(vendor: str) -> VendorSettings:
    return _PROJECT_SETTINGS.get(vendor, NO_SETTINGS)


def clear_project_vendor_settings() -> None:
    _PROJECT_SETTINGS.clear()


def parse_vendor_settings(raw: Any) -> dict[str, VendorSettings]:
    """Validate the `vendors:` block, refusing the first mistake with its name and key.

    The project's endpoints must be loaded: their names are valid here.
    """
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        _refuse("vendors: must be a mapping of vendor name to its settings")
    settings: dict[str, VendorSettings] = {}
    for name, written in raw.items():
        _check_name(name)
        vendor = canonical_vendor(name)
        if vendor in settings:
            names = " and ".join(f"'{n}'" for n in raw if canonical_vendor(n) == vendor)
            _refuse(f"vendors.{name}: {names} name one vendor; keep one of them")
        settings[vendor] = _parse_entry(name, vendor, written)
    return settings


def _check_name(name: Any) -> None:
    if name in NON_LLM_VENDORS:
        _refuse(f"vendors.{name}: '{name}' calls no model, so it takes no settings")
    accepted = [vendor for vendor in vendor_names() if vendor not in NON_LLM_VENDORS]
    if name in accepted or name in VENDOR_ALIASES:
        return
    near = difflib.get_close_matches(str(name).lower(), [*accepted, *VENDOR_ALIASES], n=1)
    hint = f" Did you mean '{near[0]}'?" if near else ""
    _refuse(f"vendors.{name}: unknown vendor '{name}'.{hint} Vendors: {', '.join(accepted)}")


def _parse_entry(name: str, vendor: str, written: Any) -> VendorSettings:
    key = f"vendors.{name}"
    if written is None:
        return NO_SETTINGS
    if not isinstance(written, dict):
        _refuse(f"{key}: must be a mapping with api_key, base_url or vendor_params")
    try:
        refuse_undeclared_keys(written, VendorSettings, key)
    except ValueError as exc:
        _refuse(str(exc))
    for setting, text in _TEXTS.items():
        if setting not in written:
            continue
        _refuse_unused(key, name, vendor, setting)
        if not isinstance(written[setting], str) or not written[setting]:
            _refuse(f"{key}.{setting}: {text}")
    if "${" in written.get("base_url", ""):
        _refuse(f"{key}.base_url: write the URL itself; agac reads no variable here")
    if "base_url" in written and "api_key" not in written and vendor_needs_api_key(vendor):
        # Else an inherited key, such as OPENAI_API_KEY, would go to that server.
        _refuse(
            f"{key}.base_url: write api_key beside it, the name of the environment variable "
            "that holds the key of that server"
        )
    params = written.get("vendor_params")
    if params is not None and not (
        isinstance(params, dict) and all(isinstance(k, str) for k in params)
    ):
        _refuse(f"{key}.vendor_params: must be a mapping of request parameters")
    # An empty mapping would reach the action, and its generation hash counts one.
    return VendorSettings.model_validate({**written, "vendor_params": params or None})


def _refuse_unused(key: str, name: str, vendor: str, setting: str) -> None:
    """Refuse a *setting* that the client of *vendor* does not read."""
    is_key = setting == "api_key"
    if project_endpoint(vendor) is not None:
        what, source = ("credential", "auth") if is_key else ("URL", "url")
        _refuse(
            f"{key}.{setting}: endpoint '{name}' takes its {what} from "
            f"endpoints.{name}.{source}; remove {setting} here"
        )
    if is_key and not vendor_needs_api_key(vendor):
        _refuse(f"{key}.api_key: '{name}' takes no api_key; remove it")
    if not is_key and not sends_to_base_url(vendor):
        _refuse(f"{key}.base_url: '{name}' does not send its requests to a base_url; remove it")


def _refuse(text: str) -> NoReturn:
    # `from None`: the user would read the chained error's text as the root cause.
    raise ConfigValidationError("vendors", text) from None


def apply_vendor_settings(
    agent: dict[str, Any], action: Mapping[str, Any], settings: VendorSettings
) -> None:
    """Put the server and the key of *settings* over what *agent* inherited.

    A value *action* writes stays, null too. The key goes only with its own server.
    """
    if settings.base_url and "base_url" not in action:
        agent["base_url"] = settings.base_url
    if settings.api_key and "api_key" not in action:
        if (agent.get("base_url") or None) == settings.base_url:
            agent["api_key"] = settings.api_key


def overruled_settings(
    block: Mapping[str, Any], inherited: Mapping[str, Any], settings: VendorSettings
) -> list[str]:
    """The settings a ``defaults:`` *block* writes that lose to another value in *settings*.

    *inherited* is what an action takes from the block and the levels above it.
    """
    agent = {key: inherited.get(key) for key in ("base_url", "api_key")}
    apply_vendor_settings(agent, {}, settings)
    lost = [key for key in agent if key in block and _plain(agent[key]) != _plain(block[key])]
    params, ours = block.get("vendor_params") or {}, settings.vendor_params or {}
    return lost + [f"vendor_params.{k}" for k in params if k in ours and ours[k] != params[k]]


def _plain(value: SecretStr | str | None) -> str | None:
    """*value* to compare: `${NAME}` and `NAME` are one variable."""
    return api_key_env_name(value) if value else None
