"""Paths and settings for the local reader, writer and CDK project."""

import pathlib
import string

# With uv's editable install, this file stays under src/diagram2cdk.
# Find the project from here so paths work when the app starts elsewhere.
PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[2]
MODELS_DIR = PROJECT_ROOT / "models"
CDK_BASE = PROJECT_ROOT / "cdk_base"

# The prompts and reference data travel with the Python package.
PACKAGE_DIR = pathlib.Path(__file__).resolve().parent
PROMPTS_DIR = PACKAGE_DIR / "prompts"
DATA_DIR = PACKAGE_DIR / "data"


def prompt(name: str) -> string.Template:
    """Loads a prompt template from the package.

    The prompts use $name placeholders so JSON examples can keep their
    braces.
    """
    return string.Template((PROMPTS_DIR / name).read_text())


HOST = "127.0.0.1"  # Bind the app and model servers to this machine.

# Vision reader for the diagram image.
READER_MODEL = MODELS_DIR / "Qwen3.5-9B-MLX-8bit"
READER_PORT = 8080

# Code writer for the CDK stack.
WRITER_MODEL = MODELS_DIR / "Qwen3-Coder-30B-A3B-Instruct-6bit"
WRITER_PORT = 8081

# Give the 24.8 GB writer time to load from a cold disk.
SERVER_START_TIMEOUT_S = 300

# Settings for model requests and retries.
TEMPERATURE = 0.0  # Reduce variation between runs.
# The servers' defaults (2048 for the reader, 512 for the writer) would cut
# off longer JSON and TypeScript replies.
MAX_TOKENS = 4000
MAX_CORRECTIONS = 2  # Reader retries per pass after an invalid reply.
MAX_FIX_ROUNDS = 3  # Writer retries after the first draft.
