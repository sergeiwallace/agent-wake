"""The package runs with no host code: nothing it imports comes from a host package."""

import importlib.util
import json
import subprocess
import sys

PROBE = (
    "import json, sys\n"
    "import agent_wake, agent_wake.events, agent_wake.sources.watch\n"
    "import agent_wake.config, agent_wake.deadlines, agent_wake.liveness\n"
    "import agent_wake.restore_pack, agent_wake.route, agent_wake.source\n"
    "import agent_wake.targets, agent_wake.waiting, agent_wake.cli, agent_wake.service\n"
    "print(json.dumps(sorted(sys.modules)))\n"
)


def test_given_a_fresh_interpreter_when_the_package_is_imported_then_no_host_module_loads():
    result = subprocess.run(
        [sys.executable, "-I", "-c", PROBE],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    loaded = json.loads(result.stdout)
    assert "agent_wake.sources.watch" in loaded
    assert [name for name in loaded if name.startswith("ai_harness")] == []


def test_given_the_test_environment_when_a_host_package_is_looked_up_then_it_is_absent():
    assert importlib.util.find_spec("ai_harness") is None
