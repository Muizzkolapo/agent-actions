"""Tests for ``agac init`` subcommands and GitHub-fetch functionality."""

import io
import json
import tarfile
from pathlib import Path
from unittest.mock import patch

import click
import pytest
from click.testing import CliRunner

from agent_actions.cli.example import example
from agent_actions.cli.init import (
    _fetch_example,
    _list_remote_examples,
    _print_available_examples,
    init,
)

# ---------------------------------------------------------------------------
# Helpers — build a fake GitHub tarball in memory
# ---------------------------------------------------------------------------


def _make_tarball(
    examples: dict[str, dict[str, str]],
    shared_files: dict[str, str] | None = None,
) -> bytes:
    """Build a gzipped tarball mimicking GitHub's ``/tarball/`` response.

    *examples* maps ``example_name`` → ``{relative_path: file_content}``.
    *shared_files* maps ``relative_path`` (under ``examples/``) → content.
    The tarball root is ``Owner-repo-abc1234/``.
    """
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        root = "Owner-repo-abc1234"
        for example_name, files in examples.items():
            for rel_path, content in files.items():
                full = f"{root}/examples/{example_name}/{rel_path}"
                data = content.encode()
                info = tarfile.TarInfo(name=full)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        for rel_path, content in (shared_files or {}).items():
            full = f"{root}/examples/{rel_path}"
            data = content.encode()
            info = tarfile.TarInfo(name=full)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


_FAKE_EXAMPLES = {
    "contract_reviewer": {
        "agent_actions.yml": "name: contract_reviewer\n",
        "README.md": "# Contract Reviewer\nA sample example.\n",
        "tools/__init__.py": "",
        "agent_workflow/contract_reviewer/agent_config/contract_reviewer.yml": (
            "name: contract_reviewer\n"
        ),
    },
    "book_catalog": {
        "agent_actions.yml": "name: book_catalog\n",
        "README.md": "# Book Catalog\nAnother example.\n",
    },
}

_SHARED_FILES = {
    ".env.example": "OPENAI_API_KEY=OPENAI_API_KEY\nGROQ_API_KEY=GROQ_API_KEY\n",
}

_FAKE_TARBALL = _make_tarball(_FAKE_EXAMPLES, _SHARED_FILES)

_FAKE_CONTENTS_API = json.dumps(
    [
        {"name": "contract_reviewer", "type": "dir"},
        {"name": "book_catalog", "type": "dir"},
        {"name": "README.md", "type": "file"},  # should be ignored
    ]
).encode()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def dest(tmp_path: Path) -> Path:
    return tmp_path / "my_project"


def _mock_github_request(url: str) -> bytes:
    """Route fake responses based on URL pattern."""
    if "/contents/examples" in url:
        return _FAKE_CONTENTS_API
    if "/tarball/" in url:
        return _FAKE_TARBALL
    if "README.md" in url:
        name = url.split("/examples/")[1].split("/")[0]
        readme = _FAKE_EXAMPLES.get(name, {}).get("README.md", "")
        return readme.encode()
    raise ValueError(f"Unmocked URL: {url}")


# ---------------------------------------------------------------------------
# _list_remote_examples
# ---------------------------------------------------------------------------


class TestListRemoteExamples:
    def test_returns_sorted_names(self) -> None:
        with patch("agent_actions.cli.init._github_request", side_effect=_mock_github_request):
            examples = _list_remote_examples()
        names = [e["name"] for e in examples]
        assert names == ["book_catalog", "contract_reviewer"]

    def test_includes_description(self) -> None:
        with patch("agent_actions.cli.init._github_request", side_effect=_mock_github_request):
            examples = _list_remote_examples()
        by_name = {e["name"]: e for e in examples}
        assert by_name["contract_reviewer"]["description"] == "Contract Reviewer"

    def test_network_error_raises(self) -> None:
        with patch(
            "agent_actions.cli.init._github_request",
            side_effect=click.ClickException("no internet"),
        ):
            with pytest.raises(click.ClickException, match="no internet"):
                _list_remote_examples()


# ---------------------------------------------------------------------------
# _print_available_examples
# ---------------------------------------------------------------------------


