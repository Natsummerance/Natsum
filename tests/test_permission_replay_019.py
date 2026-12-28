"""Repeat real shell calls without touching an installed profile.

Run with the same NATSUM_TEST_KERNELS and NATSUM_REQUIRE_SANDBOX switches as
test_permissions_019.py. The model peer and the host's approval decisions are
fixed. The kernel processes, command exits, files and tool events are real.
"""
import os
import unittest

from test_permissions_019 import KERNELS, isolated, offered_tool, requests, shell_tool, text_file


class PermissionReceipts(unittest.TestCase):
    def invoke(self, kernel, owner, fixture, command, repeats=1):
        if fixture.files_only:
            if os.environ.get("NATSUM_REQUIRE_SANDBOX") == "1":
                self.fail(kernel + " command sandbox unavailable")
            self.skipTest(kernel + " has file tools only on this host")
        call = shell_tool(kernel, command)

        def select(body):
            if body.get("tools") and getattr(fixture.server, "tool_sequence", 0) < repeats:
                return offered_tool(body, call)

        fixture.server.tool_selector = select
        owner.complete(shell_invocations=repeats)
        return [event for event in owner.frames
                if event.get("kind") == "tool" and event.get("state") in ("succeeded", "failed")]

    def test_matching_command_text_does_not_reuse_approval(self):
        for kernel in KERNELS:
            with self.subTest(kernel=kernel), isolated(kernel, "read-only") as (owner, f):
                events = self.invoke(kernel, owner, f, "echo once >> repeat.txt", repeats=2)
                self.assertEqual(len(requests(f)), 2)
                self.assertEqual(len({row["id"] for row in events}), 2)
                self.assertEqual([row["state"] for row in events], ["succeeded", "succeeded"])
                # cmd.exe may include the blank before >> in echo's output.
                lines = text_file(f.work / "repeat.txt").splitlines()
                self.assertEqual([line.strip() for line in lines], ["once", "once"])

    def test_shell_status_uses_native_exit_instead_of_output_text(self):
        for kernel in KERNELS:
            for command, expected in (("exit 5", "failed"), ('echo "Exit code: 5"', "succeeded")):
                with self.subTest(kernel=kernel, result=expected), isolated(kernel, "workspace-write") as (owner, f):
                    events = self.invoke(kernel, owner, f, command)
                    self.assertEqual([row["state"] for row in events], [expected])
                    self.assertFalse(requests(f))


if __name__ == "__main__":
    unittest.main()
