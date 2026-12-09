"""Gradio demo for turning an AWS diagram into a TypeScript CDK project.

Start it with `uv run diagram2cdk-app` and open http://127.0.0.1:7860.
Pick an example or upload a diagram, then click Run. Recent runs opens
the saved outputs so you can show a result without running the models again.

The pipeline starts and stops the model servers. This runs one diagram at a
time because runs share cdk_base/ and only one model fits comfortably in memory.
"""

import dataclasses
import datetime
import hashlib
import logging
import pathlib

import gradio as gr

from diagram2cdk import catalog, config, llm, pipeline
from diagram2cdk.reader import extract
from diagram2cdk.schema import SUPPORTED
from diagram2cdk.writer import graph

TITLE = "AWS Architecture Diagram to CDK"
PORT = 7860
MAX_UPLOADS = 6
OUTCOMES = {
    "generated": "Success",
    "unsupported": "Stopped: unsupported service",
    "icon_mismatch": "Stopped: icon mismatch",
    "writer_failed": "Failed: the code still has errors",
}

Outputs = tuple[str, str | None, str | None, str | None, str, str | None]


@dataclasses.dataclass(frozen=True)
class SavedRun:
    """A finished run that started from a diagram image.

    Attributes:
        run_dir: The folder with the saved result.
        image: The input image copied into the run folder.
        name: The example's catalog name, or "Uploaded diagram".
        known: Whether the input matches an example image.
        status: The outcome recorded by the pipeline.
    """

    run_dir: pathlib.Path
    image: pathlib.Path
    name: str
    known: bool
    status: pipeline.Status

    @property
    def label(self) -> str:
        """The diagram's name, start time and outcome in the dropdown."""
        outcome = OUTCOMES[self.status]
        return f"{self.name} · {started(self.run_dir)} · {outcome}"


def process(image_path: str | None) -> Outputs:
    """Runs the pipeline for the diagram selected on the page.

    Args:
        image_path: The image in the upload box, or None if it's empty.

    Returns:
        The six page outputs described in outputs().

    Raises:
        gr.Error: The upload box is empty, a model server failed, the
            reader's reply stayed invalid after the corrections, or the
            image can't be read.
    """
    if image_path is None:
        raise gr.Error("Upload a diagram image first, or click one below.")
    try:
        result = pipeline.run(pathlib.Path(image_path))
    except (extract.ExtractionError, llm.ServerError, ValueError) as e:
        raise gr.Error(str(e)) from e
    if result.status != "generated":
        gr.Warning(result.message)
    return outputs(result)


def outputs(result: pipeline.Result, note: str = "") -> Outputs:
    """Formats a pipeline result for the page.

    Args:
        result: A live or a saved run.
        note: Markdown shown before the status, usually the saved run's date.

    Returns:
        A tuple of the status text, path to the icon check image, path to
        the redrawn diagram, stack.ts contents, report and project ZIP path.
        The images, code and ZIP are None when unavailable.
    """
    outcome = OUTCOMES[result.status]
    icons = result.run_dir / "icons.png"
    stack = result.run_dir / "cdk_project" / "lib" / "stack.ts"
    return (
        f"{note}**{outcome}.** {result.message}",
        str(icons) if icons.exists() else None,
        str(result.diagram) if result.diagram else None,
        stack.read_text() if stack.exists() else None,
        result.report,
        str(result.project_zip) if result.project_zip else None,
    )


def replay(run_dir: str | None) -> tuple[str | None, *Outputs]:
    """Shows a saved run on the page.

    Args:
        run_dir: The folder selected under Recent runs.

    Returns:
        The input image path (or None), followed by the six page outputs.
        The status includes the saved run's start time.

    Raises:
        gr.Error: A saved run was not selected.
    """
    if not run_dir:
        raise gr.Error("Pick a saved run first.")
    run = pathlib.Path(run_dir)
    image = _input(run)
    note = f"*Saved run from {started(run)}.* "
    return (str(image) if image else None, *outputs(pipeline.load(run), note))


def saved_runs(out: pathlib.Path = pipeline.OUT) -> list[SavedRun]:
    """Returns the latest finished run of each diagram, newest first.

    A run needs both result.json and an input image to appear in the list.

    Args:
        out: The folder containing the run folders.
    """
    names = {_digest(d.image): d.name for d in catalog.load()}
    folders = [p for p in out.iterdir() if p.is_dir()] if out.is_dir() else []
    seen: set[str] = set()
    runs = []
    # The timestamp comes first, so a reverse sort starts with the newest runs.
    for run_dir in sorted(folders, reverse=True):
        image = _input(run_dir)
        if image is None or not (run_dir / pipeline.RESULT).exists():
            continue
        # Copies of the same image count as one diagram.
        digest = _digest(image)
        if digest in seen:
            continue
        seen.add(digest)
        status = pipeline.load(run_dir).status
        name = names.get(digest, "Uploaded diagram")
        runs.append(SavedRun(run_dir, image, name, digest in names, status))
    return runs