class TestPrintAvailableExamples:
    def test_prints_example_names(self, capsys: pytest.CaptureFixture[str]) -> None:
        with patch("agent_actions.cli.init._github_request", side_effect=_mock_github_request):
            _print_available_examples()
        out = capsys.readouterr().out
        assert "contract_reviewer" in out
        assert "book_catalog" in out

    def test_prints_error_on_network_failure(self, capsys: pytest.CaptureFixture[str]) -> None:
        with patch(
            "agent_actions.cli.init._github_request",
            side_effect=click.ClickException("offline"),
        ):
            _print_available_examples()
        assert "Could not fetch examples" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# _fetch_example — happy path
# ---------------------------------------------------------------------------


class TestFetchExampleHappyPath:
    def test_extracts_files(self, dest: Path) -> None:
        with patch("agent_actions.cli.init._github_request", side_effect=_mock_github_request):
            _fetch_example("contract_reviewer", dest)
        assert dest.is_dir()
        assert (dest / "agent_actions.yml").exists()
        assert (dest / "README.md").exists()

    def test_preserves_subdirectories(self, dest: Path) -> None:
        with patch("agent_actions.cli.init._github_request", side_effect=_mock_github_request):
            _fetch_example("contract_reviewer", dest)
        assert (dest / "tools" / "__init__.py").exists()

    def test_force_overwrites(self, dest: Path) -> None:
        dest.mkdir(parents=True)
        (dest / "old_file.txt").write_text("old")
        with patch("agent_actions.cli.init._github_request", side_effect=_mock_github_request):
            _fetch_example("contract_reviewer", dest, force=True)
        assert not (dest / "old_file.txt").exists()
        assert (dest / "agent_actions.yml").exists()


# ---------------------------------------------------------------------------
# _fetch_example — error paths
# ---------------------------------------------------------------------------


class TestFetchExampleErrors:
    def test_unknown_example(self, dest: Path) -> None:
        with patch("agent_actions.cli.init._github_request", side_effect=_mock_github_request):
            with pytest.raises(click.BadParameter, match="Unknown example 'nonexistent'"):
                _fetch_example("nonexistent", dest)

    def test_unknown_example_lists_available(self, dest: Path) -> None:
        with patch("agent_actions.cli.init._github_request", side_effect=_mock_github_request):
            with pytest.raises(click.BadParameter, match="contract_reviewer"):
                _fetch_example("nonexistent", dest)

    def test_dest_exists_without_force(self, dest: Path) -> None:
        dest.mkdir(parents=True)
        with pytest.raises(click.ClickException, match="already exists"):
            _fetch_example("contract_reviewer", dest)

    def test_network_error(self, dest: Path) -> None:
        with patch(
            "agent_actions.cli.init._github_request",
            side_effect=click.ClickException("timeout"),
        ):
            with pytest.raises(click.ClickException, match="timeout"):
                _fetch_example("contract_reviewer", dest)


# ---------------------------------------------------------------------------
# CLI subcommand integration tests
# ---------------------------------------------------------------------------


class TestInitSubcommands:
    def test_init_list(self) -> None:
        runner = CliRunner()
        with patch("agent_actions.cli.init._github_request", side_effect=_mock_github_request):
            result = runner.invoke(init, ["list"])
        assert result.exit_code == 0
        assert "contract_reviewer" in result.output
        assert "book_catalog" in result.output

    def test_init_example(self, tmp_path: Path) -> None:
        runner = CliRunner()
        with patch("agent_actions.cli.init._github_request", side_effect=_mock_github_request):
            result = runner.invoke(
                init, ["example", "contract_reviewer", "my_proj", "-o", str(tmp_path)]
            )
        assert result.exit_code == 0, result.output
        assert (tmp_path / "my_proj" / "agent_actions.yml").exists()

    def test_init_example_defaults_name_to_example(self, tmp_path: Path) -> None:
        runner = CliRunner()
        with patch("agent_actions.cli.init._github_request", side_effect=_mock_github_request):
            result = runner.invoke(init, ["example", "contract_reviewer", "-o", str(tmp_path)])
        assert result.exit_code == 0, result.output
        assert (tmp_path / "contract_reviewer" / "agent_actions.yml").exists()

    def test_init_example_unknown(self, tmp_path: Path) -> None:
        runner = CliRunner()
        with patch("agent_actions.cli.init._github_request", side_effect=_mock_github_request):
            result = runner.invoke(init, ["example", "nonexistent", "-o", str(tmp_path)])
        assert result.exit_code != 0

    def test_init_default_scaffolding(self, tmp_path: Path) -> None:
        runner = CliRunner()
        result = runner.invoke(init, ["my_proj", "-o", str(tmp_path)])
        assert result.exit_code == 0, result.output
        assert (tmp_path / "my_proj").is_dir()

    def test_init_next_steps_name_no_workflow_the_project_lacks(self, tmp_path: Path) -> None:
        result = CliRunner().invoke(init, ["my_proj", "-o", str(tmp_path)])
        assert result.exit_code == 0, result.output
        assert not list((tmp_path / "my_proj").glob("agent_workflow/*/agent_config/*.yml"))
        assert "sample_agent" not in result.output
        assert "agent_workflow/<name>/agent_config/<name>.yml" in result.output
        assert "agac run -w <name>" in result.output
        assert "--template sandbox" in result.output

    def test_init_no_args_shows_usage(self) -> None:
        runner = CliRunner()
        result = runner.invoke(init, [])
        assert result.exit_code != 0


