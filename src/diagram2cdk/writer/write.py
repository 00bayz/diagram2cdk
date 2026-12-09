"""Writes and checks a TypeScript CDK stack.

The model writes the constructor body. We add the class and imports so
the stack uses the same aliases as the prompt. Each attempt runs through
gts fix and cdk synth before we check the template against the reading.
The model gets the problems back and can try again, up to MAX_FIX_ROUNDS
times. If the feedback repeats, we stop early.
"""

import dataclasses
import re
import time
from typing import Literal

from diagram2cdk import config, llm
from diagram2cdk.schema import Architecture
from diagram2cdk.writer import cdk, checks, graph, reference
from diagram2cdk.writer.names import MODULES

WRITER = config.prompt("writer.md")
REFERENCE = config.prompt("reference.md")
FIX = config.prompt("fix.md")

STACK = """\
{imports}
import {{Construct}} from 'constructs';

/** Infrastructure generated from an AWS architecture diagram. */
export class GeneratedStack extends cdk.Stack {{
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {{
    super(scope, id, props);

{body}
  }}
}}
"""


@dataclasses.dataclass(frozen=True)
class Attempt:
    """One round of writing and checking the stack.

    Attributes:
        prompt: The prompt sent to the model for this round.
        stack_ts: The full stack after gts fix.
        stage: The check that stopped the round, or "passed".
        problems: The findings to send back to the model.
        model_s: The time spent waiting for the model's reply, in seconds.
    """

    prompt: str
    stack_ts: str
    stage: Literal["synth", "ids", "meaning", "passed"]
    problems: list[str]
    model_s: float


@dataclasses.dataclass(frozen=True)
class Written:
    """The writer's outcome, last stack and record of every attempt.

    Attributes:
        status: "passed" if the stack passed its checks, "stuck" if
            feedback repeated, or "failed" if the fix rounds ran out.
        stack_ts: The stack from the last attempt.
        template: The last attempt's CloudFormation template, or None if
            synthesis failed.
        attempts: Every attempt, starting with the first draft.
        lint_ok: True when gts lint ran and passed. Lint is reported
            separately from the writer's checks.
        lint_log: The output from gts lint, if it ran.
    """

    status: Literal["passed", "failed", "stuck"]
    stack_ts: str
    template: dict | None
    attempts: list[Attempt]
    lint_ok: bool = False
    lint_log: str = ""


def write(
    arch: Architecture,
    arrows: list[graph.Arrow],
    ask: llm.Ask,
    *,
    use_reference: bool = True,
) -> Written:
    """Writes a stack and gives the model a chance to fix failed checks.

    Args:
        arch: The architecture, with supported services only.
        arrows: The classified arrows from graph.classify().
        ask: The callable that sends a prompt to the code model.
        use_reference: Whether to include CDK declaration excerpts. Without
            them, the writer passed 4 of 6 diagrams; with them, 6 of 6.

    Returns:
        The last stack and its outcome, including every attempt.
    """
    seen: set[reference.Wanted] = set()
    base = first_prompt(arch, arrows, seen if use_reference else None)
    prompt, previous = base, None
    attempts: list[Attempt] = []
    template = None
    # The first draft uses the base prompt. The limit counts the fixes.
    for _ in range(config.MAX_FIX_ROUNDS + 1):
        start = time.monotonic()
        body = body_of(ask(prompt, []))
        model_s = time.monotonic() - start
        stack_ts = cdk.fix(wrap(body))
        template, log = cdk.synth(stack_ts)
        stage, problems, feedback = _judge(
            template, log, stack_ts, arch, arrows, seen, use_reference
        )
        attempts.append(Attempt(prompt, stack_ts, stage, problems, model_s))
        if stage == "passed":
            lint_ok, lint_log = cdk.lint(stack_ts)
            return Written(
                "passed", stack_ts, template, attempts, lint_ok, lint_log
            )
        if feedback == previous:
            return Written("stuck", stack_ts, template, attempts)
        previous = feedback
        # Send the original requirements with just the latest draft and
        # feedback so the earlier rounds don't pile up in the prompt.
        prompt = FIX.substitute(prompt=base, body=body, feedback=feedback)
    return Written("failed", attempts[-1].stack_ts, template, attempts)


