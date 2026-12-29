"""What a run stopped partway through an action finished is kept, edited or not.

The next run resets the action but keeps every record it finished, whatever status the
stop left it in, so none is asked or paid for again. A config edit since that run started
changes only what the rest are answered under; ``--rerun`` asks every record again. What
is kept still meets the guard, whose code can turn a record away without a config edit,
and a record answered under ``--rerun`` is never carried from a file stored before it.
Only the stop is stood in for: raised at the provider call, the checkpoint-row save or the
target-file write. A guard's code is forgotten between runs, as in a new process.
"""

import json
import shutil
import sqlite3
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest
from click.testing import CliRunner

from agent_actions.cli.exit_codes import EXIT_PAUSED, EXIT_RECORD_FAILURES
from agent_actions.cli.main import cli
from agent_actions.errors import ConfigurationError, mark_action_fatal
from agent_actions.llm.batch.services.processing import BatchProcessingService
from agent_actions.llm.batch.services.submission import BatchSubmissionService
from agent_actions.llm.providers.agac.client import AgacClient
from agent_actions.storage.backends.sqlite_backend import SQLiteBackend
from agent_actions.utils.udf_management.registry import UDF_REGISTRY

SOURCE = Path(__file__).parent / "fixtures" / "expectation_authors"
WORKFLOW = "batch_field_rules"
ACTION = "summarize"
READER = "tally"
PAGES = {
    "pages1.json": ["Page alpha.", "Page beta."],
    "pages2.json": ["Page gamma.", "Page delta."],
}
EVERY_PAGE = sorted(page for pages in PAGES.values() for page in pages)
MODEL = "gpt-oss:120b-cloud"

READER_ACTION = f"""  - name: {READER}
    kind: tool
    dependencies: [{ACTION}]
    run_mode: online
    intent: "Tally"
    schema: tool_action_output
    impl: echo_summary
    context_scope: {{ observe: [{ACTION}.summary] }}
    expect: {{ repair: none }}
"""

PUBLISHER = "publish"
PUBLISH_ACTION = f"""  - name: {PUBLISHER}
    intent: "Publish"
    dependencies: [{ACTION}]
    schema: batch_field_rules_output
    prompt: $p.Publish
    context_scope: {{ observe: [{ACTION}.summary] }}
    expect: {{ repair: none }}
"""

ECHO_TOOL = """from typing import Any

from agent_actions import udf_tool


@udf_tool
def echo_summary(data: Any, *args) -> list[dict]:
    return [{"summary": (data or {})["summarize"]["summary"], "exam_density": "low"}]
"""

FILE_READER = "tally_file"
FILE_READER_ACTION = f"""  - name: {FILE_READER}
    kind: tool
    granularity: File
    dependencies: [{ACTION}]
    run_mode: online
    intent: "Tally the file"
    schema: tool_action_output
    impl: echo_every_summary
    context_scope: {{ observe: [{ACTION}.summary] }}
    expect: {{ repair: none }}
"""

