"""Looks up CDK mechanisms for the arrows in an architecture.

The graph comes from the installed aws-cdk-lib types. We look up the source
and target in arrow order, then use the label to help choose a mechanism
or grant method. For example, "reads" can turn a Lambda-to-table arrow into
productsTable.grantReadData(listProductsFn).

When the graph has no match in that direction, we mark the arrow as
"not_found" so the writer leaves it out and the report flags it for review.
We say "not found" rather than "impossible" because the graph shows what CDK
can build, not what AWS can't do.
"""

import collections
import dataclasses
import functools
from typing import Literal

from diagram2cdk.schema import Architecture, Connection, Service
from diagram2cdk.writer import build_graph
from diagram2cdk.writer.names import var_name

# The label rules match fragments such as "quer" in both "query" and
# "queries". Leaving "load" out of the read list lets "upload" choose a
# write grant. We checked these rules on the arrows of the six example
# diagrams that can be built.
READ_WORDS = ("read", "quer", "get", "fetch", "look", "scan", "search", "list")
WRITE_WORDS = (
    "writ", "stor", "save", "put", "insert", "updat", "delet", "creat",
    "record", "add", "upload",
)  # fmt: skip
SEND_WORDS = ("send", "enqueue", "queue", "push", "publish", "notif")
DESTINATION_WORDS = ("on success", "on failure", "result", "destination")


@dataclasses.dataclass(frozen=True)
class Graph:
    """CDK types and connection mechanisms indexed for arrow lookups.

    It's frozen because load() caches one Graph that every run shares.

    Attributes:
        kinds: Maps each (source type, target type) pair to the available
            kinds of connection and the CDK mechanisms for each kind.
        grants: Grant method names keyed by the service that defines them.
        classes: The main CDK class for each service type, e.g. aws_s3.Bucket.
        cfn_types: The CloudFormation resource type for each main class.
    """

    kinds: dict[tuple[str, str], dict[str, list[str]]]
    grants: dict[str, list[str]]
    classes: dict[str, str]
    cfn_types: dict[str, str]


@dataclasses.dataclass(frozen=True)
class Arrow:
    """An arrow and the result of looking it up in the graph.

    Attributes:
        connection: The original arrow, including its label.
        status: Whether the graph has a mechanism in this direction.
        kind: The selected kind, e.g. "grant" or "trigger", when found.
        method: The selected grant method, e.g. "grantReadData", for grants.
        hint: A CDK call or mechanism for the writer, or a note explaining
            why the arrow was left out.
    """

    connection: Connection
    status: Literal["valid", "not_found"]
    kind: str = ""
    method: str = ""
    hint: str = ""


@functools.cache
def load() -> Graph:
    """Builds and caches the graph from the installed CDK library.

    The app calls this at startup so the first run has a graph ready and a
    missing library shows up before the page opens.

    Raises:
        FileNotFoundError: The installed aws-cdk-lib JSII file is missing.
        ValueError: build_graph.SERVICES differs from the supported types.
    """
    data = build_graph.build()
    kinds: dict[tuple[str, str], dict[str, list[str]]] = (
        collections.defaultdict(dict)
    )
    for e in data["edges"]:
        kinds[(e["source"], e["target"])][e["kind"]] = e["via"]
    services = data["services"].items()
    grants = {s: info["grants"] for s, info in services}
    classes = {s: info["class"] for s, info in services}
    cfn_types = {s: info["cfn"] for s, info in services}
    return Graph(dict(kinds), grants, classes, cfn_types)


def classify(arch: Architecture) -> list[Arrow]:
    """Returns one classification per connection, in the original order."""
    services = {s.id: s for s in arch.services}
    return [
        _arrow(c, services[c.source], services[c.target])
        for c in arch.connections
    ]


