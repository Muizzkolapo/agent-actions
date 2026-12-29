"""An online and a batch action of one vendor start together, and each gets its client.

Each imports a module of its own of the vendor's package. When the package imports them both,
each thread waits for the module that the other holds, and Python ends one of them with a
`_DeadlockError`. The finder here makes them meet: the package loads only once both hold theirs,
or one of them has it already.
"""

import subprocess
import sys

import pytest

MEET = """
import sys, threading, time
from importlib import _bootstrap
from importlib.machinery import PathFinder
from agent_actions.llm.providers.batch_client_factory import BatchClientFactory
from agent_actions.llm.realtime.services.invocation import CLIENT_REGISTRY, _resolve_client

vendor = sys.argv[1]
module = CLIENT_REGISTRY[vendor].split(":")[0]
package = module.rpartition(".")[0]
both = {module, f"{package}.batch_client"}
assert not both & sys.modules.keys()

class Meet:
    def find_spec(self, name, path=None, target=None):
        if name != package:
            return None
        sys.meta_path.remove(self)
        spec = PathFinder.find_spec(name, path)
        run = spec.loader.exec_module

        def once_both_wait(module):
            until = time.monotonic() + 60
            while not both <= _bootstrap._module_locks.keys() | sys.modules.keys():
                assert time.monotonic() < until, "the two never met"
                time.sleep(0.01)
            run(module)

        spec.loader.exec_module = once_both_wait
        return spec

sys.meta_path.insert(0, Meet())
errors = []

def load(call, *args):
    try:
        call(*args)
    except BaseException as error:
        errors.append(repr(error))

key = {"api_key": "k" * 30}
threads = [
    threading.Thread(target=load, args=(_resolve_client, vendor)),
    threading.Thread(target=load, args=(BatchClientFactory.create_client, vendor, key)),
]
for thread in threads:
    thread.start()
for thread in threads:
    thread.join()
sys.exit("; ".join(errors) or None)
"""


@pytest.mark.parametrize(
    "vendor", ["openai", "anthropic", "gemini", "groq", "ollama_local", "ollama_cloud"]
)
def test_both_get_their_client(vendor):
    done = subprocess.run(
        [sys.executable, "-c", MEET, vendor], capture_output=True, text=True, timeout=120
    )

    assert done.returncode == 0, done.stderr
