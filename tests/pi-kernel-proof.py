"""Prove Pi owns the continuation across calls using the shared, loopback-only tool fixture."""
from pathlib import Path
import json
import runpy
from unittest.mock import patch


def check_pi_agent_loop():
    fixture = runpy.run_path(str(Path(__file__).with_name("executor-tool-roundtrip.py")))
    from agents import Agent
    from tool_wire import Round

    executed = []
    original_execute = Agent.execute

    def execute(agent, call):
        executed.append((call["id"], call["name"]))
        return original_execute(agent, call)

    def forbidden(*_args, **_kwargs):
        raise AssertionError("Pi delegated its tool continuation to the shared Python model loop")

    report = {"route": "pi", "model": "synthetic"}
    with patch.object(Agent, "rounds", forbidden), patch.object(Round, "followup", forbidden), \
            patch.object(Agent, "execute", execute):
        # The common fixture checks the actual tool_call/result wire on all
        # three model requests, the write preview + approval and the file bytes.
        fixture["check"]("pi", report)
    if executed != [("call_1", "read_file"), ("call_2", "write_file")]:
        raise AssertionError(f"unexpected tools or repeated execution: {executed}")
    return {**report, "nativeContinuation": True, "ok": True}


if __name__ == "__main__":
    print(json.dumps(check_pi_agent_loop(), ensure_ascii=False))