# Logs each summary it is handed, so a test can tell what the reader was asked again.
FILE_READER_TOOL = """import json
from pathlib import Path
from typing import Any

from agent_actions import udf_tool
from agent_actions.utils.udf_management.registry import Granularity


@udf_tool(granularity=Granularity.FILE)
def echo_every_summary(data: Any, *args) -> list[dict]:
    with Path("handed.jsonl").open("a") as handed:
        for record in data or []:
            handed.write(json.dumps(record.get("summary")) + "\\n")
            record["exam_density"] = "low"
    return data
"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    """Four pages in two files, answered in batch by the mock provider."""
    from agent_actions.utils import path_utils

    root = tmp_path / "project"
    shutil.copytree(SOURCE, root, ignore=shutil.ignore_patterns("logs"))
    config = _config(root)
    config.write_text(
        config.read_text().replace("model_vendor: ollama_cloud", "model_vendor: agac-provider")
    )
    staging = root / "agent_workflow" / WORKFLOW / "agent_io" / "staging"
    shutil.rmtree(staging)
    staging.mkdir()
    for name, pages in PAGES.items():
        (staging / name).write_text(json.dumps([{"page_content": page} for page in pages]))
    monkeypatch.chdir(root)
    monkeypatch.setenv("OLLAMA_API_KEY", "not-used")
    monkeypatch.delenv("AGAC_RECORD_LIMIT", raising=False)
    # A run installs a global path manager; left behind, it sends later tests' writes here.
    monkeypatch.setattr(path_utils, "_global_path_manager", path_utils._global_path_manager)
    return root


@pytest.fixture
def online(project):
    config = _config(project)
    config.write_text(config.read_text().replace("run_mode: batch", "run_mode: online"))
    return project


class _Provider:
    """What the mock provider is asked online, and a fault raised at one of its calls."""

    def __init__(self, monkeypatch) -> None:
        self.asked: list[tuple[str, str]] = []
        self._fault: tuple[int, BaseException] | None = None
        answer = AgacClient.call_json

        def call_json(api_key, agent_config, prompt_config, context_data, schema):
            self.asked.append((_page_in(prompt_config, context_data), agent_config["model_name"]))
            if self._fault is not None and self._fault[0] == len(self.asked):
                raise self._fault[1]
            return answer(api_key, agent_config, prompt_config, context_data, schema)

        monkeypatch.setattr(AgacClient, "call_json", staticmethod(call_json))

    def stops(self, at_call: int, raising: BaseException) -> None:
        self.asked.clear()
        self._fault = (at_call, raising)

    def answers(self) -> None:
        self.asked.clear()
        self._fault = None

    def pages(self) -> list[str]:
        return sorted(page for page, _ in self.asked)


@pytest.fixture
def provider(monkeypatch):
    return _Provider(monkeypatch)


def _config(root):
    return root / "agent_workflow" / WORKFLOW / "agent_config" / f"{WORKFLOW}.yml"


def _page_in(*sent) -> str:
    text = json.dumps(sent, default=str)
    (page,) = [page for page in EVERY_PAGE if page in text]
    return page


def _run(*args):
    return CliRunner().invoke(cli, ["run", "-w", WORKFLOW, *args])


def _status(root, action=ACTION):
    status_file = root / "agent_workflow" / WORKFLOW / "agent_io" / ".agent_status.json"
    return json.loads(status_file.read_text())[action]["status"]


def _edit_prompt(root):
    prompts = root / "prompt_store" / "p.md"
    text = prompts.read_text()
    edited = text.replace("Summarise the page in one sentence", "Summarise the page in five words")
    assert edited != text
    prompts.write_text(edited)


def _edit_model(root, model):
    config = _config(root)
    config.write_text(config.read_text().replace(f"model_name: {MODEL}", f"model_name: {model}"))


EDITS = pytest.mark.parametrize(
    ("edit", "model"),
    [
        pytest.param(_edit_prompt, MODEL, id="prompt"),
        pytest.param(
            lambda root: _edit_model(root, "other-model:1b"), "other-model:1b", id="model"
        ),
    ],
)


def _backend(root):
    from agent_actions.config.project_paths import ProjectPathsFactory
    from agent_actions.storage import get_storage_backend

    paths = ProjectPathsFactory.create_project_paths(
        WORKFLOW, WORKFLOW, auto_create=False, project_root=root
    )
    backend = get_storage_backend(workflow_path=str(paths.io_dir.parent), workflow_name=WORKFLOW)
    backend.initialize()
    return backend


def _sent(root) -> dict[str, list[tuple[str, str]]]:
    """Each batch the mock provider was sent: its id, and the page and model of each task."""
    batches = {}
    for path in (root / ".agac" / "batch_state").glob("*.json"):
        tasks = json.loads(path.read_text())["tasks"]
        batches[path.stem] = sorted(
            (_page_in(task["prompt"]), task["model_config"]["model_name"]) for task in tasks
        )
    return batches


def _sent_since(root, before) -> list[tuple[str, str]]:
    return sorted(
        task for batch, tasks in _sent(root).items() if batch not in before for task in tasks
    )


@contextmanager
def _collecting_fails_on(file_name):
    collect = BatchProcessingService._process_single_batch_file

    def failing(self, **kwargs):
        if kwargs["file_name"] == file_name:
            # Declared fatal: an error that is only this file's fails its records instead.
            raise mark_action_fatal(RuntimeError("the store stopped answering"))
        return collect(self, **kwargs)

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(BatchProcessingService, "_process_single_batch_file", failing)
        yield


def _stop_collecting_after_the_first_file():
    """Submit both files, then collect the first and stop on the second."""
    assert _run("--fresh").exit_code == EXIT_PAUSED
    with _collecting_fails_on("pages2.json"):
        assert _run().exit_code != 0


def _stored_summaries(backend, action):
    summaries = {}
    for path in backend.list_target_files(action):
        for row in backend._read_target_raw(action, path):
            content = row.get("content") or {}
            summaries[row["source_guid"]] = (content.get(action) or {}).get("summary")
    return summaries


def _stored(root, action=ACTION):
    backend = _backend(root)
    try:
        return _stored_summaries(backend, action)
    finally:
        backend.close()


def _stored_rows(root, action=ACTION):
    backend = _backend(root)
    try:
        return [
            row
            for path in backend.list_target_files(action)
            for row in backend._read_target_raw(action, path)
        ]
    finally:
        backend.close()


def _still_holding(before, after):
    """The records whose stored answer is the one they held before."""
    return sorted(guid for guid, summary in after.items() if summary == before.get(guid))


STOPS = pytest.mark.parametrize(
    ("stop", "stopped_status"),
    [
        pytest.param(KeyboardInterrupt, "interrupted", id="interrupted"),
        pytest.param(
            lambda: ConfigurationError("the provider refused the key"), "failed", id="error"
        ),
    ],
)


@STOPS
@EDITS
def test_a_stopped_action_keeps_what_it_finished_and_asks_only_the_rest_under_its_edit(
    online, provider, edit, model, stop, stopped_status
):
    provider.stops(at_call=3, raising=stop())
    _run("--fresh")
    assert _status(online) == stopped_status
    finished = _stored(online)

    edit(online)
    provider.answers()
    result = _run()

    assert result.exit_code == 0, result.output
    assert provider.pages() == ["Page delta.", "Page gamma."]
    assert {asked_with for _, asked_with in provider.asked} == {model}
    assert _status(online) == "completed"
    after = _stored(online)
    assert len(after) == len(EVERY_PAGE)
    assert len(_still_holding(finished, after)) == len(finished) == 2


@STOPS
@EDITS
def test_a_stopped_action_rerun_after_its_edit_asks_every_record_under_it(
    online, provider, edit, model, stop, stopped_status
):
    provider.stops(at_call=3, raising=stop())
    _run("--fresh")
    assert _status(online) == stopped_status

    edit(online)
    provider.answers()
    result = _run("--rerun", ACTION)

    assert result.exit_code == 0, result.output
    assert provider.pages() == EVERY_PAGE
    assert {asked_with for _, asked_with in provider.asked} == {model}
    assert _status(online) == "completed"


@STOPS
def test_a_stopped_action_asks_only_for_what_it_had_not_finished(
    online, provider, stop, stopped_status
):
    provider.stops(at_call=3, raising=stop())
    _run("--fresh")
    assert _status(online) == stopped_status

    provider.answers()
    result = _run()

    assert result.exit_code == 0, result.output
    assert provider.pages() == ["Page delta.", "Page gamma."]
    assert _status(online) == "completed"


@pytest.mark.parametrize(
    "fault",
    [
        pytest.param(ConfigurationError("the provider refused the key"), id="error"),
        pytest.param(KeyboardInterrupt(), id="interrupt"),
    ],
)
def test_an_action_stopped_partway_through_a_file_on_a_rerun_keeps_no_answer_from_before_it(
    online, provider, fault
):
    """The --rerun after the edit answers the first page and stops on the second, before it
    writes their file, which still holds what the old prompt answered. The record that
    run finished must not be carried from that file, nor from the checkpoint, whose row
    lacks the lineage the stored one is given."""
    provider.answers()
    assert _run("--fresh").exit_code == 0
    before_the_edit = _stored(online)

    _edit_prompt(online)
    provider.stops(at_call=2, raising=fault)
    _run("--rerun", ACTION)
    provider.answers()
    result = _run()

    assert result.exit_code == 0, result.output
    after = _stored(online)
    assert sorted(after) == sorted(before_the_edit)
    assert _still_holding(before_the_edit, after) == [], "an answer from before the edit"
    assert all(row.get("lineage") for row in _stored_rows(online))


@contextmanager
def _storing_the_first_checkpoint_row_fails(raising):
    store = SQLiteBackend.save_checkpoint_records
    failed = []

    def failing(self, action_name, relative_path, records):
        if action_name == ACTION and not failed:
            failed.append(action_name)
            raise raising
        return store(self, action_name, relative_path, records)

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(SQLiteBackend, "save_checkpoint_records", failing)
        yield


@pytest.mark.parametrize(
    ("fault", "then_stopped_at_call", "asked_again"),
    [
        pytest.param(KeyboardInterrupt(), None, False, id="interrupted-as-it-is-stored"),
        pytest.param(sqlite3.OperationalError("disk I/O error"), 2, True, id="not-stored"),
    ],
)
def test_an_answer_whose_checkpoint_row_was_not_stored_on_a_rerun_is_asked_for_again(
    online, provider, fault, then_stopped_at_call, asked_again
):
    """The --rerun after the edit answers the first page, and storing its checkpoint row
    fails, or the run is stopped while storing it. A stop stores the answer again and keeps
    it. After a failed write the run is stopped on the next page: that row is all that says
    the file, stored before the edit, is older than the answer, so the record must not be
    marked answered without it."""
    provider.answers()
    assert _run("--fresh").exit_code == 0
    before_the_edit = _stored(online)

    _edit_prompt(online)
    if then_stopped_at_call:
        provider.stops(at_call=then_stopped_at_call, raising=KeyboardInterrupt())
    with _storing_the_first_checkpoint_row_fails(fault):
        _run("--rerun", ACTION)
    assert _status(online) == "interrupted"
    provider.answers()
    result = _run()

    assert result.exit_code == 0, result.output
    after = _stored(online)
    assert sorted(after) == sorted(before_the_edit)
    assert _still_holding(before_the_edit, after) == [], "an answer from before the edit"
    rows = _stored_rows(online)
    assert len(rows) == len(EVERY_PAGE), "a record's row is stored twice"
    assert all(row.get("lineage") for row in rows)
    assert provider.pages() == (EVERY_PAGE if asked_again else EVERY_PAGE[1:])


@contextmanager
def _stopped_once_a_checkpoint_row_is_stored():
    """Stop the run as it marks answered a record whose checkpoint row it has stored."""
    store = SQLiteBackend.save_checkpoint_records
    mark = SQLiteBackend.set_disposition
    stored: list[str] = []

    def storing(self, action_name, relative_path, records):
        store(self, action_name, relative_path, records)
        if action_name == ACTION:
            stored.extend(row["source_guid"] for row in records)

    def marking(self, action_name, record_id, disposition, *args, **kwargs):
        if action_name == ACTION and record_id in stored and disposition == "success":
            raise KeyboardInterrupt()
        return mark(self, action_name, record_id, disposition, *args, **kwargs)

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(SQLiteBackend, "save_checkpoint_records", storing)
        patched.setattr(SQLiteBackend, "set_disposition", marking)
        yield stored


@pytest.mark.parametrize("edited", [False, True], ids=["first-run", "rerun-after-an-edit"])
def test_a_record_stopped_between_storing_its_row_and_marking_it_answered_is_asked_again(
    online, provider, edited
):
    """Nothing carries a row whose record is not marked answered, so the record is asked
    again and its new answer replaces the row. After an edit, the file stored before it
    still holds the record's answer from before the edit."""
    provider.answers()
    before_the_edit = {}
    if edited:
        assert _run("--fresh").exit_code == 0
        before_the_edit = _stored(online)
        _edit_prompt(online)
    with _stopped_once_a_checkpoint_row_is_stored() as stored:
        _run(*(["--rerun", ACTION] if edited else []))
    assert stored and _status(online) == "interrupted"
    provider.answers()
    result = _run()

    assert result.exit_code == 0, result.output
    assert provider.pages() == EVERY_PAGE
    after = _stored(online)
    assert len(after) == len(EVERY_PAGE)
    assert _still_holding(before_the_edit, after) == [], "an answer from before the edit"
    rows = _stored_rows(online)
    assert len(rows) == len(EVERY_PAGE), "a record's row is stored twice"
    assert all(row.get("lineage") for row in rows)


