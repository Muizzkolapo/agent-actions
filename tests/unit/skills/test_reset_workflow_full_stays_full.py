"""`--full` is a from-scratch rebuild, and the store is what names batch records.

The script is copied into a user's skills directory and `SKILL.md` tells them to
run it with a plain `python3`, where the framework is usually not importable.
Reclaiming is impossible there — but whether anything is at stake is still
visible, because records live at a fixed path only a submit creates.
"""

import builtins
import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[3]
    / "agent_actions"
    / "skills"
    / "agac-agent-skills"
    / "scripts"
    / "reset_workflow.py"
)


@pytest.fixture
def script():
    spec = importlib.util.spec_from_file_location("reset_workflow_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def project(tmp_path):
    """A project whose workflow has a store, as a run that submitted would leave."""
    root = tmp_path / "project"
    base = root / "agent_workflow" / "wf" / "agent_io"
    (base / "store").mkdir(parents=True)
    (base / "target").mkdir()
    (root / "agent_actions.yml").write_text("version: '1.0'\n")
    return root, base


def _record(root, batch_id="mock_batch_abc123"):
    state = root / ".agac" / "batch_state"
    state.mkdir(parents=True, exist_ok=True)
    path = state / f"{batch_id}.json"
    path.write_text(json.dumps({"tasks": [{"user_content": "secret"}]}))
    return path


def _import_failing_on(monkeypatch, predicate, error):
    real_import = builtins.__import__

    def _import(name, *args, **kwargs):
        if predicate(name):
            raise error(f"refused {name}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _import)


def _run_full(script, monkeypatch, root):
    monkeypatch.chdir(root)
    monkeypatch.setattr("sys.argv", ["reset_workflow.py", "wf", "--full"])
    script.main()


class TestWithoutTheFramework:
    """The documented invocation: `python3 scripts/reset_workflow.py wf --full`."""

    def test_a_project_with_no_records_gets_its_full_reset(
        self, script, project, monkeypatch, capsys
    ):
        """Nothing is at stake, so refusing the wipe would narrow --full for no one."""
        root, base = project
        _import_failing_on(monkeypatch, lambda n: n.startswith("agent_actions"), ImportError)

        _run_full(script, monkeypatch, root)

        # Only the run lock file stays, held through the wipe.
        assert [p.name for p in (base / "store").iterdir()] == ["wf.db.lock"]
        assert "warning" not in capsys.readouterr().err

    def test_a_record_that_would_be_stranded_keeps_the_store(
        self, script, project, monkeypatch, capsys
    ):
        """Wiping the store here orphans the payload for good: --fresh cannot find
        it, and the `clean --all` this would otherwise suggest needs that store."""
        root, base = project
        record = _record(root)
        _import_failing_on(monkeypatch, lambda n: n.startswith("agent_actions"), ImportError)

        _run_full(script, monkeypatch, root)

        assert (base / "store").exists()
        assert record.exists()
        assert "agac clean -a wf --all" in capsys.readouterr().err

    def test_target_still_goes_and_source_stays(self, script, project, monkeypatch):
        """Keeping the store is not an excuse to do nothing."""
        root, base = project
        _record(root)
        (base / "target" / "anything").write_text("[]")
        (base / "source").mkdir()
        (base / "source" / "anything").write_text("[]")
        _import_failing_on(monkeypatch, lambda n: n.startswith("agent_actions"), ImportError)

        _run_full(script, monkeypatch, root)

        assert (base / "target").exists(), "target/ is recreated after the wipe"
        assert not (base / "target" / "anything").exists()
        assert (base / "source" / "anything").exists(), "no reset removes source/"


class TestWithTheFramework:
    """On the project's own interpreter the reclaim really runs."""

    @staticmethod
    def _registry(base, batch_id):
        """A store naming one batch, as a submitted run leaves behind."""
        from agent_actions.storage import get_storage_backend

        backend = get_storage_backend(workflow_path=str(base.parent), workflow_name="wf")
        backend.initialize()
        try:
            backend.save_metadata(
                "batch_registry:summarize",
                json.dumps(
                    {
                        "pages.json": {
                            "batch_id": batch_id,
                            "status": "completed",
                            "timestamp": "t",
                            "provider": "agac-provider",
                        }
                    }
                ),
            )
        finally:
            backend.close()

    @pytest.mark.parametrize(
        "released",
        # Not every record has to refuse; one is enough, because the store names them all.
        [False, True],
        ids=["one-record-stays-keeps-store", "all-go-release-store"],
    )
    def test_the_store_is_released_only_when_every_record_goes(
        self, script, project, monkeypatch, released
    ):
        from agent_actions.llm.providers import local_batch_records

        root, base = project
        self._registry(base, "mock_batch_abc123")
        _record(root)
        monkeypatch.setattr(
            local_batch_records, "release_local_batch_record", lambda batch_id: released
        )

        assert script.release_batch_records(root, base, "wf") is released


class TestTheHelperItself:
    def test_a_reclaimer_that_will_not_load_keeps_the_store(self, script, project, monkeypatch):
        root, base = project
        _record(root)
        _import_failing_on(monkeypatch, lambda n: n == "agent_actions.storage", RuntimeError)

        assert script.release_batch_records(root, base, "wf") is False

    def test_it_discards_half_written_records(self, script, project, monkeypatch):
        """Same reason as `clean --all`: this is the other command that makes a
        half-written record's orphaning permanent."""
        from agent_actions.llm.providers import local_batch_records

        root, base = project
        TestWithTheFramework._registry(base, "mock_batch_abc123")
        swept = []
        monkeypatch.setattr(
            local_batch_records, "discard_partial_batch_records", lambda: swept.append(True)
        )
        monkeypatch.setattr(
            local_batch_records, "release_local_batch_record", lambda batch_id: True
        )

        script.release_batch_records(root, base, "wf")

        assert swept == [True]

    def test_a_workflow_with_no_store_has_nothing_to_keep(self, script, tmp_path):
        root = tmp_path / "project"
        base = root / "agent_workflow" / "wf" / "agent_io"
        base.mkdir(parents=True)

        assert script.release_batch_records(root, base, "wf") is True


class TestARunInProgress:
    """--full deletes the store a run is writing, and the run lock with it (1699)."""

    @staticmethod
    def _hold(base):
        import portalocker

        path = base / "store" / "wf.db.lock"
        return portalocker.Lock(path, mode="a+", flags=portalocker.LOCK_EX | portalocker.LOCK_NB)

    @pytest.mark.parametrize("framework", [True, False], ids=["framework", "plain-python"])
    def test_a_full_reset_is_refused_while_a_run_holds_the_workflow(
        self, script, project, monkeypatch, framework, capsys
    ):
        root, base = project
        if not framework:
            _import_failing_on(monkeypatch, lambda n: n.startswith("agent_actions"), ImportError)

        with self._hold(base), pytest.raises(SystemExit) as refused:
            _run_full(script, monkeypatch, root)

        assert refused.value.code == 75
        assert "Another run of workflow 'wf' is in progress" in capsys.readouterr().err
        assert (base / "store").exists()
        assert (base / "target").exists()

    def test_a_full_reset_runs_once_the_run_has_ended(self, script, project, monkeypatch):
        root, base = project
        with self._hold(base):
            pass

        _run_full(script, monkeypatch, root)

        assert [p.name for p in (base / "store").iterdir()] == ["wf.db.lock"]


def test_a_store_of_another_format_is_removed(script, project, monkeypatch, capsys):
    """`agac clean --all` removes it too: nothing this version reads can name its batches."""
    import sqlite3

    from agent_actions.storage.backends.sqlite_backend import SQLiteBackend

    root, base = project
    db_path = base / "store" / "wf.db"
    backend = SQLiteBackend(str(db_path), "wf")
    backend.initialize()
    backend.close()
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE workflow_metadata SET value = '3' WHERE key = 'storage_format_version'")
    conn.commit()
    conn.close()

    _run_full(script, monkeypatch, root)

    assert not db_path.exists()
    assert "another storage format" in capsys.readouterr().err
