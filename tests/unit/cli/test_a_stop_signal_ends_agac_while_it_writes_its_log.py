"""SIGTERM and Ctrl-C stop agac also while it writes its log.

The signal handler runs in the middle of the interrupted code. A handler that logged there
waited for the lock that this code held, for ever: only `kill -9` ended the process.
"""

import subprocess
import sys

WRITES_ITS_LOG = """
import json, os, signal, sys
from agent_actions.cli.main import CLI
from agent_actions.logging.core.handlers import json_file
from agent_actions.logging.factory import LoggerFactory

cli = CLI()
LoggerFactory.initialize(output_dir=sys.argv[1], force=True)
cli.logger = LoggerFactory.get_logger("cli")

def dumps(*args, **kwargs):
    json_file.json = json
    os.kill(os.getpid(), signal.SIGTERM)
    return json.dumps(*args, **kwargs)

json_file.json = type("Json", (), {"dumps": staticmethod(dumps)})
cli.logger.warning("a line of the log")
print("goes on")
"""


def test_a_signal_in_the_middle_of_a_log_line_ends_the_process(tmp_path):
    ended = subprocess.run(
        [sys.executable, "-c", WRITES_ITS_LOG, str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert ended.returncode == 130, ended
    assert "interrupted by SIGTERM" in ended.stderr
    assert "goes on" not in ended.stdout