def test_a_reader_stopped_by_an_error_after_its_source_was_rerun_keeps_nothing_made_before_it(
    online,
):
    """--rerun resets the reader with its source. The run after it stops the reader on
    its second record, partway through the first file, and goes on to write the second:
    the first file still holds rows made from the summaries the edit replaced."""
    config = _config(online)
    config.write_text(config.read_text().rstrip("\n") + "\n" + PUBLISH_ACTION)
    assert _run("--fresh").exit_code == 0
    before_the_edit = _stored(online, PUBLISHER)

    _edit_prompt(online)
    answer = AgacClient.call_json
    calls = []

    def refused_at_the_readers_second_record(api_key, agent_config, *args):
        calls.append(AgacClient._action_name(agent_config))
        if calls.count(PUBLISHER) == 2:
            raise ConfigurationError("the provider refused the key")
        return answer(api_key, agent_config, *args)

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(
            AgacClient, "call_json", staticmethod(refused_at_the_readers_second_record)
        )
        _run("--rerun", ACTION)
    assert _status(online, PUBLISHER) == "failed"
    result = _run()

    assert result.exit_code == 0, result.output
    after = _stored(online, PUBLISHER)
    assert sorted(after) == sorted(before_the_edit)
    assert _still_holding(before_the_edit, after) == [], "a row made from a replaced summary"