def first_prompt(
    arch: Architecture,
    arrows: list[graph.Arrow],
    seen: set[reference.Wanted] | None,
) -> str:
    """Builds the first prompt from the architecture and its arrow hints.

    Args:
        arch: The architecture to build.
        arrows: The classified arrows, including the ones to leave out.
        seen: The type lookups already requested. Updated as we look up
            declarations. Pass None to leave out the API reference.

    Returns:
        The prompt for the first attempt.
    """
    ids = checks.expected_ids(arch, arrows)
    construct_ids = "\n".join(
        f'- {s.id} ({s.type}, "{s.label}"): {cid}' for cid, s in ids.items()
    )
    imports = "\n".join(
        f"import * as {alias} from 'aws-cdk-lib/{module}';"
        for alias, module in MODULES.items()
    )

    def line(a: graph.Arrow) -> str:
        c = a.connection
        return f"- {c.source} -> {c.target} ('{c.label}'): {a.hint}"

    valid = [line(a) for a in arrows if a.status == "valid"]
    not_built = [line(a) for a in arrows if a.status == "not_found"]
    text = WRITER.substitute(
        architecture=arch.model_dump_json(indent=2),
        construct_ids=construct_ids,
        imports=imports,
        not_built="\n".join(not_built) or "(none)",
        arrows="\n".join(valid) or "(none)",
    )
    if seen is not None:
        declarations = reference.for_architecture(arch, arrows, seen)
        text += "\n" + REFERENCE.substitute(declarations=declarations)
    return text


def body_of(reply: str) -> str:
    """Pulls the constructor body out of the model's reply.

    The model sometimes sends a code fence or a whole class. Keep the body
    so we can put it into our own stack.
    """
    fenced = re.search(r"```(?:typescript|ts)?\n(.*?)```", reply, re.DOTALL)
    code = fenced.group(1) if fenced else reply
    if "super(" in code:
        code = code.split("super(", 1)[1].split("\n", 1)[1]
        code = code.rstrip().removesuffix("}").rstrip().removesuffix("}")
    lines = [
        line
        for line in code.splitlines()
        if not line.lstrip().startswith("import ")
    ]
    pad = min(
        (len(line) - len(line.lstrip()) for line in lines if line.strip()),
        default=0,
    )
    return "\n".join(line[pad:] for line in lines)


def wrap(body: str) -> str:
    """Wraps the constructor body in a complete stack file.

    The class extends cdk.Stack, so it always needs the cdk import. The
    other imports come from the aliases used in the body.
    """
    imports = "\n".join(
        f"import * as {alias} from 'aws-cdk-lib/{module}';"
        for alias, module in MODULES.items()
        if alias == "cdk" or re.search(rf"\b{alias}\.", body)
    )
    indented = "\n".join(
        "    " + line if line.strip() else ""
        for line in body.strip("\n").splitlines()
    )
    return STACK.format(imports=imports, body=indented)


def _judge(
    template: dict | None,
    log: str,
    stack_ts: str,
    arch: Architecture,
    arrows: list[graph.Arrow],
    seen: set[reference.Wanted],
    use_reference: bool,
) -> tuple[Literal["synth", "ids", "meaning", "passed"], list[str], str]:
    """Checks one attempt and prepares feedback for the next one.

    Returns:
        A tuple of the check stage, problems and feedback for the model.
        A passing attempt has an empty list of problems and no feedback.
    """
    if template is None:
        errors = checks.error_lines(log, stack_ts)
        feedback = "`cdk synth` failed:\n" + errors
        where = reference.where_exported(errors)
        if where:
            feedback += "\n\nWhere these names live:\n" + where
        more = reference.for_errors(errors, seen) if use_reference else ""
        if more:
            feedback += f"\n\nMore of the API reference:\n```ts\n{more}\n```"
        return "synth", errors.splitlines(), feedback
    # Check the construct IDs first because the template checks use them
    # to work out which service owns each resource.
    problems = checks.construct_ids(template, arch, arrows)
    stage: Literal["ids", "meaning"] = "ids"
    if not problems:
        stage = "meaning"
        problems = checks.meaning(template, arch, arrows)
        problems += checks.names_and_shortcuts(template, stack_ts)
    if not problems:
        return "passed", [], ""
    feedback = (
        "The code compiles, but checking the synthesized template against "
        "the architecture found:\n" + "\n".join(f"- {p}" for p in problems)
    )
    return stage, problems, feedback


def summary(written: Written) -> str:
    """Formats the attempts, outcome and lint result for the report."""
    rounds = [
        f"round {n}: {a.stage}, {len(a.problems)} problems, "
        f"model {a.model_s:.0f} s"
        for n, a in enumerate(written.attempts)
    ]
    lint = "passes" if written.lint_ok else "has findings (not blocking)"
    return "\n".join([*rounds, f"{written.status}; gts lint {lint}"])
