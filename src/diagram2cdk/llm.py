"""Runs the local reader and writer and sends them chat requests.

The vision reader and code writer expose the same OpenAI chat API, so
ask() works with both. When the pipeline starts its own servers, it stops
the reader before starting the writer to free its memory.
"""

import base64
import contextlib
import dataclasses
import functools
import json
import logging
import mimetypes
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections.abc import Callable, Iterator, Sequence
from typing import IO

import openai
from openai.types.chat import (
    ChatCompletionContentPartImageParam,
    ChatCompletionContentPartParam,
)

from diagram2cdk import config

log = logging.getLogger(__name__)

# The reader and writer only take this callable: a prompt and images in,
# the reply text out. They don't need to know which server answers.
Ask = Callable[[str, Sequence[pathlib.Path]], str]


@dataclasses.dataclass(frozen=True)
class Model:
    """A local model behind an OpenAI-compatible server.

    Attributes:
        name: The short name used in logs, usually "reader" or "writer".
        path: The weights folder, also sent as the model ID in requests.
        port: The local port for this model's server.
        server: The Python module to start with python -m.
    """

    name: str
    path: pathlib.Path
    port: int
    server: str

    @property
    def base_url(self) -> str:
        """The local address of the server's OpenAI-compatible API."""
        return f"http://{config.HOST}:{self.port}/v1"


READER = Model(
    "reader", config.READER_MODEL, config.READER_PORT, "mlx_vlm.server"
)
WRITER = Model(
    "writer", config.WRITER_MODEL, config.WRITER_PORT, "mlx_lm.server"
)


class ServerError(Exception):
    """The model server could not start or become ready."""


def ask(model: Model, prompt: str, images: Sequence[pathlib.Path] = ()) -> str:
    """Sends one chat request to the model's local server.

    Args:
        model: The model to ask.
        prompt: The text to send first in the message.
        images: Images to send after the text, in the given order.

    Returns:
        The reply text, or an empty string if the model returned no text.
    """
    content: list[ChatCompletionContentPartParam] = [
        {"type": "text", "text": prompt}
    ]
    content += [_image_part(image) for image in images]
    client = openai.OpenAI(base_url=model.base_url, api_key="local")
    start = time.monotonic()
    # Use the same path as the startup command so the server can reuse the
    # model it loaded. A different spelling can make it load the weights again.
    response = client.chat.completions.create(
        model=str(model.path),
        messages=[{"role": "user", "content": content}],
        temperature=config.TEMPERATURE,
        max_tokens=config.MAX_TOKENS,
    )
    log.info("%s answered in %.0f s", model.name, time.monotonic() - start)
    return response.choices[0].message.content or ""


def asker(model: Model) -> Ask:
    """Binds a model so callers can pass just a prompt and images."""
    return functools.partial(ask, model)


def _image_part(image: pathlib.Path) -> ChatCompletionContentPartImageParam:
    """Builds an image message part with a base64 data URL."""
    mime = mimetypes.guess_type(image.name)[0] or "image/png"
    data = base64.b64encode(image.read_bytes()).decode()
    return {
        "type": "image_url",
        "image_url": {"url": f"data:{mime};base64,{data}"},
    }


@contextlib.contextmanager
def running(model: Model) -> Iterator[None]:
    """Makes a local model server available for a with block.

    Reuse a ready server on the configured port and leave it running after
    the block. If we start the server, stop it when the block exits, even
    on an error or Ctrl-C. That frees memory for the next model.

    Args:
        model: The local model to make available.

    Raises:
        ServerError: The model folder is missing, or the new server exits
            or fails to become ready in time.
    """
    if _ready(model):
        log.info(
            "Using the %s server already on port %d", model.name, model.port
        )
        yield
        return
    # A bad model path makes mlx_lm.server keep answering /health with 503.
    # Check the folder first so a bad path fails before the wait.
    if not model.path.is_dir():
        raise ServerError(f"No {model.name} model at {model.path}")
    # Use the pipeline's Python so the server can find the same packages.
    command = [sys.executable, "-m", model.server, "--model", str(model.path)]
    command += ["--host", config.HOST, "--port", str(model.port)]
    # When MLX loads Homebrew's open-mpi, MPI opens extra ports on all
    # interfaces. Give MLX an unavailable library name so this local
    # server skips MPI.
    env = os.environ | {"MLX_MPI_LIBNAME": "disabled"}
    # Send logs to a file so the server can keep writing while we wait.
    # A pipe fills up if nobody is reading it and blocks the server.
    with tempfile.TemporaryFile() as server_log:
        process = subprocess.Popen(
            command, env=env, stdout=server_log, stderr=subprocess.STDOUT
        )
        try:
            _wait_until_ready(model, process, server_log)
            yield
        finally:
            process.terminate()
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            log.info("Stopped the %s server", model.name)


def _ready(model: Model) -> bool:
    """Checks whether the model server is ready to answer chat requests.

    mlx_lm.server returns 503 from /health until the model is ready.
    mlx_vlm.server can return 200 earlier, so check its model_ready flag
    before sending a chat request.
    """
    url = f"http://{config.HOST}:{model.port}/health"
    try:
        with urllib.request.urlopen(url, timeout=2) as response:
            body = response.read()
    # Refused while starting, a timeout, or an HTTP error like 503 all mean
    # the server isn't ready yet.
    except OSError:
        return False
    try:
        status = json.loads(body)
    except ValueError:
        return True  # A successful plain-text health response is enough.
    return not (isinstance(status, dict) and status.get("model_ready") is False)


def _wait_until_ready(
    model: Model, process: subprocess.Popen[bytes], server_log: IO[bytes]
) -> None:
    """Waits until the newly started server is ready.

    Args:
        model: The model whose server is starting.
        process: The server process, checked for an early exit.
        server_log: The file capturing the server's output.

    Raises:
        ServerError: The server exited or took too long to become ready.
            The message includes the last lines of its log.
    """
    log.info("Starting the %s server (%s)", model.name, model.path.name)
    start = time.monotonic()
    while time.monotonic() - start < config.SERVER_START_TIMEOUT_S:
        if process.poll() is not None:
            raise ServerError(
                f"The {model.name} server exited with code "
                f"{process.returncode}:\n{_tail(server_log)}"
            )
        if _ready(model):
            log.info(
                "%s server ready after %.0f s",
                model.name,
                time.monotonic() - start,
            )
            return
        time.sleep(1)
    raise ServerError(
        f"The {model.name} server was not ready after "
        f"{config.SERVER_START_TIMEOUT_S} s:\n{_tail(server_log)}"
    )


def _tail(server_log: IO[bytes], lines: int = 20) -> str:
    """Returns the last lines of the server's log for a startup error."""
    fd = server_log.fileno()
    # Read from the start without moving the server's file position while
    # it may still be writing.
    text = os.pread(fd, os.fstat(fd).st_size, 0).decode(errors="replace")
    return "\n".join(text.splitlines()[-lines:])