def _with_a_file_reader(root, tool=FILE_READER_TOOL, impl="echo_every_summary"):
    config = _config(root)
    reader = FILE_READER_ACTION.replace("echo_every_summary", impl)
    config.write_text(config.read_text().rstrip("\n") + "\n" + reader)
    (root / "tools" / WORKFLOW).mkdir(parents=True, exist_ok=True)
    # Named for its tool: discovery imports by module name, so a second module of one
    # name would be served the first one out of sys.modules.
    (root / "tools" / WORKFLOW / f"{impl}.py").write_text(tool)


@contextmanager
def _storing_fails(action, raising, *, after=0):
    """Fail every file *action* stores once *after* of them are stored."""
    write = SQLiteBackend.write_target
    stored = []

    def failing(self, action_name, *args, **kwargs):
        if action_name == action:
            if len(stored) >= after:
                raise raising
            stored.append(action_name)
        return write(self, action_name, *args, **kwargs)

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(SQLiteBackend, "write_target", failing)
        yield


@pytest.mark.parametrize(
    ("fault", "left"),
    [
        pytest.param(OSError(28, "No space left on device"), "failed", id="disk-full"),
        pytest.param(KeyboardInterrupt(), "interrupted", id="interrupt"),
    ],
)
def test_a_file_reader_not_stored_after_its_source_was_rerun_keeps_nothing_made_before_it(
    online, fault, left
):
    """--rerun resets the reader with its source. The run after it hands the reader every
    record and fails as it stores each file, which still holds rows made from the summaries
    the edit replaced. A file tool leaves no checkpoint row to say the file is older."""
    _with_a_file_reader(online)
    assert _run("--fresh").exit_code == 0
    before_the_edit = _stored(online, FILE_READER)

    _edit_prompt(online)
    with _storing_fails(FILE_READER, fault):
        _run("--rerun", ACTION)
    assert _status(online, FILE_READER) == left
    result = _run()

    assert result.exit_code == 0, result.output
    after = _stored(online, FILE_READER)
    assert sorted(after) == sorted(before_the_edit)
    assert _still_holding(before_the_edit, after) == [], "a row made from a replaced summary"
    assert after == _stored(online)


