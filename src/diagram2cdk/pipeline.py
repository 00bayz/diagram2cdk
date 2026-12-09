"""Turns an AWS diagram or architecture into a TypeScript CDK project.

Use run() to read an image or build() if you already have an Architecture.
The vision model reads the services first. We check the icons before asking
it to read the arrows. The code model writes the CDK, and the pipeline checks
and packages it. We run the models one at a time to stay within memory.

Each run gets a folder so the app can show it again later. When a service is
unsupported, the icon check disagrees, or the code still fails its checks,
the result says what happened so the user can decide what to do next.
A stop is a normal result, not an exception; exceptions are for real faults,
like a server that doesn't start.
"""

import dataclasses
import datetime
import json
import logging
import pathlib
import shutil
from typing import Literal

from diagram2cdk import config, llm, render
from diagram2cdk.reader import extract, icons
from diagram2cdk.schema import SUPPORTED, Architecture, Connection
from diagram2cdk.writer import cdk, graph, write
from diagram2cdk.writer.names import construct_id

log = logging.getLogger(__name__)

OUT = config.PROJECT_ROOT / "out"
RESULT = "result.json"

Status = Literal["generated", "unsupported", "icon_mismatch", "writer_failed"]


@dataclasses.dataclass(frozen=True)
class Result:
    """What a run produced and where to find it.

    Attributes:
        status: How the run ended.
        message: A short explanation of the outcome for the user.
        run_dir: The folder holding this run's files.
        report: The Markdown explanation of what was read, how it was built
            and which checks ran, as far as the run got.
        arch: The architecture we read or were given, if available. A run
            that stops in pass 1 has services only.
        diagram: The path to the redrawn reading, if it was drawn.
        project_zip: The path to the CDK project ZIP, if it was packaged.
    """

    status: Status
    message: str
    run_dir: pathlib.Path
    report: str
    arch: Architecture | None = None
    diagram: pathlib.Path | None = None
    project_zip: pathlib.Path | None = None


def run(image: pathlib.Path, out: pathlib.Path = OUT) -> Result:
    """Reads a diagram and builds the CDK project if the run can go ahead.

    Args:
        image: The diagram image to read.
        out: The folder in which to create this run's folder.

    Returns:
        The build result, or a saved result explaining why the reading
        stopped before the code model ran.

    Raises:
        extract.ExtractionError: The reader's reply is still invalid after
            the correction attempts.
        llm.ServerError: The reader or writer server could not start.
        ValueError: The image can't be read.
    """
    run_dir = _new_run_dir(out)
    shutil.copy(image, run_dir / f"input{image.suffix}")
    reader = llm.asker(llm.READER)
    replies: list[str] = []
    try:
        with llm.running(llm.READER):
            services, more = extract.read_services(image, reader)
            replies += more
            check = icons.check(image, services)
            # Save what the icon check saw, even if we stop before the arrows.
            render.annotate(image, check.icons, run_dir / "icons")
            if any(s.type == "unsupported" for s in services):
                arch = Architecture(services=services, connections=[])
                return _unsupported(arch, run_dir, check)
            if check.status == "disagree":
                return _stop(
                    "icon_mismatch",
                    f"{check.message} (icons.png shows what the icon check "
                    "found.)",
                    Architecture(services=services, connections=[]),
                    run_dir,
                    check,
                )
            connections, more = extract.read_connections(
                image, services, reader
            )
            replies += more
    except extract.ExtractionError as e:
        replies += e.replies
        raise
    finally:
        # Keep the reader's replies even on a stop or an extraction error.
        separator = "\n\n----- next reply -----\n\n"
        (run_dir / "model_replies.txt").write_text(separator.join(replies))
    arch = Architecture(services=services, connections=connections)
    return build(arch, run_dir, check)


def build(
    arch: Architecture,
    run_dir: pathlib.Path | None = None,
    check: icons.Check | None = None,
) -> Result:
    """Writes, checks and packages the CDK project for an architecture.

    Args:
        arch: The architecture read by run() or supplied directly.
        run_dir: An existing run folder, or None to create one under out/.
        check: The icon check from run(), if the build started with an image.

    Returns:
        The saved result. If the code still fails its checks, the ZIP
        contains the last attempt and the report explains what went wrong.

    Raises:
        llm.ServerError: The writer server could not start.
    """
    run_dir = run_dir or _new_run_dir(OUT)
    (run_dir / "architecture.json").write_text(arch.model_dump_json(indent=2))
    if any(s.type == "unsupported" for s in arch.services):
        return _unsupported(arch, run_dir, check)
    arrows = graph.classify(arch)
    with llm.running(llm.WRITER):
        written = write.write(arch, arrows, llm.asker(llm.WRITER))
    _save_rounds(written, run_dir / "writer")
    if written.template is not None:
        template = json.dumps(written.template, indent=1)
        (run_dir / "template.json").write_text(template)
    # Package the last attempt even when it fails so the user can inspect it.
    project = cdk.package(written.stack_ts, run_dir)
    project_zip = pathlib.Path(
        shutil.make_archive(str(project), "zip", project)
    )
    diagram = render.draw(arch, arrows, run_dir / "diagram")
    not_built = sum(a.status == "not_found" for a in arrows)
    # Round 0 is the first draft. The later attempts are fix rounds.
    rounds = len(written.attempts) - 1
    if written.status == "passed":
        status: Status = "generated"
        message = (
            f"Generated a CDK project for {len(arch.services)} services and "
            f"{len(arrows) - not_built} arrows ({_rounds(rounds)})."
        )
        if not_built:
            message += (
                f" {not_built} arrows were not built; please check the "
                "design (see the report)."
            )
    else:
        status = "writer_failed"
        problems = "; ".join(written.attempts[-1].problems[:5])
        message = (
            f"The generated code still has problems after {_rounds(rounds)} "
            f"({written.status}): {problems}. The last attempt is in the "
            "project, but it doesn't pass the checks yet."
        )
    report = _report(f"{status}: {message}", arch, check, arrows, written)
    return save(
        Result(status, message, run_dir, report, arch, diagram, project_zip)
    )


