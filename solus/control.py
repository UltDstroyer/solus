"""Explicit terminal-only CTX controls, separate from advisory chat.

No model or retrieved note can invoke these operations. There is no generic
command, shell, service name, or privilege escalation interface.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys

_UNIT = "context-switcher.service"
_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,95}\Z")


def slug(value):
    if not _SLUG.fullmatch(value):
        raise argparse.ArgumentTypeError("Expected a CTX slug (letters, digits and dashes)")
    return value


def parser():
    p = argparse.ArgumentParser(prog="solus control",
                                description="User-operated CTX controls, not AI tools")
    commands = p.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="list contexts")
    commands.add_parser("current", help="show active context")
    switch = commands.add_parser("switch", help="switch to an existing context")
    switch.add_argument("context", type=slug)
    commands.add_parser("status", help="show Context Switcher user service status")
    commands.add_parser("restart", help="restart only the Context Switcher user service")
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    if args.command in {"list", "current", "switch"}:
        executable = shutil.which("ctx")
        arguments = [args.command]
        if args.command == "switch":
            arguments.append(args.context)
            prompt = "Switch context (may run its existing lifecycle hooks)? Type yes: "
    else:
        executable = shutil.which("systemctl")
        arguments = ["--user", "--no-pager", args.command, _UNIT]
        if args.command == "restart":
            prompt = "Restart the Context Switcher user service? Type yes: "
    if executable is None:
        print("Required local command is not installed.", file=sys.stderr)
        return 1
    if args.command in {"switch", "restart"}:
        if not sys.stdin.isatty():
            print("This operation requires an interactive terminal.", file=sys.stderr)
            return 1
        try:
            if input(prompt).strip().casefold() != "yes":
                print("Cancelled.")
                return 0
        except (EOFError, KeyboardInterrupt):
            print("Cancelled.")
            return 1
    try:
        # The invoking terminal owns this process and sees the native output.
        # No subprocess output is sent to Ollama or saved as memory.
        return subprocess.run([executable, *arguments], check=False).returncode
    except (OSError, KeyboardInterrupt):
        print("Local control command did not complete.", file=sys.stderr)
        return 1
