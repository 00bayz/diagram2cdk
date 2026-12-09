"""Checks the reader's service types against draw.io's AWS icons.

AWS service icons often share a fill color and differ in the white symbol.
We use the fill to narrow the candidates among the 325 draw.io AWS icons in
data/icon_set.npz, then compare their symbols. Each icon in the set was
described with describe() below, from a draw.io image of that icon alone.
The pipeline can show both readings when the icon check disagrees with the
reader's service counts.

The reader stays the main recognizer: a clear disagreement stops the run,
and any weak match makes the check inconclusive, so the run continues.
"""

import collections
import dataclasses
import functools
import pathlib
from typing import Literal, NamedTuple

import cv2
import numpy as np

from diagram2cdk import config
from diagram2cdk.schema import Service, ServiceType

# Finding the icons. An AWS icon is a solid colored square with a white
# symbol on it. These values were set by eye on draw.io images, and they find
# all 98 icons in the 11 example diagrams. Colors are 0-255 per red, green
# and blue value.

# A pixel counts as colored only if its red, green and blue values differ by
# more than this. White, gray and black pixels have nearly equal values.
COLOR_SPREAD = 60
# A colored pixel must also have one value above this, so very dark pixels
# don't count, even if slightly tinted.
COLOR_MIN = 80
# An icon is at least this many pixels wide and tall. Smaller colored shapes
# are ignored.
MIN_SIDE = 30
# An icon is about square: its width divided by its height lies between
# these two values.
ASPECT = (0.8, 1.25)
# More than this share of the box (40%) must be colored; the rest is the
# white symbol. A colored border around empty space, like an AWS group box,
# doesn't count.
MIN_FILLED = 0.4

# Naming an icon.

# Symbols are shrunk to 48 x 48 pixels before comparing, so icons of any size
# can be compared. It must match the size used to build icon_set.npz.
SYMBOL_SIZE = 48
# A pixel is part of the white symbol if its red, green and blue values are
# all above this (255 is pure white).
WHITE = 200
# Two fill colors count as the same if none of their red, green and blue
# values differ by 40 or more. Only icons of the same color are compared.
SAME_FILL = 40

# Trusting a match. On the 11 examples, the lowest score was 0.66 and the
# smallest lead 0.21, both well above these limits.

# How alike the symbol is to its best match: 1 is identical, 0 is unrelated.
MIN_SCORE = 0.5
# How far the best match is ahead of the second best, so a near tie between
# two similar icons isn't trusted.
MIN_MARGIN = 0.1

ICON_SET = config.DATA_DIR / "icon_set.npz"

# Treat Fargate as ECS and Aurora as RDS so both readings use the same types.
# Names outside this map count as "unsupported".
ICON_TYPES: dict[str, ServiceType] = {
    "lambda": "lambda",
    "ecs": "ecs",
    "fargate": "ecs",
    "ec2": "ec2",
    "s3": "s3",
    "dynamodb": "dynamodb",
    "rds": "rds",
    "aurora": "rds",
    "sqs": "sqs",
    "sns": "sns",
    "eventbridge": "eventbridge",
    "step_functions": "step_functions",
    "kinesis_data_streams": "kinesis",
    "api_gateway": "api_gateway",
    "cloudfront": "cloudfront",
    "elastic_load_balancing": "elb",
    "cognito": "cognito",
}

Box = tuple[int, int, int, int]  # Top-left and bottom-right pixel coordinates.


@dataclasses.dataclass(frozen=True)
class Icon:
    """A candidate icon in the diagram and its best reference match.

    Attributes:
        box: The icon's bounding box in the input image.
        name: The draw.io icon name, or "(no color match)".
        type: The service type we use, e.g. "ecs" for Fargate.
        score: The correlation with the best matching symbol.
        margin: The lead over the second-best score, or the best score
            itself when only one reference icon has a matching fill.
    """

    box: Box
    name: str
    type: ServiceType
    score: float
    margin: float

    @property
    def clear(self) -> bool:
        """Whether the match meets the minimum score and margin."""
        return self.score >= MIN_SCORE and self.margin >= MIN_MARGIN


@dataclasses.dataclass(frozen=True)
class Check:
    """The outcome of comparing the icons with the reader's services.

    Attributes:
        status: The outcome, either "agree", "disagree" or "inconclusive".
        icons: The icons found by the check, including weak matches.
        message: A short explanation to show the user.
    """

    status: Literal["agree", "disagree", "inconclusive"]
    icons: list[Icon]
    message: str


def check(image: pathlib.Path, services: list[Service]) -> Check:
    """Compares the icon counts by service type with the first reader pass.

    Counting each type can also catch services the reader missed or added.

    Args:
        image: The diagram image to check.
        services: The services from the reader's first pass.

    Returns:
        The comparison and the icons we found. The result is inconclusive
        if we found no icons or any match was weak.

    Raises:
        ValueError: The image can't be read.
    """
    icons = find_icons(image)
    if not icons:
        return Check(
            "inconclusive", icons, "No AWS icons found by the icon check."
        )
    unclear = sum(not icon.clear for icon in icons)
    if unclear:
        return Check(
            "inconclusive",
            icons,
            f"{unclear} of {len(icons)} icons did not clearly match an AWS "
            "icon, so the icon check could not confirm the reading.",
        )
    code = collections.Counter(icon.type for icon in icons)
    reader = collections.Counter(service.type for service in services)
    if code == reader:
        return Check("agree", icons, "The icons agree with the reading.")
    return Check("disagree", icons, _difference(code - reader, reader - code))