def save(result: Result) -> Result:
    """Writes the report and result.json so the app can reopen the run.

    Args:
        result: The result to save in its existing run folder.

    Returns:
        The same result, so a run can end with `return save(...)`.
    """
    run_dir = result.run_dir
    (run_dir / "report.md").write_text(result.report, encoding="utf-8")
    saved = {
        "status": result.status,
        "message": result.message,
        # Use filenames so the saved result still works if the folder moves.
        "diagram": result.diagram and result.diagram.name,
        "project_zip": result.project_zip and result.project_zip.name,
    }
    (run_dir / RESULT).write_text(json.dumps(saved, indent=2))
    log.info("%s -> %s", result.status, run_dir)
    return result


def load(run_dir: pathlib.Path) -> Result:
    """Loads a saved result from its run folder.

    Args:
        run_dir: The folder containing result.json and report.md.

    Returns:
        The result with file paths based on the folder's current location.

    Raises:
        FileNotFoundError: The result file or report is missing.
    """
    saved = json.loads((run_dir / RESULT).read_text())
    arch_file = run_dir / "architecture.json"
    arch = None
    if arch_file.exists():
        arch = Architecture.model_validate_json(arch_file.read_text())
    diagram, project_zip = (
        run_dir / saved[key] if saved[key] else None
        for key in ("diagram", "project_zip")
    )
    report = (run_dir / "report.md").read_text(encoding="utf-8")
    return Result(
        saved["status"],
        saved["message"],
        run_dir,
        report,
        arch,
        diagram,
        project_zip,
    )


def _unsupported(
    arch: Architecture, run_dir: pathlib.Path, check: icons.Check | None
) -> Result:
    """Saves a stop that names the unsupported services."""
    services = arch.services
    found = [s.label or s.id for s in services if s.type == "unsupported"]
    names, supported = ", ".join(found), ", ".join(SUPPORTED)
    message = (
        "This diagram likely includes a service that is not supported: "
        f"{len(found)} icons were read as unsupported ({names}). "
        f"Supported services: {supported}."
    )
    return _stop("unsupported", message, arch, run_dir, check)


def _stop(
    status: Status,
    message: str,
    arch: Architecture,
    run_dir: pathlib.Path,
    check: icons.Check | None,
) -> Result:
    """Saves what we read and why the run stopped before writing CDK."""
    (run_dir / "architecture.json").write_text(arch.model_dump_json(indent=2))
    report = _report(f"Stopped ({status}): {message}", arch, check)
    return save(Result(status, message, run_dir, report, arch))


def _report(
    header: str,
    arch: Architecture,
    check: icons.Check | None,
    arrows: list[graph.Arrow] | None = None,
    written: write.Written | None = None,
) -> str:
    """Builds the explanation from the reading and the pipeline's checks.

    Every line is something the program decided or checked, not the model's
    account of its own work, so the user can see what we asked for and what
    still needs work.
    """
    lines = [f"# {header}", "", "## What was read", ""]
    lines += ["| Service | Type | Label | Construct |", "|---|---|---|---|"]
    for s in arch.services:
        cid = construct_id(s) if s.type in SUPPORTED else "(not built)"
        lines.append(f"| {s.id} | {s.type} | {s.label} | {cid} |")
    if check is not None:
        lines += ["", f"Icon check: **{check.status}**. {check.message}"]
    for a in arrows or []:
        if a.status == "valid":
            if "## How each arrow is built" not in lines:
                lines += ["", "## How each arrow is built", ""]
            lines.append(f"- {_arrow(a.connection)}: {a.hint}")
    not_found = [a for a in arrows or [] if a.status == "not_found"]
    if not_found:
        lines += ["", "## Please check the design", ""]
        lines += [f"- {_arrow(a.connection)}: {a.hint}" for a in not_found]
    if written is not None:
        lines += ["", "## Verification", ""]
        lines += [f"- {line}" for line in write.summary(written).splitlines()]
        if written.status == "passed":
            lines.append(
                "- Passed: cdk synth, construct ids, every arrow checked in "
                "the CloudFormation template, no physical names."
            )
        else:
            lines += [f"  - {p}" for p in written.attempts[-1].problems]
    return "\n".join(lines) + "\n"


def _rounds(n: int) -> str:
    """Formats a fix count, e.g. "1 fix round" or "2 fix rounds"."""
    return f"{n} fix round" + ("" if n == 1 else "s")


def _arrow(c: Connection) -> str:
    """Formats a report arrow, e.g. jobs -> work ('triggers')."""
    label = f" ('{c.label}')" if c.label else ""
    return f"{c.source} -> {c.target}{label}"


def _save_rounds(written: write.Written, folder: pathlib.Path) -> None:
    """Saves each attempt's prompt, code and problems for later inspection."""
    folder.mkdir()
    for n, a in enumerate(written.attempts):
        (folder / f"round_{n}_prompt.txt").write_text(a.prompt)
        (folder / f"round_{n}.ts").write_text(a.stack_ts)
        (folder / f"round_{n}_problems.txt").write_text("\n".join(a.problems))


def _new_run_dir(out: pathlib.Path) -> pathlib.Path:
    """Creates a timestamped run folder with a suffix if the name is taken."""
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir, n = out / stamp, 1
    while run_dir.exists():
        n += 1
        run_dir = out / f"{stamp}-{n}"
    run_dir.mkdir(parents=True)
    return run_dir
