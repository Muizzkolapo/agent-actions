import logging
import os
import sys
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, Mock

import pytest
from click.testing import CliRunner

# Hooks of `pytest --shard N/M`, which CI runs the suite in.
from tests._support.sharding import (  # noqa: F401
    pytest_addoption,
    pytest_collection_modifyitems,
    pytest_runtest_logreport,
    pytest_sessionfinish,
    pytest_terminal_summary,
)


def pytest_configure():
    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def pytest_report_header():
    from tests._support.agac_cli import runner_header

    return runner_header()


@pytest.fixture(autouse=True)
def _enable_log_propagation(request):
    """Ensure agent_actions loggers propagate to root so caplog captures them.

    Setting the framework's logging up (``LoggerFactory._setup_logging_bridge``) sets
    ``propagate = False`` on the ``agent_actions`` logger so its bridge handler owns
    output, and caplog hooks the root logger. A command run in-process sets it up
    partway through a test, so propagation is turned back on after every setup, not
    only before the test (#1627).
    """
    from agent_actions.logging.factory import LoggerFactory

    aa_logger = logging.getLogger("agent_actions")
    orig = aa_logger.propagate
    aa_logger.propagate = True
    if request.node.get_closest_marker("real_logging_setup"):
        yield
        aa_logger.propagate = orig
        return
    # Patched by hand, not with monkeypatch: requesting it here would set it up before
    # the other autouse fixtures and so undo a test's own patches only after theirs ran.
    setup = LoggerFactory.__dict__["_setup_logging_bridge"]

    def setup_and_propagate(cls):
        setup.__func__(cls)
        aa_logger.propagate = True

    LoggerFactory._setup_logging_bridge = classmethod(setup_and_propagate)  # type: ignore[method-assign]
    try:
        yield
    finally:
        LoggerFactory._setup_logging_bridge = setup  # type: ignore[method-assign]
        aa_logger.propagate = orig


@pytest.fixture(autouse=True)
def _undo_tools_discovery():
    """Undo what discovering a project's tools registers during a test.

    ``@expectation_check`` refuses a second file claiming a registered name, so a check
    left behind fails the next test that discovers another copy of the same tools file.
    Discovery also skips a tools module already in ``sys.modules``, so the checks, the
    UDFs and the modules that registered them are restored together: dropping only the
    checks would leave a later test with the module and none of its checks.
    """
    from agent_actions.expectations import registry as checks
    from agent_actions.utils.udf_management import registry as udfs

    saved_checks = dict(checks._REGISTRY)
    saved_sources = dict(checks._USER_CHECK_SOURCES)
    saved_udfs = dict(udfs.UDF_REGISTRY)
    saved_udf_modules = set(udfs._registered_modules)
    saved_modules = {name for name in sys.modules if name.startswith("agent_actions._udfs.")}
    yield
    checks._REGISTRY.clear()
    checks._REGISTRY.update(saved_checks)
    checks._USER_CHECK_SOURCES.clear()
    checks._USER_CHECK_SOURCES.update(saved_sources)
    udfs.UDF_REGISTRY.clear()
    udfs.UDF_REGISTRY.update(saved_udfs)
    # A module that registered UDFs during the test may sit under its bare name too.
    added = {n for n in sys.modules if n.startswith("agent_actions._udfs.")} - saved_modules
    added |= udfs._registered_modules - saved_udf_modules
    udfs._registered_modules.clear()
    udfs._registered_modules.update(saved_udf_modules)
    for name in added:
        sys.modules.pop(name, None)


@pytest.fixture
def cli_runner() -> CliRunner:
    """Provide a Click CliRunner for testing CLI commands."""
    return CliRunner()


@pytest.fixture
def temp_output_dir(tmp_path: Path) -> Path:
    """Create a temporary output directory for testing."""
    output_dir = tmp_path / "output"
    output_dir.mkdir(parents=True, exist_ok=True)
    return output_dir


@pytest.fixture
def mock_logger():
    """Provide a mock logger for testing."""
    return Mock()


@pytest.fixture
def sample_batch_task():
    """Standard BatchTask for testing all batch providers."""
    from agent_actions.llm.providers.batch_base import BatchTask

    return BatchTask(
        custom_id="test-123",
        prompt="You are a helpful assistant",
        user_content='{"question": "What is 2+2?"}',
        model_config={"model_name": "test-model", "temperature": 0.7, "max_tokens": 100},
    )