def _summaries_in(root, path):
    backend = _backend(root)
    try:
        rows = backend._read_target_raw(ACTION, path)
    finally:
        backend.close()
    return sorted(((row.get("content") or {}).get(ACTION) or {}).get("summary") for row in rows)


@pytest.mark.parametrize("edited", [False, True], ids=["first-run", "rerun-after-an-edit"])
def test_a_file_reader_stopped_after_storing_one_file_asks_again_only_for_the_other(
    online, edited
):
    """The file it stored before it stopped holds what its records were answered with, so
    the next run carries them and hands the tool only the file it did not store."""
    _with_a_file_reader(online)
    if edited:
        assert _run("--fresh").exit_code == 0
        _edit_prompt(online)
    with _storing_fails(FILE_READER, KeyboardInterrupt(), after=1):
        _run(*(["--rerun", ACTION] if edited else ["--fresh"]))
    assert _status(online, FILE_READER) == "interrupted"
    handed = online / "handed.jsonl"
    handed.unlink()
    result = _run()

    assert result.exit_code == 0, result.output
    # Absent when the tool was handed nothing, every record carried.
    log = handed.read_text() if handed.exists() else ""
    assert sorted(json.loads(line) for line in log.splitlines()) == (
        _summaries_in(online, "pages2.json")
    )
    assert _stored(online, FILE_READER) == _stored(online)


SCHEMA_SHAPED_TOOL = """from typing import Any

from agent_actions import udf_tool
from agent_actions.utils.udf_management.registry import FileUDFResult, Granularity


@udf_tool(granularity=Granularity.FILE)
def shape_a_row_as_a_schema(data: Any, *args) -> Any:
    shaped = {"title": "T", "type": "object", "properties": {"summary": {"type": "string"}}}
    return FileUDFResult(
        [
            {
                "source_index": at,
                "data": {
                    "summary": record.get("summary"),
                    "exam_density": "low",
                    **(shaped if at == 0 else {}),
                },
            }
            for at, record in enumerate(data or [])
        ]
    )
"""


def test_a_file_row_the_store_refuses_as_a_schema_echo_stays_failed(online):
    """The store records the failure as it writes the file. The dispositions collection
    marks answered are written after the file, and would replace it."""
    _with_a_file_reader(online, SCHEMA_SHAPED_TOOL, "shape_a_row_as_a_schema")

    _run("--fresh")

    backend = _backend(online)
    try:
        failed = {row["record_id"] for row in backend.get_failed_items(FILE_READER)}
        answered = backend.get_terminal_record_ids(FILE_READER)
    finally:
        backend.close()
    assert len(failed) == len(PAGES), "one row of each file echoes the schema"
    assert failed.isdisjoint(answered)
    assert len(answered) == len(EVERY_PAGE) - len(PAGES)


def test_an_answer_collection_fails_is_asked_again_though_its_file_was_not_stored(
    online, provider
):
    """The checkpoint marks an answer that holds a parse error answered, and collection
    fails it. That failure is written as it is collected: left for the file, a run
    stopped before it carries the checkpoint row as an answer."""
    answer = AgacClient.call_json

    def unparsed_for_alpha(api_key, agent_config, prompt_config, context_data, schema):
        if _page_in(prompt_config, context_data) == "Page alpha.":
            return {"_parse_error": "Failed to parse JSON", "raw_response": "{summary"}
        return answer(api_key, agent_config, prompt_config, context_data, schema)

    with (
        pytest.MonkeyPatch.context() as patched,
        _storing_fails(ACTION, KeyboardInterrupt()),
    ):
        patched.setattr(AgacClient, "call_json", staticmethod(unparsed_for_alpha))
        _run("--fresh")
    assert _status(online) == "interrupted"
    provider.answers()
    result = _run()

    assert result.exit_code == 0, result.output
    assert "Page alpha." in provider.pages()


def test_an_answer_whose_checkpoint_row_was_not_stored_is_asked_again_once_its_file_is_collected(
    online, provider
):
    """The --rerun after the edit answers both pages of the first file, but the first page's
    checkpoint row is not stored, and the run is stopped as it stores the file. Collecting
    the file must not mark that page answered while the stored file holds its old answer.
    The second page's checkpoint row stands as its answer (1273)."""
    provider.answers()
    assert _run("--fresh").exit_code == 0
    before_the_edit = _stored(online)

    _edit_prompt(online)
    with (
        _storing_the_first_checkpoint_row_fails(sqlite3.OperationalError("disk I/O error")),
        _storing_fails(ACTION, KeyboardInterrupt()),
    ):
        _run("--rerun", ACTION)
    assert _status(online) == "interrupted"
    provider.answers()
    result = _run()

    assert result.exit_code == 0, result.output
    assert _still_holding(before_the_edit, _stored(online)) == [], "an answer from before the edit"
    assert provider.pages() == ["Page alpha.", "Page delta.", "Page gamma."]


