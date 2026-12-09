"""Shared data model for the services and arrows in an AWS diagram.

The reader's validator turns model replies into these objects. The writer
uses the architecture to build the stack, and the template checks use
the same service IDs and arrows to see what it built.
"""

from typing import Literal, get_args

import pydantic

ServiceType = Literal[
    "lambda",
    "ecs",
    "ec2",
    "s3",
    "dynamodb",
    "rds",
    "sqs",
    "sns",
    "eventbridge",
    "step_functions",
    "kinesis",
    "api_gateway",
    "cloudfront",
    "elb",
    "cognito",
    "unsupported",
]
# The reader can return "unsupported" for other icons. Keep it last so
# the slice below gets just the types we can build.
SUPPORTED = get_args(ServiceType)[:-1]


class Service(pydantic.BaseModel):
    """One AWS service icon in the diagram.

    Attributes:
        id: The ID the validator assigns for use in arrows.
        type: The AWS service type, or "unsupported" for other icons.
        label: The resource name below the icon, or an empty string.
    """

    id: str = ""
    type: ServiceType
    label: str = ""


class Connection(pydantic.BaseModel):
    """A directed arrow between two services.

    Attributes:
        source: The ID of the service the arrow starts from.
        target: The ID of the service the arrow points to.
        label: The text on the arrow, e.g. "reads", or an empty string.
    """

    source: str
    target: str
    label: str = ""


class Architecture(pydantic.BaseModel):
    """The services and arrows used to build and check a stack.

    Attributes:
        services: The services identified in the diagram.
        connections: The arrows between those services.
    """

    services: list[Service]
    connections: list[Connection]
