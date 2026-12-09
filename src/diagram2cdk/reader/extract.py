"""Reads the services and arrows in an AWS architecture diagram.

Each pass sends all the validation problems back together so the reader can
fix them in one reply. The pipeline checks the services between the passes
and decides whether to stop.
"""

import pathlib
from collections.abc import Callable, Sequence

from diagram2cdk import config, llm
from diagram2cdk.reader import validate
from diagram2cdk.schema import SUPPORTED, Connection, Service

SHEET = config.DATA_DIR / "reference_sheet_15.png"
PASS1 = config.prompt("pass1.md")
PASS2 = config.prompt("pass2.md")
CORRECTION = config.prompt("correction.md")


class ExtractionError(Exception):
    """The reader's reply is still invalid after the corrections.

    Attributes:
        replies: Every reply from the failed pass, in order, so the pipeline
            can save them for diagnosis.
    """

    def __init__(self, message: str, replies: list[str]) -> None:
        super().__init__(message)
        self.replies = replies


def read_services(
    image: pathlib.Path, ask: llm.Ask
) -> tuple[list[Service], list[str]]:
    """Reads service types and labels in the first pass.

    The reference sheet shows the supported icons and their look-alikes.

    Args:
        image: The diagram to read.
        ask: The callable that sends the prompt and images to the reader.

    Returns:
        A tuple of the services with IDs assigned by the program and every
        reply from this pass in order.

    Raises:
        ExtractionError: The reply was still invalid after the corrections.
    """
    prompt = PASS1.substitute(types=", ".join(f'"{t}"' for t in SUPPORTED))
    return ask_until_valid(
        ask, prompt, [SHEET, image], validate.validate_services
    )


def read_connections(
    image: pathlib.Path, services: list[Service], ask: llm.Ask
) -> tuple[list[Connection], list[str]]:
    """Reads the arrows between the services in the second pass.

    The reader missed arrows when the reference sheet shared the request.
    This pass gets the diagram and the services listed as "- id: label",
    so the reader can refer to them by the IDs the program assigned.

    Args:
        image: The diagram to read.
        services: The services with the IDs and labels from the first pass.
        ask: The callable that sends the prompt and images to the reader.

    Returns:
        A tuple of the connections and every reply from this pass in order.

    Raises:
        ExtractionError: The reply was still invalid after the corrections.
    """
    no_label = "(no label)"
    listing = "\n".join(f"- {s.id}: {s.label or no_label}" for s in services)
    prompt = PASS2.substitute(services=listing)
    return ask_until_valid(
        ask,
        prompt,
        [image],
        lambda raw: validate.validate_connections(raw, services),
    )


def ask_until_valid[T](
    ask: llm.Ask,
    prompt: str,
    images: Sequence[pathlib.Path],
    check: Callable[[str], tuple[T | None, list[str]]],
) -> tuple[T, list[str]]:
    """Asks the reader and retries up to MAX_CORRECTIONS times.

    Args:
        ask: The callable that sends one request to the reader.
        prompt: The original prompt for this pass.
        images: The images to send, in the order the prompt describes them.
        check: Validates a reply and returns (result, []) or (None, errors).

    Returns:
        A tuple of the validated result and every reply in order.

    Raises:
        ExtractionError: The last reply is invalid. The error carries every
            reply from this pass.
    """
    replies = [ask(prompt, images)]
    result, errors = check(replies[-1])
    while result is None and len(replies) <= config.MAX_CORRECTIONS:
        # Each request starts fresh, so send the prompt and images again with
        # the last reply and the problems we found.
        retry = CORRECTION.substitute(
            prompt=prompt,
            reply=replies[-1],
            errors="\n".join(f"- {error}" for error in errors),
        )
        replies.append(ask(retry, images))
        result, errors = check(replies[-1])
    if result is None:
        problems = "; ".join(errors)
        raise ExtractionError(
            f"Still invalid after {len(replies)} replies: {problems}", replies
        )
    return result, replies