def test_a_first_stage_file_stored_before_the_stop_keeps_a_record_whose_checkpoint_row_failed(
    online, provider
):
    """The first file is stored and the run is stopped as it stores the second. Only the
    stored file marks the first page answered, its checkpoint row having failed, so the
    next run carries it rather than paying for it again."""
    provider.answers()
    with (
        _storing_the_first_checkpoint_row_fails(sqlite3.OperationalError("disk I/O error")),
        _storing_fails(ACTION, KeyboardInterrupt(), after=1),
    ):
        _run("--fresh")
    assert _status(online) == "interrupted"
    provider.answers()
    result = _run()

    assert result.exit_code == 0, result.output
    assert provider.pages() == []


SIDE = "side"
JOIN = "join"
FAN_IN_ACTIONS = f"""  - name: {SIDE}
    intent: "Summarise again"
    schema: batch_field_rules_output
    prompt: $p.Summarize
    context_scope: {{ observe: [source.page_content] }}
    expect: {{ repair: none }}
  - name: {JOIN}
    kind: tool
    dependencies: [{ACTION}, {SIDE}]
    run_mode: online
    intent: "Join"
    schema: tool_action_output
    impl: join_summaries
    context_scope: {{ observe: [{ACTION}.summary, {SIDE}.summary] }}
    expect: {{ repair: none }}
"""

JOIN_TOOL = """from typing import Any

from agent_actions import udf_tool


@udf_tool
def join_summaries(data: Any, *args) -> list[dict]:
    return [{"summary": str((data or {}).get("side", {}).get("summary")), "exam_density": "low"}]
"""


def test_a_record_filtered_beside_a_file_of_failures_stays_out_of_a_fan_in(online):
    """The guard filters the first page and the model's answer for the second does not
    parse, so the first file answers nothing and is not stored. A fan-in drops a record a
    guard filtered anywhere upstream by its disposition alone, which vouches for no stored
    row, so it is written though the file is not."""
    config = _config(online)
    guard = (
        "    guard: { condition: 'source.page_content != \"Page alpha.\"', on_false: filter }\n"
    )
    text = config.read_text().replace(
        "    expect: { repair: none }\n", "    expect: { repair: none }\n" + guard, 1
    )
    config.write_text(text.rstrip("\n") + "\n" + FAN_IN_ACTIONS)
    (online / "tools" / WORKFLOW).mkdir(parents=True, exist_ok=True)
    (online / "tools" / WORKFLOW / "join_summaries.py").write_text(JOIN_TOOL)
    answer = AgacClient.call_json

    def unparsed_for_beta(api_key, agent_config, prompt_config, context_data, schema):
        if _page_in(prompt_config, context_data) == "Page beta.":
            return {"_parse_error": "Failed to parse JSON", "raw_response": "{summary"}
        return answer(api_key, agent_config, prompt_config, context_data, schema)

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(AgacClient, "call_json", staticmethod(unparsed_for_beta))
        _run("--fresh")

    (alpha,) = [
        row["source_guid"]
        for row in _stored_rows(online, SIDE)
        if "Page alpha." in json.dumps(row)
    ]
    joined = {row["source_guid"] for row in _stored_rows(online, JOIN)}
    assert joined, "the fan-in ran"
    assert alpha not in joined


def test_a_record_the_reset_keeps_keeps_its_prompt_trace(online, provider):
    """The trace is where a stored answer's prompt is read back from."""
    provider.stops(at_call=3, raising=KeyboardInterrupt())
    _run("--fresh")

    provider.answers()
    assert _run().exit_code == 0

    backend = _backend(online)
    try:
        preview = backend.scan_data()["nodes"][ACTION]["preview"]
    finally:
        backend.close()
    assert len(preview) == len(EVERY_PAGE)
    assert [record.get("_trace") is not None for record in preview] == [True] * len(preview)


def test_a_collect_pass_stopped_by_an_error_does_not_send_what_it_collected_again(project):
    """A finished job stops its file being sent again only until it is collected, so the
    collected file is held back by its records alone."""
    _stop_collecting_after_the_first_file()

    before = _sent(project)
    _run()
    result = _run()

    assert result.exit_code == 0, result.output
    assert _sent_since(project, before) == []
    assert _status(project) == "completed"


def test_a_collect_pass_stopped_by_an_error_once_its_model_is_edited_sends_nothing_again(
    project,
):
    """Its collected file stands under the edit as an online action's finished records do,
    and the second file's job, finished and waiting, is collected rather than sent again."""
    _stop_collecting_after_the_first_file()
    assert _status(project) == "failed"
    collected = _stored(project)
    assert len(collected) == len(PAGES["pages1.json"])

    _edit_model(project, "other-model:1b")
    before = _sent(project)
    _run()
    result = _run()

    assert result.exit_code == 0, result.output
    assert _sent_since(project, before) == []
    assert _status(project) == "completed"
    after = _stored(project)
    assert len(after) == len(EVERY_PAGE)
    assert _still_holding(collected, after) == sorted(collected)


