import unittest
from unittest.mock import patch

from solus import control


class ControlTests(unittest.TestCase):
    def test_read_only_commands_use_fixed_arguments(self):
        for command, expected in (
            ("list", ["/usr/bin/ctx", "list"]),
            ("current", ["/usr/bin/ctx", "current"]),
            ("status", ["/usr/bin/systemctl", "--user", "--no-pager",
                        "status", "context-switcher.service"]),
        ):
            with self.subTest(command=command), \
                 patch.object(control.shutil, "which", side_effect=lambda name: "/usr/bin/" + name), \
                 patch.object(control.subprocess, "run") as run:
                run.return_value.returncode = 0
                self.assertEqual(control.main([command]), 0)
                run.assert_called_once_with(expected, check=False)

    def test_switch_and_restart_require_direct_confirmation(self):
        for argv, expected in (
            (["switch", "study"], ["/usr/bin/ctx", "switch", "study"]),
            (["restart"], ["/usr/bin/systemctl", "--user", "--no-pager",
                           "restart", "context-switcher.service"]),
        ):
            with self.subTest(argv=argv), \
                 patch.object(control.shutil, "which", side_effect=lambda name: "/usr/bin/" + name), \
                 patch.object(control.sys.stdin, "isatty", return_value=True), \
                 patch("builtins.input", side_effect=["no", "yes"]), \
                 patch.object(control.subprocess, "run") as run:
                run.return_value.returncode = 0
                self.assertEqual(control.main(argv), 0)
                run.assert_not_called()
                self.assertEqual(control.main(argv), 0)
                run.assert_called_once_with(expected, check=False)

    def test_no_noninteractive_restart_or_arbitrary_commands(self):
        with patch.object(control.shutil, "which", return_value="/usr/bin/systemctl"), \
             patch.object(control.sys.stdin, "isatty", return_value=False), \
             patch.object(control.subprocess, "run") as run:
            self.assertEqual(control.main(["restart"]), 1)
            for args in (["restart", "ollama.service"], ["switch", "--bad"],
                         ["switch", "a;pwd"], ["exec", "pwd"]):
                with self.assertRaises(SystemExit):
                    control.main(args)
            run.assert_not_called()
