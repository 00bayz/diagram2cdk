"""Formats, synthesizes, lints and packages generated CDK stacks.

We write each draft to cdk_base/lib/stack.ts and reuse the dependencies
already installed there. That saves an install for every run, and the
shared stack file is why runs take turns.
"""

import json
import pathlib
import re
import shutil
import subprocess

from diagram2cdk import config

STACK = config.CDK_BASE / "lib" / "stack.ts"
TEMPLATE = config.CDK_BASE / "cdk.out" / "GeneratedStack.template.json"
TIMEOUT_S = 300  # Per command, including the compile during synth.
ANSI = re.compile(r"\x1b\[[0-9;]*m")  # Color codes from tool output.


def fix(stack_ts: str) -> str:
    """Formats the stack with gts fix.

    Args:
        stack_ts: The draft TypeScript stack.

    Returns:
        The stack as left by gts fix. If formatting fails, the writer can
        still run synth and pass along the compiler's errors.
    """
    STACK.write_text(stack_ts)
    _npx("gts", "fix", "lib/stack.ts")
    return STACK.read_text()


def synth(stack_ts: str) -> tuple[dict | None, str]:
    """Compiles the stack and reads its synthesized CloudFormation template.

    The app command in cdk.json runs tsc before starting the CDK app, so
    one synth call checks compilation as well.

    Args:
        stack_ts: The stack to synthesize.

    Returns:
        A tuple of the CloudFormation template and the tool log. The
        template is None if synthesis failed.
    """
    STACK.write_text(stack_ts)
    # Clear the old template so we only read output from this invocation.
    TEMPLATE.unlink(missing_ok=True)
    ok, log = _npx("cdk", "synth", "--quiet", "--no-notices")
    if not ok:
        return None, log
    return json.loads(TEMPLATE.read_text()), log


def lint(stack_ts: str) -> tuple[bool, str]:
    """Checks Google TypeScript style with gts lint.

    The writer reports lint separately from its synthesis and template
    checks.

    Args:
        stack_ts: The stack to lint.

    Returns:
        A tuple containing the lint result as a boolean and the tool output.
    """
    STACK.write_text(stack_ts)
    return _npx("gts", "lint", "lib/stack.ts")


def package(stack_ts: str, out_dir: pathlib.Path) -> pathlib.Path:
    """Copies the CDK project and stack into the run folder.

    The copy skips the installed dependencies and synth output. It keeps
    the package files for a fresh npm ci.

    Args:
        stack_ts: The stack to include in the copy.
        out_dir: The run folder in which to create cdk_project.

    Returns:
        The path to the copied project.
    """
    STACK.write_text(stack_ts)
    project = out_dir / "cdk_project"
    shutil.copytree(
        config.CDK_BASE,
        project,
        ignore=shutil.ignore_patterns("node_modules", "cdk.out"),
    )
    return project


def _npx(*args: str) -> tuple[bool, str]:
    """Runs an npm tool in the shared CDK project.

    Args:
        *args: The tool name and its command-line arguments.

    Returns:
        A tuple of whether the command succeeded and its combined output.
        A timeout reports failure and includes the command that timed out.
    """
    try:
        proc = subprocess.run(
            ["npx", *args],
            cwd=config.CDK_BASE,
            capture_output=True,
            text=True,
            check=False,
            timeout=TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        command = " ".join(args)
        return False, f"npx {command} did not finish in {TIMEOUT_S} s"
    # Strip terminal colors so the tool output is readable in model prompts.
    return proc.returncode == 0, ANSI.sub("", proc.stdout + proc.stderr)
