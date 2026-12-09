#!/usr/bin/env python3
"""Host regressions for CLI execution deadlines and MCP forwarding."""

import importlib.machinery
import importlib.util
import io
import os
from pathlib import Path
import signal
import sys
import tempfile
import time
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import dejavu_mcp  # noqa: E402

LOADER = importlib.machinery.SourceFileLoader("dejavu_cli", str(ROOT / "dejavu"))
SPEC = importlib.util.spec_from_loader(LOADER.name, LOADER)
cli = importlib.util.module_from_spec(SPEC)
LOADER.exec_module(cli)


class ExecTimeoutTest(unittest.TestCase):
    def forwarded_command(self, *arguments):
        args = cli.build_parser().parse_args(["exec", "-p", "example.app", *arguments])
        with mock.patch.object(cli, "toolchain_env", return_value={}), \
                mock.patch.object(cli.subprocess, "Popen") as popen:
            popen.return_value.wait.return_value = 0
            self.assertEqual(cli.command_exec(args), 0)
        return popen.call_args.args[0]

    def test_custom_timeout_reaches_rpc_for_inline_and_file_scripts(self):
        for source in (("-e", "return true"), ("script.lua",)):
            with self.subTest(source=source):
                command = self.forwarded_command("--timeout", "60.5", *source)
                index = command.index("--timeout")
                self.assertEqual(command[index + 1], "60.5")

    def test_cli_default_allows_server_execution_window(self):
        command = self.forwarded_command("-e", "return true")
        index = command.index("--timeout")
        self.assertEqual(float(command[index + 1]), 40.0)

    def test_cli_rejects_nonpositive_or_nonfinite_timeouts(self):
        for value in ("0", "-1", "nan", "inf", "-inf"):
            with self.subTest(value=value), mock.patch("sys.stderr", new_callable=io.StringIO):
                with self.assertRaises(SystemExit):
                    cli.build_parser().parse_args([
                        "exec", f"--timeout={value}", "-e", "return true",
                    ])

    def test_mcp_timeout_reaches_rpc_and_leaves_cleanup_budget(self):
        class ForwardingRunner:
            timeout = 120.0

            def run(self, command, timeout=None):
                self.command = command
                self.outer_timeout = timeout
                args = cli.build_parser().parse_args(command)
                self.exit_code = cli.command_exec(args)
                return "done"

        for timeout in (60.5, None):
            with self.subTest(timeout=timeout):
                runner = ForwardingRunner()
                server = dejavu_mcp.McpServer(runner, default_process="example.app")
                arguments = {"code": "return true"}
                if timeout is not None:
                    arguments["timeout"] = timeout
                with mock.patch.object(cli, "toolchain_env", return_value={}), \
                        mock.patch.object(cli.subprocess, "Popen") as popen:
                    popen.return_value.wait.return_value = 0
                    self.assertEqual(server.call_tool("dejavu_exec", arguments), "done")
                command = popen.call_args.args[0]
                actual_timeout = float(command[command.index("--timeout") + 1])
                self.assertEqual(actual_timeout, timeout if timeout is not None else 120.0)
                self.assertGreater(runner.outer_timeout, actual_timeout)
                self.assertEqual(runner.exit_code, 0)

    def test_mcp_rejects_invalid_timeouts_before_spawning(self):
        runner = mock.Mock(timeout=120.0)
        runner.run.return_value = "unexpected call"
        server = dejavu_mcp.McpServer(runner)
        for value in (True, False, 0, -1, float("nan"), float("inf"), "60"):
            with self.subTest(value=value):
                response = server.handle_request({
                    "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                    "params": {"name": "dejavu_exec", "arguments": {
                        "code": "return true", "timeout": value,
                    }},
                })
                self.assertTrue(response["result"]["isError"])
        runner.run.assert_not_called()

    def test_mcp_startup_rejects_invalid_timeouts(self):
        for value in ("0", "-1", "nan", "inf", "-inf"):
            for parser, prefix in ((cli.build_parser(), ["mcp"]),
                                   (dejavu_mcp.build_parser(), [])):
                with self.subTest(value=value, prefix=prefix), \
                        mock.patch("sys.stderr", new_callable=io.StringIO):
                    with self.assertRaises(SystemExit):
                        parser.parse_args([*prefix, f"--timeout={value}"])


