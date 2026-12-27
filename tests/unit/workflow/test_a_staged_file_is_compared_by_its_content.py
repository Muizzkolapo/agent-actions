"""Staged input is compared by size and content digest; an old fingerprint by time."""

import os

from agent_actions.workflow.runner_file_processing import (
    same_staged_file,
    same_staged_input,
    staged_input_fingerprint,
)


def test_a_fingerprint_holds_size_time_and_digest(tmp_path):
    staging = tmp_path / "staging"
    staging.mkdir()
    (staging / "a.json").write_text("[1]")

    (entry,) = staged_input_fingerprint([staging], None).values()

    assert entry[0] == 3
    assert str(entry[2]).startswith("sha256:") and len(str(entry[2])) == 71


def test_new_times_on_the_same_bytes_are_the_same_input(tmp_path):
    staging = tmp_path / "staging"
    staging.mkdir()
    (staging / "a.json").write_text("[1]")
    before = staged_input_fingerprint([staging], None)
    os.utime(staging / "a.json", ns=(1, 10**18))

    after = staged_input_fingerprint([staging], None)

    assert before != after
    assert same_staged_input(before, after)


def test_other_bytes_of_the_same_size_and_time_are_new_input(tmp_path):
    staging = tmp_path / "staging"
    staging.mkdir()
    path = staging / "a.json"
    path.write_text("[1]")
    before = staged_input_fingerprint([staging], None)
    stat = path.stat()
    path.write_text("[2]")
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))

    assert not same_staged_input(before, staged_input_fingerprint([staging], None))


def test_a_fingerprint_stored_before_digests_is_compared_by_size_and_time():
    old = [3, 1_000]
    assert same_staged_file(old, [3, 1_000, "sha256:" + "a" * 64])
    assert not same_staged_file(old, [3, 2_000, "sha256:" + "a" * 64])
    assert not same_staged_file([-1, -1], [3, 1_000, "sha256:" + "a" * 64])
    assert same_staged_input(None, None)
    assert not same_staged_input({"s/a": old}, None)
    assert not same_staged_input({"s/a": old}, {"s/b": old})
