"""Draws the reader's architecture and shows what the icon check found.

The redraw uses AWS icons so the user can spot a misread service when
comparing it with the input. The annotated image shows which icons the
check found and what type it gave each one.
"""

import pathlib

import cv2
import diagrams
from diagrams.aws import (
    analytics,
    compute,
    database,
    general,
    integration,
    network,
    security,
    storage,
)

from diagram2cdk.reader import icons
from diagram2cdk.schema import Architecture
from diagram2cdk.writer import graph

ICONS = {
    "lambda": compute.Lambda,
    "ecs": compute.ECS,
    "ec2": compute.EC2,
    "s3": storage.S3,
    "dynamodb": database.Dynamodb,
    "rds": database.RDS,
    "sqs": integration.SQS,
    "sns": integration.SNS,
    "eventbridge": integration.Eventbridge,
    "step_functions": integration.StepFunctions,
    "kinesis": analytics.KinesisDataStreams,
    "api_gateway": network.APIGateway,
    "cloudfront": network.CloudFront,
    "elb": network.ELB,
    "cognito": security.Cognito,
    "unsupported": general.General,
}
GRAY, RED = "#7B8894", "#D13212"


def draw(
    arch: Architecture, arrows: list[graph.Arrow], path: pathlib.Path
) -> pathlib.Path:
    """Redraws the architecture with AWS icons and a Graphviz layout.

    Red dashed arrows mark connections the CDK graph couldn't match.
    Solid arrows show the connections the writer was asked to build.

    Args:
        arch: The architecture to redraw.
        arrows: The classified arrows from graph.classify().
        path: The output path without the .png extension.

    Returns:
        The path to the redrawn PNG.
    """
    with diagrams.Diagram(
        "",
        filename=str(path),
        show=False,
        direction="LR",
        # Leave room at the edges and keep labels near their curved arrows.
        graph_attr={"pad": "0.3", "splines": "spline"},
    ):
        nodes = {s.id: ICONS[s.type](s.label or s.id) for s in arch.services}
        for a in arrows:
            built = a.status == "valid"
            edge = diagrams.Edge(
                label=a.connection.label,
                color=GRAY if built else RED,
                style="solid" if built else "dashed",
                forward=True,  # Draw the arrowhead at the target.
            )
            nodes[a.connection.source].connect(nodes[a.connection.target], edge)
    return path.with_suffix(".png")


def annotate(
    image: pathlib.Path, found: list[icons.Icon], path: pathlib.Path
) -> pathlib.Path:
    """Marks each icon found by the check with its service type.

    Green boxes mark clear matches. Red boxes show where the check is
    unsure about the match.

    Args:
        image: The original diagram image.
        found: The icons found by the check, including weak matches.
        path: The output path without the .png extension.

    Returns:
        The path to the annotated PNG.

    Raises:
        ValueError: The input image can't be read.
    """
    # The icon check loads RGB, so convert to BGR for OpenCV's PNG output.
    picture = cv2.cvtColor(icons.load(image), cv2.COLOR_RGB2BGR)
    for icon in found:
        x0, y0, x1, y1 = icon.box
        color = (0, 160, 0) if icon.clear else (0, 0, 220)
        cv2.rectangle(picture, (x0, y0), (x1, y1), color, 2)
        # Give labels near the top edge enough room to stay visible.
        cv2.putText(
            picture,
            icon.type,
            (x0, max(y0 - 6, 12)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            color,
            1,
            cv2.LINE_AA,
        )
    out = path.with_suffix(".png")
    cv2.imwrite(str(out), picture)
    return out