def _arrow(c: Connection, src: Service, dst: Service) -> Arrow:
    """Chooses a connection kind and hint for one directed arrow."""
    found = load().kinds.get((src.type, dst.type), {})
    if not found:
        return Arrow(
            c,
            "not_found",
            hint=f"No CDK mechanism connects {src.type} to {dst.type} in "
            "this direction, so this arrow was not built. Please check the "
            "design.",
        )
    s, d, label = var_name(src), var_name(dst), c.label.lower()
    # A label like "on failure" can describe an async destination. Skip the
    # usual grant choice so the lookup can use that mechanism.
    if "grant" in found and not _has(label, DESTINATION_WORDS):
        method = grant_method(load().grants[dst.type], label)
        hint = f"grant, on the target: {d}.{method}({s});"
        return Arrow(c, "valid", "grant", method, hint)
    if "trigger" in found and dst.type == "lambda":
        classes = [v.split("(")[0].split(".")[-1] for v in found["trigger"]]
        # Prefer an event source named for the service, e.g. SqsEventSource.
        # The first five letters are enough, so "dynamodb" finds
        # DynamoEventSource and "kinesis" finds KinesisEventSource.
        source = src.type[:5]
        cls = next((n for n in classes if n.lower().startswith(source)), None)
        cls = cls or classes[0]
        hint = (
            f"trigger, on the function: {d}.addEventSource("
            f"new lambdaEventSources.{cls}({s}));"
        )
        return Arrow(c, "valid", "trigger", hint=hint)
    if "integration" in found:
        hint = (
            f"integration: {s}.root.addResource('<path>').addMethod("
            f"'<METHOD>', new apigateway.LambdaIntegration({d}));"
        )
        return Arrow(c, "valid", "integration", hint=hint)
    if "authorizer" in found and src.type == "cognito":
        hint = (
            "authorizer: const authorizer = new apigateway."
            "CognitoUserPoolsAuthorizer(this, '<Id>', "
            f"{{cognitoUserPools: [{s}]}}); then pass {{authorizer, "
            "authorizationType: apigateway.AuthorizationType.COGNITO} to "
            f"every method of {d}"
        )
        return Arrow(c, "valid", "authorizer", hint=hint)
    # For the remaining kinds, give the writer the CDK class or factory
    # names so it can write the call.
    kind, via = next(iter(found.items()))
    classes = ", ".join(v.split("(")[0] for v in via[:3])
    return Arrow(c, "valid", kind, hint=f"{kind} ({classes})")


def grant_method(methods: list[str], label: str) -> str:
    """Chooses a grant method using the arrow's label.

    For example, "sends" can select grantSendMessages, "uploads" can
    select grantPut, and "reads" can select grantReadData.

    Args:
        methods: The target's available grant methods, at least one.
        label: The text on the arrow.

    Returns:
        The matching method if there is one. Otherwise, a read/write grant
        if available, or the first method in the list.
    """
    label = label.lower()
    reads, writes = _has(label, READ_WORDS), _has(label, WRITE_WORDS)
    choice = None
    if _has(label, SEND_WORDS):
        choice = (
            _pick(methods, "Send")
            or _pick(methods, "Publish")
            or _pick(methods, "PutEvents")
        )
    if not choice and writes and not reads:
        choice = _pick(methods, "Put") if "upload" in label else None
        choice = (
            choice or _pick(methods, "WriteData") or _pick(methods, "Write")
        )
    if not choice and reads and not writes:
        choice = _pick(methods, "ReadData") or _pick(methods, "Read")
    return choice or _pick(methods, "ReadWrite") or methods[0]


def _pick(methods: list[str], *parts: str) -> str | None:
    """Finds the first method whose name contains every requested fragment.

    A combined read/write grant is reserved for an explicit "ReadWrite"
    search. That keeps "Read" from picking a method with write access.
    """
    for m in methods:
        both = "Read" in m and "Write" in m
        if all(p in m for p in parts) and (not both or parts == ("ReadWrite",)):
            return m
    return None


def _has(label: str, words: tuple[str, ...]) -> bool:
    """Checks whether any of the fragments occurs in the label."""
    return any(w in label for w in words)