# ---------------------------------------------------------------------------
# _fetch_example — shared .env.example
# ---------------------------------------------------------------------------


class TestFetchExampleEnvFile:
    def test_copies_shared_env_example(self, dest: Path) -> None:
        with patch("agent_actions.cli.init._github_request", side_effect=_mock_github_request):
            _fetch_example("contract_reviewer", dest)
        env_file = dest / ".env.example"
        assert env_file.exists()
        assert "OPENAI_API_KEY" in env_file.read_text()

    def test_ignores_runtime_artefacts(self, dest: Path) -> None:
        """Ensure store/, artefact/, logs/ dirs are excluded."""
        examples_with_artefacts = {
            "contract_reviewer": {
                "agent_actions.yml": "name: contract_reviewer\n",
                "agent_io/store/test.db": "fake-db",
                "artefact/runs.json": "{}",
                "logs/events.json": "{}",
            },
        }
        tarball = _make_tarball(examples_with_artefacts, _SHARED_FILES)

        def mock_req(url: str) -> bytes:
            if "/tarball/" in url:
                return tarball
            return _mock_github_request(url)

        with patch("agent_actions.cli.init._github_request", side_effect=mock_req):
            _fetch_example("contract_reviewer", dest)
        assert (dest / "agent_actions.yml").exists()
        assert not (dest / "agent_io" / "store").exists()
        assert not (dest / "artefact").exists()
        assert not (dest / "logs").exists()


# ---------------------------------------------------------------------------
# ``agac example`` top-level command group
# ---------------------------------------------------------------------------


class TestExampleCommand:
    def test_example_list(self) -> None:
        runner = CliRunner()
        with patch("agent_actions.cli.init._github_request", side_effect=_mock_github_request):
            result = runner.invoke(example, ["list"])
        assert result.exit_code == 0
        assert "contract_reviewer" in result.output
        assert "book_catalog" in result.output

    def test_example_install(self, tmp_path: Path) -> None:
        runner = CliRunner()
        with patch("agent_actions.cli.init._github_request", side_effect=_mock_github_request):
            result = runner.invoke(
                example, ["install", "contract_reviewer", "my_proj", "-o", str(tmp_path)]
            )
        assert result.exit_code == 0, result.output
        assert (tmp_path / "my_proj" / "agent_actions.yml").exists()
        assert (tmp_path / "my_proj" / ".env.example").exists()

    def test_example_install_defaults_name(self, tmp_path: Path) -> None:
        runner = CliRunner()
        with patch("agent_actions.cli.init._github_request", side_effect=_mock_github_request):
            result = runner.invoke(example, ["install", "contract_reviewer", "-o", str(tmp_path)])
        assert result.exit_code == 0, result.output
        assert (tmp_path / "contract_reviewer" / "agent_actions.yml").exists()

    def test_example_install_unknown(self, tmp_path: Path) -> None:
        runner = CliRunner()
        with patch("agent_actions.cli.init._github_request", side_effect=_mock_github_request):
            result = runner.invoke(example, ["install", "nonexistent", "-o", str(tmp_path)])
        assert result.exit_code != 0


# ---------------------------------------------------------------------------
# project_name injection and next-steps output (shared by both commands)
# ---------------------------------------------------------------------------


_INSTALL_COMMANDS = [
    pytest.param(example, ["install"], "agent_actions.cli.example", id="example-install"),
    pytest.param(init, ["example"], "agent_actions.cli.init", id="init-example"),
]


