"""UDF discovery imports only udf_tool-declaring files; broken helpers must not block it."""

import sys
from unittest.mock import patch

import pytest

from agent_actions.errors import UDFLoadError
from agent_actions.expectations.registry import _REGISTRY as _CHECK_REGISTRY
from agent_actions.input.loaders import udf as udf_loader
from agent_actions.input.loaders.udf import discover_udfs
from agent_actions.utils.udf_management.registry import UDF_REGISTRY, clear_registry

_GOOD_UDF = (
    "from agent_actions import udf_tool\n"
    "\n"
    "@udf_tool()\n"
    "def normalize_text(data):\n"
    "    return data\n"
)

# Not a UDF; raises FileNotFoundError at import time.
_BROKEN_HELPER = 'with open(__file__ + ".missing.md") as fh:\n    TEMPLATE = fh.read()\n'

# Parseable, mentions the decorator name only in a comment, raises at import.
_MENTIONS_ONLY = (
    "# Formats release notes; unrelated to @udf_tool registration.\n"
    'raise RuntimeError("boom at import")\n'
)

# A real UDF whose import fails at runtime.
_BROKEN_UDF = (
    "from agent_actions import udf_tool\n"
    "import missing_dependency_zzz\n"
    "\n"
    "@udf_tool()\n"
    "def compute_metrics(data):\n"
    "    return data\n"
)

# A real UDF with a syntax error (missing colon) — unparseable but clearly UDF-intent.
_SYNTAX_UDF = (
    "from agent_actions import udf_tool\n\n@udf_tool()\ndef tag_records(data)\n    return data\n"
)

# Unparseable scratch file with no udf_tool mention at all.
_SYNTAX_HELPER = "def scratch(:\n    pass\n"

_ATTR_FORM_UDF = (
    "from agent_actions.utils.udf_management import registry\n"
    "\n"
    "@registry.udf_tool()\n"
    "def rewrite_labels(data):\n"
    "    return data\n"
)

# Registers a reprompt validator via import side effect; declares no udf_tool.
_CHECK_ONLY = (
    "from agent_actions import expectation_check\n"
    "\n"
    '@expectation_check("check_citation")\n'
    "def check_citation(value, params):\n"
    "    return True, ''\n"
)


def _evict_udf_modules():
    for name in [k for k in sys.modules if k.startswith("agent_actions._udfs.")]:
        sys.modules.pop(name, None)


@pytest.fixture(autouse=True)
def _isolated_registry():
    # The check registry holds the built-in expectation types, so it is restored
    # rather than cleared: emptying it would unregister them for the whole run.
    builtins = dict(_CHECK_REGISTRY)
    clear_registry()
    _evict_udf_modules()
    yield
    clear_registry()
    _CHECK_REGISTRY.clear()
    _CHECK_REGISTRY.update(builtins)
    _evict_udf_modules()


def test_broken_non_udf_helper_does_not_block_discovery(tmp_path):
    (tmp_path / "good.py").write_text(_GOOD_UDF)
    (tmp_path / "formatting_tools.py").write_text(_BROKEN_HELPER)
    discover_udfs(tmp_path)
    assert "normalize_text" in UDF_REGISTRY


def test_decorator_mention_in_comment_does_not_make_a_helper_a_udf(tmp_path):
    (tmp_path / "good.py").write_text(_GOOD_UDF)
    (tmp_path / "release_notes.py").write_text(_MENTIONS_ONLY)
    discover_udfs(tmp_path)
    assert "normalize_text" in UDF_REGISTRY


def test_unparseable_helper_without_udf_mention_is_skipped(tmp_path):
    (tmp_path / "good.py").write_text(_GOOD_UDF)
    (tmp_path / "scratch_notes.py").write_text(_SYNTAX_HELPER)
    discover_udfs(tmp_path)
    assert "normalize_text" in UDF_REGISTRY


def test_broken_udf_file_still_raises(tmp_path):
    (tmp_path / "metrics_udf.py").write_text(_BROKEN_UDF)
    with pytest.raises(UDFLoadError) as exc_info:
        discover_udfs(tmp_path)
    assert "metrics_udf.py" in exc_info.value.context["file"]


def test_syntax_error_udf_file_still_raises(tmp_path):
    (tmp_path / "tags_udf.py").write_text(_SYNTAX_UDF)
    with pytest.raises(UDFLoadError) as exc_info:
        discover_udfs(tmp_path)
    assert "tags_udf.py" in exc_info.value.context["file"]