def test_a_collect_pass_stopped_by_an_error_rerun_after_its_model_is_edited_sends_everything(
    project,
):
    """The second file's job is finished and waiting under the old model: --rerun gives it
    up and sends every page under the new one."""
    _stop_collecting_after_the_first_file()
    assert _status(project) == "failed"

    _edit_model(project, "other-model:1b")
    before = _sent(project)
    _run("--rerun", ACTION)
    result = _run()

    assert result.exit_code == 0, result.output
    assert _sent_since(project, before) == [(page, "other-model:1b") for page in EVERY_PAGE]
    assert _status(project) == "completed"


def test_a_resumed_collect_that_fails_while_running_does_not_send_what_it_collected_again(
    project,
):
    """The reset after the first failure keeps the collected file; the one after the second
    must too, though the action failed while running and not while collecting."""
    _stop_collecting_after_the_first_file()

    def refused(*args, **kwargs):
        raise RuntimeError("the provider refused the request")

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(BatchSubmissionService, "submit_batch_job", refused)
        _run()
    assert _status(project) == "failed"

    before = _sent(project)
    _run()
    result = _run()

    assert result.exit_code == 0, result.output
    assert _sent_since(project, before) == []
    assert _status(project) == "completed"


GUARD = '    guard: { condition: "udf:keep_page", on_false: skip }\n'
KEEP_PAGE = """from typing import Any

from agent_actions import udf_tool


@udf_tool
def keep_page(data: Any) -> bool:
    return data["source"]["page_content"] not in {turned_away!r}
"""


def _forget_the_guard_code():
    """What a new process starts without: discovery imports a tool module once a process."""
    UDF_REGISTRY.pop("keep_page", None)
    sys.modules.pop(f"agent_actions._udfs.{WORKFLOW}.keep_page", None)


@pytest.fixture
def guarded():
    """Give the action a guard whose code, not its config, decides what it turns away."""

    def guard(root, turned_away=()):
        config = _config(root)
        if GUARD not in config.read_text():
            config.write_text(config.read_text().rstrip("\n") + "\n" + GUARD)
        (root / "tools" / WORKFLOW).mkdir(parents=True, exist_ok=True)
        code = KEEP_PAGE.format(turned_away=sorted(turned_away))
        (root / "tools" / WORKFLOW / "keep_page.py").write_text(code)
        _forget_the_guard_code()

    yield guard
    _forget_the_guard_code()


def _states(root):
    return {row["content"]["source"]["page_content"]: row["_state"] for row in _stored_rows(root)}


ALPHA_TURNED_AWAY = {
    "Page alpha.": "guard_skipped",
    "Page beta.": "processed",
    "Page gamma.": "processed",
    "Page delta.": "processed",
}


def test_a_collect_pass_stopped_by_an_error_puts_what_it_collected_to_its_guard_again(
    project, guarded
):
    """Its config is unchanged, so what it collected is kept, but its guard's code now
    turns away a collected record. Online's guard judges every record above its gate,
    and so must batch's: that record's answer is replaced by its tombstone, at no cost."""
    guarded(project)
    _stop_collecting_after_the_first_file()

    guarded(project, turned_away={"Page alpha."})
    before = _sent(project)
    _run()
    result = _run()

    assert result.exit_code == 0, result.output
    assert _states(project) == ALPHA_TURNED_AWAY
    assert _sent_since(project, before) == []
    assert _status(project) == "completed"


def test_an_action_stopped_by_an_error_puts_what_it_finished_to_its_guard_again(
    online, provider, guarded
):
    """The online run of the one above."""
    guarded(online)
    provider.stops(at_call=3, raising=ConfigurationError("the provider refused the key"))
    _run("--fresh")
    assert _status(online) == "failed"

    guarded(online, turned_away={"Page alpha."})
    provider.answers()
    result = _run()

    assert result.exit_code == 0, result.output
    assert _states(online) == ALPHA_TURNED_AWAY
    assert provider.pages() == ["Page delta.", "Page gamma."]


EVERY_PAGE_ANSWERED = dict.fromkeys(EVERY_PAGE, "processed")


def test_a_collect_pass_stopped_by_an_error_answers_what_its_guard_skipped_once_it_passes_it(
    project, guarded
):
    """The guard skipped a record before the run stopped, and its code now passes it. The
    skip is no answer: the resumed run puts the record to the guard again and sends it."""
    guarded(project, turned_away={"Page alpha."})
    _stop_collecting_after_the_first_file()
    assert _states(project)["Page alpha."] == "guard_skipped"

    guarded(project)
    before = _sent(project)
    _run()
    result = _run()

    assert result.exit_code == 0, result.output
    assert _states(project) == EVERY_PAGE_ANSWERED
    assert _sent_since(project, before) == [("Page alpha.", MODEL)]
    assert _status(project) == "completed"