def find_icons(image: pathlib.Path) -> list[Icon]:
    """Finds and names candidate icons in approximate reading order."""
    rgb = load(image)
    return [_name(box, *describe(rgb, box)) for box in find_boxes(rgb)]


def load(image: pathlib.Path) -> np.ndarray:
    """Returns an image as an RGB array of shape (height, width, 3).

    Args:
        image: The path to the image.

    Raises:
        ValueError: The image can't be read.
    """
    bgr = cv2.imread(str(image))
    if bgr is None:
        raise ValueError(f"Cannot read the image {image}")
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def find_boxes(rgb: np.ndarray) -> list[Box]:
    """Finds the colored icon boxes in an RGB image."""
    colored = _colored(rgb)
    count, _, stats, _ = cv2.connectedComponentsWithStats(
        colored.astype(np.uint8), connectivity=4
    )
    boxes = []
    for x, y, w, h, _ in stats[1:count]:  # Row 0 is the background.
        filled = colored[y : y + h, x : x + w].mean()
        square = ASPECT[0] < w / h < ASPECT[1]
        if min(w, h) >= MIN_SIDE and square and filled > MIN_FILLED:
            boxes.append((int(x), int(y), int(x + w), int(y + h)))
    # Colored parts like the inside of an S3 bucket can look like separate
    # icons, so keep the outer box.
    boxes = [a for a in boxes if not any(_inside(a, b) for b in boxes)]
    # Use 50-pixel bands so slightly uneven icon tops can share a row.
    return sorted(boxes, key=lambda b: (b[1] // 50, b[0]))


def describe(rgb: np.ndarray, box: Box) -> tuple[np.ndarray, np.ndarray]:
    """Extracts the fill color and white symbol from an icon box.

    Shrinking the symbol averages its edge pixels so they can retain a
    fraction of white.

    Args:
        rgb: The diagram image as an RGB array.
        box: The bounds of the icon to describe.

    Returns:
        A tuple of the median RGB fill and the symbol mask at SYMBOL_SIZE
        by SYMBOL_SIZE, with mask values from 0 to 1.
    """
    x0, y0, x1, y1 = box
    crop = rgb[y0:y1, x0:x1]
    fill = np.median(crop[_colored(crop)], axis=0)
    white = (crop.min(axis=2) > WHITE).astype(np.uint8) * 255
    size = (SYMBOL_SIZE, SYMBOL_SIZE)
    small = cv2.resize(white, size, interpolation=cv2.INTER_AREA)
    return fill, small.astype(float) / 255


def similarity(a: np.ndarray, b: np.ndarray) -> float:
    """Returns the correlation of two masks, with 1 for a perfect match."""
    a, b = a - a.mean(), b - b.mean()
    norm = np.sqrt((a * a).sum() * (b * b).sum())
    return float((a * b).sum() / (norm + 1e-9))


def _colored(rgb: np.ndarray) -> np.ndarray:
    """Marks pixels with enough channel spread and brightness to be colored."""
    rgb = rgb.astype(int)
    brightest, darkest = rgb.max(axis=2), rgb.min(axis=2)
    return (brightest - darkest > COLOR_SPREAD) & (brightest > COLOR_MIN)


def _inside(a: Box, b: Box) -> bool:
    """Checks whether box b contains a smaller box a."""
    return (
        a != b
        and a[0] >= b[0]
        and a[1] >= b[1]
        and a[2] <= b[2]
        and (a[3] <= b[3])
    )


def _name(box: Box, fill: np.ndarray, symbol: np.ndarray) -> Icon:
    """Matches a symbol against AWS icons with a similar fill color."""
    aws = _icon_set()
    same_color = np.abs(aws.fills - fill).max(axis=1) < SAME_FILL
    scores = sorted(
        (
            (similarity(symbol, aws.symbols[i]), str(aws.names[i]))
            for i in np.flatnonzero(same_color)
        ),
        reverse=True,
    )
    if not scores:
        return Icon(box, "(no color match)", "unsupported", 0.0, 0.0)
    best, name = scores[0]
    margin = best - scores[1][0] if len(scores) > 1 else best
    return Icon(box, name, ICON_TYPES.get(name, "unsupported"), best, margin)


class IconSet(NamedTuple):
    """The draw.io reference icons, stored in parallel arrays.

    Attributes:
        names: The draw.io names, e.g. "fargate".
        fills: One RGB fill color per icon.
        symbols: One white symbol mask per icon, sized SYMBOL_SIZE by
            SYMBOL_SIZE.
    """

    names: np.ndarray
    fills: np.ndarray
    symbols: np.ndarray


@functools.cache
def _icon_set() -> IconSet:
    """Caches the reference set for reuse across diagrams."""
    with np.load(ICON_SET) as data:
        return IconSet(data["names"], data["fills"], data["symbols"])


def _difference(
    code_only: collections.Counter[str], reader_only: collections.Counter[str]
) -> str:
    """Explains which service counts differ between the two readings."""

    def words(counts: collections.Counter[str]) -> str:
        return ", ".join(f"{n} {kind}" for kind, n in sorted(counts.items()))

    if code_only and reader_only:
        text = (
            f"The icons look like {words(code_only)}, but the reader read "
            f"{words(reader_only)}."
        )
    elif code_only:
        text = f"The icons show {words(code_only)} that the reader missed."
    else:
        text = (
            f"The reader read {words(reader_only)} that the icons do not show."
        )
    return f"{text} Please check the diagram."