def test_attribute_form_decorator_is_discovered(tmp_path):
    (tmp_path / "labels_udf.py").write_text(_ATTR_FORM_UDF)
    discover_udfs(tmp_path)
    assert "rewrite_labels" in UDF_REGISTRY


def test_a_check_only_file_is_imported(tmp_path):
    (tmp_path / "citation_checks.py").write_text(_CHECK_ONLY)
    discover_udfs(tmp_path)
    assert "check_citation" in _CHECK_REGISTRY


# ── Source encoding: discovery must decode like the import machinery ──

# PEP 263 cookie with a non-UTF-8 body. Python imports this fine.
_LATIN1_UDF = (
    "# -*- coding: latin-1 -*-\n"
    "from agent_actions import udf_tool\n"
    "\n"
    "# R\xe9duit les accents.\n"
    "@udf_tool()\n"
    "def strip_accents(data):\n"
    "    return data\n"
)

# Same, but registering the OTHER decorator the gate admits.
_LATIN1_CHECK = (
    "# -*- coding: latin-1 -*-\n"
    "from agent_actions import expectation_check\n"
    "\n"
    "# V\xe9rifie la citation.\n"
    '@expectation_check("check_accent_citation")\n'
    "def check_accent_citation(value, params):\n"
    "    return True, ''\n"
)

_BOM_UDF = (
    "from agent_actions import udf_tool\n\n@udf_tool()\ndef tag_bom(data):\n    return data\n"
)


def test_udf_with_encoding_cookie_is_discovered(tmp_path):
    """A PEP 263 non-UTF-8 UDF registers — it must not be dropped at the decode step."""
    (tmp_path / "good.py").write_text(_GOOD_UDF)
    (tmp_path / "accent_tools.py").write_bytes(_LATIN1_UDF.encode("latin-1"))
    discover_udfs(tmp_path)
    assert "normalize_text" in UDF_REGISTRY
    assert "strip_accents" in UDF_REGISTRY


def test_validation_only_file_with_encoding_cookie_is_discovered(tmp_path):
    """The reprompt_validation side effect survives the same path as udf_tool.

    The gate admits two registering decorators; a decode fix that only covered
    one of them would leave the other silently unregistered.
    """
    (tmp_path / "good.py").write_text(_GOOD_UDF)
    (tmp_path / "accent_checks.py").write_bytes(_LATIN1_CHECK.encode("latin-1"))
    discover_udfs(tmp_path)
    assert "normalize_text" in UDF_REGISTRY
    assert "check_accent_citation" in _CHECK_REGISTRY


def test_udf_with_utf8_bom_is_discovered(tmp_path):
    """A BOM-prefixed UDF registers."""
    (tmp_path / "good.py").write_text(_GOOD_UDF)
    (tmp_path / "bom_tools.py").write_bytes(b"\xef\xbb\xbf" + _BOM_UDF.encode("utf-8"))
    discover_udfs(tmp_path)
    assert "normalize_text" in UDF_REGISTRY
    assert "tag_bom" in UDF_REGISTRY


def test_undecodable_file_is_skipped_loudly_without_aborting_discovery(tmp_path):
    """An undecodable file is skipped, warns, and does not abort the sweep.

    tokenize.open raises SyntaxError, not ValueError, for a bad encoding cookie.
    Asserts on the module logger because agent_actions loggers run with
    propagation off, which makes caplog assertions pass vacuously mid-suite.
    """
    (tmp_path / "good.py").write_text(_GOOD_UDF)
    (tmp_path / "bad_cookie.py").write_bytes(b"# -*- coding: not-a-real-codec -*-\nx = 1\n")

    with patch.object(udf_loader.logger, "warning") as mock_warning:
        discover_udfs(tmp_path)

    assert "normalize_text" in UDF_REGISTRY
    assert mock_warning.call_count == 1
    assert "bad_cookie" in str(mock_warning.call_args)


