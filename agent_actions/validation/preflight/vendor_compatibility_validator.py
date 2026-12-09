"""Vendor capabilities and batch support, read from each client's ``CAPABILITIES``."""

import importlib.util
import logging
from typing import Any

from agent_actions.llm.config.vendor import NON_LLM_VENDORS
from agent_actions.llm.providers import capabilities
from agent_actions.llm.realtime.services.invocation import CLIENT_REGISTRY

logger = logging.getLogger(__name__)

# Single source of truth: runtime CLIENT_REGISTRY defines valid vendors.
VALID_VENDORS = set(CLIENT_REGISTRY.keys())


def _resolve_capabilities(vendor: str) -> dict[str, Any] | None:
    """The CAPABILITIES of *vendor*'s client, or ``None`` when unknown.

    An SDK vendor's table is read from ``providers.capabilities``, so the check imports
    no SDK; it is ``None``, as before, when that SDK is not installed. An internal
    client (tool, hitl, agac-provider) is a class and carries its own.
    """
    entry = CLIENT_REGISTRY.get(vendor)
    if entry is None:
        from agent_actions.llm.config.endpoints import project_endpoint

        if project_endpoint(vendor) is None:
            return None
        return dict(capabilities.ENDPOINT)
    if isinstance(entry, str):
        known = capabilities.SDK_VENDORS.get(vendor)
        if known is None or not _installed(known[1]):
            logger.debug("Skipping capabilities for '%s': SDK not available", vendor)
            return None
        return known[0]
    caps = getattr(entry, "CAPABILITIES", None)
    if not caps:
        return None
    return caps  # type: ignore[no-any-return]


def _installed(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def supports_batch(vendor: str) -> bool | None:
    """Whether *vendor*'s client can batch; ``None`` when its capabilities are unknown."""
    caps = _resolve_capabilities(vendor)
    if caps is None:
        return None
    return bool(caps.get("supports_batch"))


def batch_vendors() -> list[str]:
    """The LLM vendors whose client can batch, sorted."""
    return sorted(
        vendor
        for vendor in CLIENT_REGISTRY
        if vendor not in NON_LLM_VENDORS and supports_batch(vendor)
    )