class NativeAddressTest(unittest.TestCase):
    def parse(self, action, address, source):
        return cli.build_parser().parse_args([
            "native", "-p", "example.app", action, address, source,
        ])

    def test_address_source_uses_exact_string_and_safe_source_delimiter(self):
        source = 'long dejavu_native_target(void) { /* ]] ]=] */ return 7; }'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'source "中文".c'
            path.write_text(source)
            args = self.parse("install-address", "0xFFFFFFFFFFFFFFFF", str(path))
            with mock.patch.object(cli, "exec_lua_file", return_value=17) as execute:
                self.assertEqual(cli.command_native(args), 17)
            execute.assert_called_once_with(
                args, "example.app",
                f'local source = [==[\n{source}\n]==]\n'
                'local id = native.install_address("0xffffffffffffffff", source)\n'
                'return id\n',
            )

    def test_device_source_path_is_escaped_and_unsigned_addresses_stay_exact(self):
        path = '/data/user/0/example.app/files/"\\\n中文.c'
        cases = (
            ("1", "0x1"),
            ("4096", "0x1000"),
            ("0X00001000", "0x1000"),
            ("0004096", "0x1000"),
            ("9223372036854775808", "0x8000000000000000"),
            ("18446744073709551615", "0xffffffffffffffff"),
        )
        for address, normalized in cases:
            with self.subTest(address=address):
                args = self.parse("install-address-file", address, path)
                with mock.patch.object(cli, "exec_inline", return_value=23) as execute:
                    self.assertEqual(cli.command_native(args), 23)
                execute.assert_called_once_with(
                    args, "example.app",
                    f'return native.install_address_file("{normalized}", '
                    + '"/data/user/0/example.app/files/\\\"\\\\\\n中文.c")',
                )

    def test_invalid_addresses_fail_before_any_rpc(self):
        invalid = (
            "0", "0x0", "-1", "+1", "1.5", "1e3", "nan", "inf", "true",
            "0x", "0xgg", " 4096", "4096 ", "１", "0x1; os.exit()",
            "18446744073709551616", "0x10000000000000000", "9" * 5000,
        )
        with mock.patch.object(cli, "exec_inline") as inline, \
                mock.patch.object(cli, "exec_lua_file") as script:
            for action in (
                "install-address",
                "install-address-file",
                "instrument",
                "instrument-file",
            ):
                for address in invalid:
                    with self.subTest(action=action, address=address[:50]), \
                            mock.patch("sys.stderr", new_callable=io.StringIO):
                        with self.assertRaises(SystemExit) as stopped:
                            self.parse(action, address, "source.c")
                        self.assertEqual(stopped.exception.code, 2)
            inline.assert_not_called()
            script.assert_not_called()

    def test_missing_local_source_does_not_start_rpc(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing.c"
            args = self.parse("install-address", "4096", str(path))
            with mock.patch.object(cli, "exec_lua_file") as execute:
                with self.assertRaisesRegex(cli.CliError, "C source file not found"):
                    cli.command_native(args)
                execute.assert_not_called()

    def test_symbol_install_file_keeps_existing_lua_contract(self):
        args = cli.build_parser().parse_args([
            "native", "-p", "example.app", "install-file", "libc.so", "read", "/data/hook.c",
        ])
        with mock.patch.object(cli, "exec_inline", return_value=0) as execute:
            self.assertEqual(cli.command_native(args), 0)
        execute.assert_called_once_with(
            args, "example.app", 'return native.install_file("libc.so", "read", "/data/hook.c")',
        )

    def test_instrument_and_instrument_file_dispatch(self):
        source = 'void dejavu_native_instrument(dejavu_reg_ctx *ctx) { /* ]] ]=] */ dejavu_native_hit(); }'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "inst.c"
            path.write_text(source, encoding="utf-8")
            args = self.parse("instrument", "0X0070001004", str(path))
            with mock.patch.object(cli, "exec_lua_file", return_value=31) as execute:
                self.assertEqual(cli.command_native(args), 31)
            execute.assert_called_once_with(
                args, "example.app",
                f'local source = [==[\n{source}\n]==]\n'
                'local id = native.instrument("0x70001004", source)\n'
                'return id\n',
            )
            missing = Path(directory) / "missing.c"
            missing_args = self.parse("instrument", "0x70001004", str(missing))
            with mock.patch.object(cli, "exec_lua_file") as execute:
                with self.assertRaisesRegex(cli.CliError, "C source file not found"):
                    cli.command_native(missing_args)
                execute.assert_not_called()
        file_args = self.parse(
            "instrument-file", "0x70001008", '/data/local/tmp/"\\\ninst.c'
        )
        with mock.patch.object(cli, "exec_inline", return_value=32) as execute:
            self.assertEqual(cli.command_native(file_args), 32)
        execute.assert_called_once_with(
            file_args, "example.app",
            'return native.instrument_file("0x70001008", "/data/local/tmp/\\\"\\\\\\ninst.c")',
        )


class PluginTrustLockTest(unittest.TestCase):
    def test_clients_contend_and_nested_updates_release_after_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            fake_adb = Path(directory) / "adb"
            lock_path = str(Path(directory) / "trust.lock")
            fake_adb.write_text(
                "#!/usr/bin/env python3\n"
                "import fcntl, sys\n"
                f"lock = open({lock_path!r}, 'a')\n"
                "try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
                "except BlockingIOError:\n"
                " print('Plugin trust configuration is busy', flush=True); sys.exit(1)\n"
                "print('DEJAVU_PLUGIN_TRUST_READY', flush=True)\n"
                "sys.stdin.buffer.read()\n"
            )
            fake_adb.chmod(0o700)
            first = cli.build_parser().parse_args(["--adb", str(fake_adb), "status"])
            second = cli.build_parser().parse_args(["--adb", str(fake_adb), "status"])
            with mock.patch.dict(os.environ, {"ADB": str(fake_adb)}):
                with self.assertRaisesRegex(ValueError, "test operation"):
                    with cli.plugin_trust_lock(first):
                        with cli.plugin_trust_lock(first):
                            with self.assertRaisesRegex(cli.CliError, "busy"):
                                with cli.plugin_trust_lock(second):
                                    self.fail("second writer acquired a held lock")
                        raise ValueError("test operation")
                with cli.plugin_trust_lock(second):
                    self.assertTrue(second._plugin_trust_lock_held)
                self.assertFalse(first._plugin_trust_lock_held)
                self.assertFalse(second._plugin_trust_lock_held)


class RunnerTimeoutTest(unittest.TestCase):
    def test_timeout_stops_cli_descendants(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            heartbeat = root / "heartbeat"
            child_pid = root / "child.pid"
            child = root / "child.py"
            child.write_text(
                "import time\n"
                "from pathlib import Path\n"
                f"with Path({str(heartbeat)!r}).open('a', buffering=1) as stream:\n"
                "    while True:\n"
                "        stream.write('alive\\n')\n"
                "        time.sleep(0.02)\n"
            )
            fake_cli = root / "cli.py"
            fake_cli.write_text(
                "import subprocess, sys, time\n"
                "from pathlib import Path\n"
                f"child = subprocess.Popen([sys.executable, {str(child)!r}])\n"
                f"Path({str(child_pid)!r}).write_text(str(child.pid))\n"
                "time.sleep(60)\n"
            )
            runner = dejavu_mcp.DejavuRunner(cli_path=fake_cli, timeout=1.0)
            try:
                with self.assertRaisesRegex(dejavu_mcp.ToolFailure, "timed out"):
                    runner.run(["exec"])
                self.assertTrue(heartbeat.exists(), "descendant did not start")
                size = heartbeat.stat().st_size
                time.sleep(0.15)
                self.assertEqual(heartbeat.stat().st_size, size,
                                 "CLI descendant survived the MCP timeout")
            finally:
                if child_pid.exists():
                    try:
                        os.kill(int(child_pid.read_text()), signal.SIGKILL)
                    except ProcessLookupError:
                        pass

    def test_runner_preserves_output_and_command_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            fake_cli = Path(directory) / "cli.py"
            fake_cli.write_text("print('result')\n")
            runner = dejavu_mcp.DejavuRunner(cli_path=fake_cli)
            self.assertEqual(runner.run(["exec"]), "result")
            fake_cli.write_text("import sys\nprint('bad', file=sys.stderr)\nsys.exit(2)\n")
            with self.assertRaisesRegex(dejavu_mcp.ToolFailure, "bad"):
                runner.run(["exec"])


class ReplCliTest(unittest.TestCase):
    def test_repl_forwards_options_and_expands_history(self):
        args = cli.build_parser().parse_args([
            "repl", "-p", "example.app", "--timeout=12.5", "--wait=0",
            "--no-color", "--history=-weird-hist",
        ])
        with mock.patch.object(cli, "toolchain_env", return_value={}), \
                mock.patch.object(cli.subprocess, "Popen") as popen:
            popen.return_value.wait.return_value = 0
            self.assertEqual(cli.command_repl(args), 0)
        command = popen.call_args.args[0]
        self.assertIn("-i", command)
        self.assertIn("--timeout=12.5", command)
        self.assertIn("--wait=0.0", command)
        self.assertIn("--no-color", command)
        self.assertIn("--history=-weird-hist", command)

    def test_repl_rejects_invalid_wait(self):
        for value in ("-1", "nan", "inf", "-inf"):
            with self.subTest(value=value), mock.patch("sys.stderr", new_callable=io.StringIO):
                with self.assertRaises(SystemExit):
                    cli.build_parser().parse_args(["repl", f"--wait={value}"])

    def test_delegate_dejavuctl_waits_past_sigint_and_normalizes_signal_exit(self):
        args = cli.build_parser().parse_args(["repl", "-p", "example.app"])
        proc = mock.Mock()
        proc.wait.side_effect = [KeyboardInterrupt(), -signal.SIGTERM]
        proc.poll.return_value = None
        with mock.patch.object(cli, "toolchain_env", return_value={}), \
                mock.patch.object(cli, "_is_foreground_tty_pgrp", return_value=True), \
                mock.patch.object(cli.subprocess, "Popen", return_value=proc):
            rc = cli.command_repl(args)
        self.assertEqual(rc, 128 + signal.SIGTERM)
        proc.send_signal.assert_not_called()
        proc.kill.assert_not_called()


class RestartTargetTest(unittest.TestCase):
    def test_restart_target_uses_package_name_and_falls_back_when_pidof_empty(self):
        args = cli.build_parser().parse_args(["status"])
        adb_calls = []

        def fake_adb(_args, *cmd, **kwargs):
            adb_calls.append(cmd)
            return mock.Mock(returncode=1, stdout="", stderr="")

        with mock.patch.object(cli, "adb", side_effect=fake_adb), \
                mock.patch.object(cli, "root_shell", return_value=mock.Mock(returncode=1, stdout="")), \
                mock.patch.object(cli, "resolve_launcher_activity", return_value="com.demo.app/.Main") as resolve_mock, \
                mock.patch.object(cli.time, "sleep"):
            cli.restart_target(args, "com.demo.app:worker", None)

        self.assertIn(("shell", "am force-stop com.demo.app"), adb_calls)
        self.assertIn(("shell", "monkey -p com.demo.app -c android.intent.category.LAUNCHER 1"), adb_calls)
        resolve_mock.assert_called_once_with(args, "com.demo.app")
        self.assertIn(("shell", "am start -W -n com.demo.app/.Main"), adb_calls)


if __name__ == "__main__":
    unittest.main()
