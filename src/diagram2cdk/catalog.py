"""Loads the example diagrams shown in the app's gallery.

The names in examples/diagrams.json are used in both the gallery and
the saved runs list, so the same diagram has the same name in both places.
"""

import pathlib

import pydantic

from diagram2cdk import config

EXAMPLES = config.PROJECT_ROOT / "examples"
CATALOG = EXAMPLES / "diagrams.json"


class Diagram(pydantic.BaseModel):
    """An example image and its display name.

    Attributes:
        file: The image filename in examples/, e.g.
            "03_payment_processing.png".
        name: The name shown in the app, e.g. "Payment processing".
    """

    model_config = pydantic.ConfigDict(frozen=True)

    file: str
    name: str

    @property
    def image(self) -> pathlib.Path:
        """The path to the image in the examples folder."""
        return EXAMPLES / self.file


def load() -> list[Diagram]:
    """Returns the validated catalog entries in gallery order."""
    adapter = pydantic.TypeAdapter(list[Diagram])
    return adapter.validate_json(CATALOG.read_text())