class TestExampleProjectSetup:
    @pytest.mark.parametrize(("group", "prefix", "logger_name"), _INSTALL_COMMANDS)
    def test_injects_project_name_and_keeps_keys(
        self, group: click.Group, prefix: list[str], logger_name: str, tmp_path: Path
    ) -> None:
        runner = CliRunner()
        with patch("agent_actions.cli.init._github_request", side_effect=_mock_github_request):
            result = runner.invoke(
                group, [*prefix, "contract_reviewer", "my_proj", "-o", str(tmp_path)]
            )
        assert result.exit_code == 0, result.output
        text = (tmp_path / "my_proj" / "agent_actions.yml").read_text(encoding="utf-8")
        assert text == "name: contract_reviewer\nproject_name: my_proj\n"

    @pytest.mark.parametrize(("group", "prefix", "logger_name"), _INSTALL_COMMANDS)
    def test_prints_next_steps(
        self, group: click.Group, prefix: list[str], logger_name: str, tmp_path: Path
    ) -> None:
        runner = CliRunner()
        with patch("agent_actions.cli.init._github_request", side_effect=_mock_github_request):
            result = runner.invoke(
                group, [*prefix, "contract_reviewer", "my_proj", "-o", str(tmp_path)]
            )
        assert result.exit_code == 0, result.output
        dest = tmp_path / "my_proj"
        assert result.output == (
            "Downloading example 'contract_reviewer' from GitHub...\n"
            f"Created project from example 'contract_reviewer': {dest}\n"
            "\nNext steps:\n"
            "  cd my_proj\n"
            "  agac run -w contract_reviewer --sandbox --wait\n"
            "\n--sandbox answers every LLM action with an offline mock, so no API key is needed.\n"
            "Drop it to call the models the workflow sets.\n"
            "--wait carries on until any batch the workflow sends has finished.\n"
            "Read README.md first: it says what the example shows and any setup step.\n"
        )

    def test_next_steps_name_each_workflow_of_the_example(self, tmp_path: Path) -> None:
        tarball = _make_tarball(
            {
                "pair": {
                    "agent_actions.yml": "name: pair\n",
                    "agent_workflow/first/agent_config/first.yml": "name: first\n",
                    "agent_workflow/second/agent_config/second.yml": "name: second\n",
                }
            }
        )

        def mock_req(url: str) -> bytes:
            if "/tarball/" in url:
                return tarball
            return _mock_github_request(url)

        with patch("agent_actions.cli.init._github_request", side_effect=mock_req):
            result = CliRunner().invoke(example, ["install", "pair", "-o", str(tmp_path)])
        assert result.exit_code == 0, result.output
        assert (
            "  agac run -w first --sandbox --wait\n  agac run -w second --sandbox --wait\n"
        ) in result.output

    def test_next_steps_without_a_workflow_print_a_placeholder(self, tmp_path: Path) -> None:
        with patch("agent_actions.cli.init._github_request", side_effect=_mock_github_request):
            result = CliRunner().invoke(example, ["install", "book_catalog", "-o", str(tmp_path)])
        assert result.exit_code == 0, result.output
        assert "  agac run -w <workflow> --sandbox --wait\n" in result.output
        assert "  agac run\n" not in result.output

    @pytest.mark.parametrize(("group", "prefix", "logger_name"), _INSTALL_COMMANDS)
    def test_unparseable_config_is_left_alone_with_a_warning(
        self,
        group: click.Group,
        prefix: list[str],
        logger_name: str,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        bad_yaml = "name: [unclosed\n"
        tarball = _make_tarball({"contract_reviewer": {"agent_actions.yml": bad_yaml}})

        def mock_req(url: str) -> bytes:
            if "/tarball/" in url:
                return tarball
            return _mock_github_request(url)

        runner = CliRunner()
        with (
            caplog.at_level("WARNING"),
            patch("agent_actions.cli.init._github_request", side_effect=mock_req),
        ):
            result = runner.invoke(group, [*prefix, "contract_reviewer", "-o", str(tmp_path)])
        assert result.exit_code == 0, result.output
        config = tmp_path / "contract_reviewer" / "agent_actions.yml"
        assert config.read_text(encoding="utf-8") == bad_yaml
        warnings = [r for r in caplog.records if "Could not inject project_name" in r.message]
        assert [r.name for r in warnings] == [logger_name]