@pytest.mark.parametrize(
    "resume",
    [
        pytest.param(lambda: _run(), id="run"),
        pytest.param(lambda: CliRunner().invoke(cli, ["retry", "-w", WORKFLOW]), id="retry"),
    ],
)
def test_an_action_stopped_by_an_error_answers_what_its_guard_skipped_once_it_passes_it(
    online, provider, guarded, resume
):
    """The online run of the one above, resumed by `agac run` or `agac retry`: the skip it
    recorded must not read as done."""
    guarded(online, turned_away={"Page alpha."})
    provider.stops(at_call=3, raising=ConfigurationError("the provider refused the key"))
    _run("--fresh")
    assert _status(online) == "failed"
    assert _states(online)["Page alpha."] == "guard_skipped"

    guarded(online)
    provider.answers()
    result = resume()

    assert result.exit_code == 0, result.output
    assert _states(online) == EVERY_PAGE_ANSWERED
    assert "Page alpha." in provider.pages()
    assert _status(online) == "completed"


EDITED_PROMPT = (
    f"{ACTION} was edited since its last run started (action config (prompt/schema/guard/routing))"
)


def _printed(result):
    return " ".join(result.output.split())


def _answers_and_echoed(root):
    backend = _backend(root)
    try:
        return _stored_summaries(backend, ACTION), _stored_summaries(backend, READER)
    finally:
        backend.close()


def test_an_interrupted_retry_of_an_edited_action_leaves_the_next_run_only_what_it_never_answered(
    online, provider
):
    """A retry answers only the records it names, and keeps the stamp it found, so the next
    run still names the edit. Stopped partway, that run keeps the records answered before
    the edit and asks only the one the retry never answered; the reader builds on each
    answer, and --rerun asks every record again and the reader with it."""
    config = _config(online)
    config.write_text(config.read_text().rstrip("\n") + "\n" + READER_ACTION)
    (online / "tools" / WORKFLOW).mkdir(parents=True, exist_ok=True)
    (online / "tools" / WORKFLOW / "echo.py").write_text(ECHO_TOOL)

    empty = AgacClient.call_json

    def one_empty_answer(api_key, agent_config, prompt_config, context_data, schema):
        if "Page beta." in json.dumps([prompt_config, context_data], default=str):
            return [{}]
        return empty(api_key, agent_config, prompt_config, context_data, schema)

    provider.answers()
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(AgacClient, "call_json", staticmethod(one_empty_answer))
        assert _run("--fresh").exit_code == EXIT_RECORD_FAILURES
    assert _status(online) == "completed_with_failures"
    before_the_edit = _stored(online)

    _edit_prompt(online)
    provider.stops(at_call=1, raising=KeyboardInterrupt())
    CliRunner().invoke(cli, ["retry", "-w", WORKFLOW])
    assert _status(online) == "interrupted"

    provider.answers()
    result = _run()

    assert result.exit_code == 0, result.output
    assert EDITED_PROMPT in _printed(result)
    assert provider.pages() == ["Page beta."]
    answers, echoed = _answers_and_echoed(online)
    assert len(answers) == len(EVERY_PAGE)
    assert len(_still_holding(before_the_edit, answers)) == len(EVERY_PAGE) - 1
    assert echoed == answers, "the reader holds what it made from answers that were replaced"

    provider.answers()
    result = _run("--rerun", ACTION)

    assert result.exit_code == 0, result.output
    assert provider.pages() == EVERY_PAGE
    answers, echoed = _answers_and_echoed(online)
    assert len(answers) == len(EVERY_PAGE)
    assert echoed == answers, "the reader holds what it made from answers that were replaced"


@pytest.mark.parametrize("retry_stops", [True, False], ids=["retry-interrupted", "retry-finished"])
def test_a_retry_of_an_edited_action_that_never_completed_leaves_the_edit_named_to_the_next_run(
    online, provider, retry_stops
):
    """No completion stamp holds this retry to the old config. The records it does not
    name were answered under what the interrupted run recorded as it started, and must
    still read so once the retry has run: the next run names the edit, keeps the record
    the first run finished and asks the rest under the edit."""
    answer = AgacClient.call_json
    calls = []

    def beta_empty_then_interrupted(api_key, agent_config, prompt_config, context_data, schema):
        calls.append(_page_in(prompt_config, context_data))
        if len(calls) == 3:
            raise KeyboardInterrupt()
        if calls[-1] == "Page beta.":
            return [{}]
        return answer(api_key, agent_config, prompt_config, context_data, schema)

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(AgacClient, "call_json", staticmethod(beta_empty_then_interrupted))
        _run("--fresh")
    assert _status(online) == "interrupted"

    _edit_prompt(online)
    if retry_stops:
        provider.stops(at_call=1, raising=KeyboardInterrupt())
    else:
        provider.answers()
    CliRunner().invoke(cli, ["retry", "-w", WORKFLOW])
    provider.answers()
    result = _run()

    assert result.exit_code == 0, result.output
    assert EDITED_PROMPT in _printed(result)
    assert provider.pages() == ["Page beta.", "Page delta.", "Page gamma."]
    assert len(_stored(online)) == len(EVERY_PAGE)