@pytest.fixture
def sample_batch_task_no_max_tokens():
    """BatchTask without max_tokens (for Bug #2 validation)."""
    from agent_actions.llm.providers.batch_base import BatchTask

    return BatchTask(
        custom_id="test-456",
        prompt="You are helpful",
        user_content='{"test": "data"}',
        model_config={"model_name": "test-model", "temperature": 0.5},
    )


@pytest.fixture
def sample_data() -> list[dict[str, Any]]:
    """Sample data list for testing prepare_tasks() method."""
    return [
        {"target_id": "1", "content": {"question": "Question 1"}},
        {"target_id": "2", "content": {"question": "Question 2"}},
        {"target_id": "3", "content": {"question": "Question 3"}},
    ]


@pytest.fixture
def sample_agent_config_json_mode() -> dict[str, Any]:
    """Agent config with json_mode enabled and compiled schema."""
    return {
        "model_name": "test-model",
        "temperature": 0.7,
        "max_tokens": 100,
        "json_mode": True,
        "compiled_schema": {"type": "object", "properties": {"answer": {"type": "string"}}},
        "prompt": "You are helpful",
    }


@pytest.fixture
def sample_agent_config_no_json_mode() -> dict[str, Any]:
    """Agent config with json_mode disabled (plain text output)."""
    return {
        "model_name": "test-model",
        "temperature": 0.7,
        "max_tokens": 100,
        "json_mode": False,
        "prompt": "You are helpful",
    }


def wire_batch_disposition_delegate(backend: MagicMock) -> None:
    """Wire ``set_dispositions_batch`` to forward calls to ``set_disposition``.

    Use this on mock backends whose tests assert on per-record
    ``set_disposition`` calls, since production code now batches
    dispositions via ``set_dispositions_batch``.
    """

    def _delegate(dispositions: list) -> None:
        for action_name, record_id, disposition, reason, rp, snapshot, detail in dispositions:
            kwargs: dict = {}
            if reason is not None:
                kwargs["reason"] = reason
            if rp is not None:
                kwargs["relative_path"] = rp
            if snapshot is not None or detail is not None:
                kwargs["input_snapshot"] = snapshot
                kwargs["detail"] = detail
            backend.set_disposition(action_name, record_id, disposition, **kwargs)

    backend.set_dispositions_batch = MagicMock(side_effect=_delegate)


@pytest.fixture(autouse=True)
def _reset_global_singletons():
    """Prevent singleton state from leaking between tests."""
    from agent_actions.input.loaders.database_source import forget_refresh_request
    from agent_actions.llm.config.endpoints import clear_project_endpoints
    from agent_actions.llm.config.vendor_settings import clear_project_vendor_settings
    from agent_actions.llm.providers.openai.compatible import clear_command_secrets
    from agent_actions.logging.factory import LoggerFactory
    from agent_actions.logging.filters import clear_registered_secrets
    from agent_actions.utils.correlation import VersionIdGenerator
    from agent_actions.utils.path_utils import reset_path_manager

    forget_refresh_request()
    reset_path_manager()
    LoggerFactory.reset()
    VersionIdGenerator.clear()
    clear_project_endpoints()
    clear_project_vendor_settings()
    clear_registered_secrets()
    clear_command_secrets()
    yield
    forget_refresh_request()
    reset_path_manager()
    LoggerFactory.reset()  # cascades to EventManager.reset()
    VersionIdGenerator.clear()
    clear_project_endpoints()
    clear_project_vendor_settings()
    clear_registered_secrets()
    clear_command_secrets()


@pytest.fixture(autouse=True, scope="session")
def _limit_variables_do_not_leak_in():
    """No test inherits a limit from the shell that ran pytest.

    Both variables apply to every action of every run, so one exported in a
    developer's environment silently truncates fixtures across the suite —
    dozens of unrelated tests fail, and the ones that pass do so for a reason
    nobody chose.

    Session-scoped and removed from ``os.environ`` rather than monkeypatched
    per test: several fixtures here are module-scoped and spawn a real ``agac``
    subprocess, which is set up before any per-test scrubbing could run and
    inherits whatever the shell exported.
    """
    saved = {
        name: os.environ.pop(name)
        for name in ("AGAC_RECORD_LIMIT", "AGAC_FILE_LIMIT")
        if name in os.environ
    }
    yield
    os.environ.update(saved)