def test_non_text_codec_cookie_does_not_abort_the_sweep(tmp_path):
    """A `# -*- coding: base64 -*-` file is skipped, not fatal.

    tokenize.detect_encoding accepts any registered codec, but TextIOWrapper
    then rejects non-text ones with LookupError — which is neither OSError nor
    ValueError. Uncaught, it aborts the whole directory sweep over one file,
    which is worse than the silent drop this fix removes.
    """
    (tmp_path / "aaa_weird.py").write_bytes(b"# -*- coding: base64 -*-\nx = 1\n")
    (tmp_path / "zzz_good.py").write_text(_GOOD_UDF)
    discover_udfs(tmp_path)
    assert "normalize_text" in UDF_REGISTRY


def test_undecodable_file_declaring_a_udf_still_raises_attributed(tmp_path):
    """An undecodable file that declares a decorator fails loudly, naming itself.

    Matches the policy the unparseable branch already applies: proving intent
    keeps the file on the import path so the user sees this file named, rather
    than a missing-function error much later with no mention of encoding.
    """
    bad = (
        "# -*- coding: not-a-real-codec -*-\nfrom agent_actions import "
        "udf_tool\n\n@udf_tool()\ndef ghost(data):\n    return data\n"
    )
    (tmp_path / "ghost_udf.py").write_bytes(bad.encode("ascii"))
    with pytest.raises(UDFLoadError) as exc_info:
        discover_udfs(tmp_path)
    assert "ghost_udf.py" in exc_info.value.context["file"]


_REGISTERS_THEN_FAILS = (
    "from agent_actions import udf_tool\n"
    "\n"
    "@udf_tool()\n"
    "def half_loaded(data):\n"
    "    return data\n"
    "\n"
    "raise RuntimeError('boom at import')\n"
)


def test_given_a_skipped_list_a_broken_file_is_collected_and_the_rest_load(tmp_path):
    """A run discovers this way (1608): one broken file must not block every workflow."""
    (tmp_path / "good.py").write_text(_GOOD_UDF)
    (tmp_path / "metrics_udf.py").write_text(_BROKEN_UDF)
    skipped: list[UDFLoadError] = []

    discover_udfs(tmp_path, skipped=skipped)

    assert "normalize_text" in UDF_REGISTRY
    assert [str(tmp_path / "metrics_udf.py")] == [e.context["file"] for e in skipped]


def test_a_skipped_file_leaves_nothing_it_registered_before_failing(tmp_path):
    (tmp_path / "half_udf.py").write_text(_REGISTERS_THEN_FAILS)
    skipped: list[UDFLoadError] = []

    discover_udfs(tmp_path, skipped=skipped)

    assert "half_loaded" not in UDF_REGISTRY
    assert "boom at import" in skipped[0].context["error"]
    assert not any(name.endswith("half_udf") for name in sys.modules)


def test_a_file_that_only_defines_a_compare_metric_is_imported(tmp_path, monkeypatch):
    from agent_actions.traces import user_metrics

    monkeypatch.setattr(user_metrics, "_REGISTRY", {})
    (tmp_path / "answer_metrics.py").write_text(
        "from agent_actions import compare_metric\n"
        "\n"
        '@compare_metric(kind="number", description="Words in the answer")\n'
        "def words(record):\n"
        "    return 1\n"
    )

    discover_udfs(tmp_path)

    assert "metric.words" in user_metrics.registered()


def test_a_broken_file_takes_back_the_metrics_it_registered(tmp_path, monkeypatch):
    from agent_actions.traces import user_metrics

    monkeypatch.setattr(user_metrics, "_REGISTRY", {})
    (tmp_path / "half_metrics.py").write_text(
        "from agent_actions import compare_metric\n"
        "\n"
        '@compare_metric(kind="number", description="Words")\n'
        "def words(record):\n"
        "    return 1\n"
        "\n"
        'raise RuntimeError("broken further down")\n'
    )
    skipped = []

    discover_udfs(tmp_path, skipped=skipped)

    assert len(skipped) == 1
    assert user_metrics.registered() == {}


def test_a_metric_name_two_files_claim_stops_discovery(tmp_path, monkeypatch):
    from agent_actions.traces import user_metrics

    monkeypatch.setattr(user_metrics, "_REGISTRY", {})
    for file in ("a_metrics.py", "b_metrics.py"):
        (tmp_path / file).write_text(
            "from agent_actions import compare_metric\n"
            "\n"
            '@compare_metric(kind="number", description="Length")\n'
            "def length(record):\n"
            "    return 1\n"
        )

    with pytest.raises(user_metrics.DuplicateMetricError, match="'length' is defined twice"):
        discover_udfs(tmp_path, skipped=[])