def gallery_items(runs: list[SavedRun]) -> list[tuple[pathlib.Path, str]]:
    """Lists the examples in catalog order, then the recent uploads.

    Args:
        runs: Saved runs in newest-first order, as returned by saved_runs().

    Returns:
        (image path, caption) pairs, with up to MAX_UPLOADS uploads.
    """
    items = [(d.image, d.name) for d in catalog.load()]
    uploads = [r for r in runs if not r.known][:MAX_UPLOADS]
    return items + [
        (r.image, f"Uploaded {started(r.run_dir)}") for r in uploads
    ]


def started(run_dir: pathlib.Path) -> str:
    """Returns the start time from the folder name, e.g. "Dec 6, 14:32"."""
    time = datetime.datetime.strptime(run_dir.name[:15], "%Y%m%d-%H%M%S")
    return f"{time:%b} {time.day}, {time:%H:%M}"


def main() -> None:
    """Starts local demo at http://127.0.0.1:7860."""
    # Show INFO lines from this package only, so model timings and run folders
    # are easy to spot. Other libraries would log every HTTP request.
    logging.basicConfig(
        format="%(asctime)s %(name)s: %(message)s", datefmt="%H:%M:%S"
    )
    logging.getLogger("diagram2cdk").setLevel(logging.INFO)
    # Build the connection graph now, so the first run doesn't wait for it and
    # a missing aws-cdk-lib fails before the page opens.
    graph.load()
    supported = ", ".join(SUPPORTED)
    with gr.Blocks(title=TITLE) as demo:
        gr.Markdown(
            f"# {TITLE}\n"
            "A run takes 1–2 minutes: a vision model reads the diagram, then "
            "a code model writes the CDK, checked by `cdk synth` and against "
            f"the diagram. Supported services: {supported}."
        )
        with gr.Row():
            with gr.Column(scale=2):
                image = gr.Image(
                    type="filepath", label="AWS architecture diagram"
                )
                run = gr.Button("Run", variant="primary")
                gallery = gr.Gallery(
                    label="Diagrams (click one to load it)",
                    columns=3,
                    height="auto",
                    allow_preview=False,
                    object_fit="contain",
                )
                # Gradio gives an index on click; keep paths in gallery order.
                paths = gr.State([])
                with gr.Accordion("Recent runs (fallback)", open=False):
                    saved = gr.Dropdown(
                        label="Show a saved run's outputs",
                        choices=[],
                        value=None,
                    )
            with gr.Column(scale=3):
                status = gr.Markdown(label="Status")
                icons = gr.Image(label="Icon check")
                diagram = gr.Image(label="Redrawn diagram")
                code = gr.Code(language="typescript", label="lib/stack.ts")
                report = gr.Markdown(label="Explanation")
                project = gr.File(label="CDK project (.zip)")
        shown = [status, icons, diagram, code, report, project]

        def refresh():
            runs = saved_runs()
            items = gallery_items(runs)
            choices = [(r.label, str(r.run_dir)) for r in runs]
            return (
                [(str(p), caption) for p, caption in items],
                [str(p) for p, _ in items],
                gr.Dropdown(choices=choices, value=None),
            )

        def pick(images: list[str], evt: gr.SelectData) -> str:
            return images[evt.index]

        lists = [gallery, paths, saved]
        demo.load(refresh, None, lists)
        gallery.select(pick, paths, image)
        run.click(process, image, shown, concurrency_limit=1).then(
            refresh, None, lists
        )
        # Replay has its own queue so it can show a result during a live run.
        saved.input(replay, saved, [image, *shown])
    demo.queue()
    demo.launch(
        server_name=config.HOST,
        server_port=PORT,
        allowed_paths=[str(catalog.EXAMPLES), str(pipeline.OUT)],
    )


def _input(run_dir: pathlib.Path) -> pathlib.Path | None:
    """Returns the run's input image path, if it has one."""
    return next(iter(sorted(run_dir.glob("input.*"))), None)


def _digest(path: pathlib.Path) -> str:
    """Returns the SHA-256 digest of an image file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


if __name__ == "__main__":
    main()
