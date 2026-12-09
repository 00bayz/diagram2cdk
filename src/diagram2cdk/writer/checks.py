"""Checks a synthesized stack against the reader's architecture.

CDK construct paths tell us which service owns a CloudFormation resource.
Ref and Fn::GetAtt tell us which other resources it uses. With those two
pieces we can check grants, authorizers and other links with rules for
each kind of arrow.

The writer sends any problems back to the model in the next fix prompt.
When synth fails, we pull the useful error lines out of the tool log.
"""

import itertools
import re

from diagram2cdk.schema import SUPPORTED, Architecture
from diagram2cdk.writer import graph
from diagram2cdk.writer.names import construct_id

# Use IAM action verbs like GetItem and PutObject as clues for read and
# write access across services. Skip GetQueue* in the read rule because an
# SQS send grant comes with GetQueueAttributes and GetQueueUrl.
READ_ACTION = re.compile(r":(\*|Get(?!Queue)|BatchGet|Query|Scan|Receive)")
WRITE_ACTION = re.compile(
    r":(\*|Put|BatchWrite|Update|Delete|Send|Publish|Write)"
)
WRITE_METHODS = ("Write", "Put", "Send", "Publish")  # Write grant fragments.
SHORTCUTS = re.compile(
    r"\bas any\b|:\s*any\b|@ts-(ignore|nocheck|expect-error)"
)


def error_lines(log: str, stack_ts: str) -> str:
    """Extracts feedback from a failed cdk synth log.

    Put CDK validation messages first, then other error lines. Include
    the lib/stack.ts line when the log points to one.

    Args:
        log: The output from cdk synth.
        stack_ts: The TypeScript stack that produced the errors.

    Returns:
        Up to 40 lines of errors and source, or the last 2000 characters
        of the log if we couldn't identify error lines.
    """
    code = stack_ts.splitlines()
    lines = [line.strip() for line in log.splitlines() if "«" in line]
    for line in log.splitlines():
        if "error" not in line.lower() or "«" in line:
            continue
        lines.append(line.strip())
        at = re.match(r"\s*lib/stack\.ts:(\d+):", line)
        if at and int(at.group(1)) <= len(code):
            lines.append("    > " + code[int(at.group(1)) - 1].strip())
    return "\n".join(lines[:40]) or log[-2000:]


def expected_ids(arch: Architecture, arrows: list[graph.Arrow]) -> dict:
    """Maps the expected CDK construct IDs to their services.

    A REST API needs at least one method to synthesize, so we only expect
    API Gateway constructs with an outgoing integration arrow.
    """
    types = {s.id: s.type for s in arch.services}
    integrated = {
        a.connection.source
        for a in arrows
        if a.kind == "integration"
        and types[a.connection.source] == "api_gateway"
    }
    return {
        construct_id(s): s
        for s in arch.services
        if s.type in SUPPORTED
        and (s.type != "api_gateway" or s.id in integrated)
    }


def construct_ids(
    template: dict, arch: Architecture, arrows: list[graph.Arrow]
) -> list[str]:
    """Reports missing expected constructs and extra service resources.

    Check that each expected ID appears in a construct path. Report an
    extra resource when its type belongs to a supported service and its
    top-level construct ID falls outside the expected IDs.
    """
    want = expected_ids(arch, arrows)
    found = {_top(r) for r in template["Resources"].values()}
    problems = [
        f"No construct with id '{cid}' for {s.id} ({s.type}); create it "
        "with exactly that id."
        for cid, s in want.items()
        if cid not in found
    ]
    service_types = set(graph.load().cfn_types.values())
    for r in template["Resources"].values():
        kind, top = r["Type"], _top(r)
        if kind in service_types and top not in want:
            problems.append(
                f"{kind} '{top}' is not in the architecture; remove it."
            )
    return problems


def meaning(
    template: dict, arch: Architecture, arrows: list[graph.Arrow]
) -> list[str]:
    """Checks how the stack implements each kind of arrow.

    Grants need IAM policies that match the requested access. An API
    Gateway authorizer must cover the target API's methods other than
    OPTIONS. For other kinds we look for a resource link, excluding IAM
    policies. That way a queue's consume permission alone can't stand in
    for a trigger.

    We also report links for arrows marked not_found and links between
    services with no arrow, counting IAM policies for both checks.

    Returns:
        The problems with the generated connections, or an empty list.
    """
    t = _Template(template, arch)
    problems = []
    for a in arrows:
        c = a.connection
        head = f"{c.source} -> {c.target} ('{c.label}', {a.kind or a.status})"
        if a.status == "not_found":
            if t.linked(c.source, c.target, policies=True):
                problems.append(
                    f"{head}: built, but it must be left out: {a.hint}"
                )
        elif a.kind == "grant":
            problems += [f"{head}: {p}" for p in t.grant_problems(a)]
        elif a.kind == "authorizer":
            problems += [f"{head}: {p}" for p in t.authorizer_problems(a)]
        elif not t.linked(c.source, c.target, policies=False):
            problems.append(f"{head}: not built; build it with {a.hint}")
    drawn = {
        frozenset((a.connection.source, a.connection.target)) for a in arrows
    }
    for x, y in itertools.combinations(sorted(t.services), 2):
        if frozenset((x, y)) not in drawn and t.linked(x, y, policies=True):
            problems.append(
                f"{x} and {y} are connected in the code, but no arrow "
                "connects them; remove that connection."
            )
    return problems


def names_and_shortcuts(template: dict, stack_ts: str) -> list[str]:
    """Reports fixed resource names and TypeScript type-checking shortcuts.

    The name check covers properties named after the CloudFormation type,
    such as QueueName for AWS::SQS::Queue. Kinesis, EventBridge and the load
    balancer call that property just Name, and RDS calls it
    DBInstanceIdentifier, so this check doesn't catch those.
    """
    service_types = set(graph.load().cfn_types.values())
    problems = []
    for r in template["Resources"].values():
        name_prop = r["Type"].rsplit("::", 1)[-1] + "Name"
        if r["Type"] in service_types and name_prop in r.get("Properties", {}):
            problems.append(
                f"'{_top(r)}' sets a physical name ({name_prop}); remove it "
                "and let CDK generate the name."
            )
    for line in stack_ts.splitlines():
        if SHORTCUTS.search(line):
            problems.append(
                f"Type checks switched off: '{line.strip()}'; never use "
                "`any`, `as any` or @ts-ignore."
            )
    return problems


def _top(resource: dict) -> str:
    """Returns the top-level construct ID, or an empty string."""
    path = resource.get("Metadata", {}).get("aws:cdk:path", "")
    parts = path.split("/")
    return parts[1] if len(parts) > 1 else ""


def _refs(fragment: object) -> set[str]:
    """Finds logical IDs from Ref and array-form Fn::GetAtt references."""
    found = set()
    if isinstance(fragment, dict):
        if isinstance(fragment.get("Ref"), str):
            found.add(fragment["Ref"])
        if "Fn::GetAtt" in fragment:
            found.add(fragment["Fn::GetAtt"][0])
        for value in fragment.values():
            found |= _refs(value)
    elif isinstance(fragment, list):
        for value in fragment:
            found |= _refs(value)
    return found


class _Template:
    """A synthesized template indexed by which service owns each resource.

    Attributes:
        resources: The CloudFormation resources keyed by logical ID.
        owner: Maps resource logical IDs to diagram service IDs using
            their top-level construct paths.
        services: The service IDs that own resources in the template.
    """

    def __init__(self, template: dict, arch: Architecture) -> None:
        self.resources: dict[str, dict] = template["Resources"]
        ids = {
            construct_id(s): s.id for s in arch.services if s.type in SUPPORTED
        }
        # Use the top-level construct so a generated role or event source
        # still counts as part of the service that owns it.
        self.owner = {
            lid: ids[_top(r)]
            for lid, r in self.resources.items()
            if _top(r) in ids
        }
        self.services = set(self.owner.values())

    def touches(self, lid: str) -> set[str]:
        """Returns the services a resource belongs to or refers to."""
        owner = {self.owner[lid]} if lid in self.owner else set()
        return self.refers_to(lid) | owner

    def refers_to(self, lid: str) -> set[str]:
        """Returns the services referenced by a resource's properties."""
        refs = _refs(self.resources[lid].get("Properties", {}))
        return {self.owner[x] for x in refs if x in self.owner}

    def linked(self, a: str, b: str, *, policies: bool) -> bool:
        """Checks whether a resource ties two services together.

        An API method can belong to one service and refer to the other. A
        standalone authorizer can refer to both. If a function's
        environment names a queue and a table, those are two links from
        the function, not a link between the queue and the table.

        Args:
            a: One service ID.
            b: The other service ID.
            policies: Whether IAM policies count as links.
        """
        for lid, r in self.resources.items():
            if not policies and r["Type"] == "AWS::IAM::Policy":
                continue
            owner, refs = self.owner.get(lid), self.refers_to(lid)
            if (
                (owner == a and b in refs)
                or (owner == b and a in refs)
                or (owner is None and {a, b} <= refs)
            ):
                return True
        return False

    def grant_problems(self, arrow: graph.Arrow) -> list[str]:
        """Reports missing or mismatched IAM access for a grant arrow.

        Look at policies owned by the source and statements that refer to
        the target's resources. When the grant method calls for read-only
        or write-only access, check the action verbs for both missing and
        extra access.
        """
        src, dst = arrow.connection.source, arrow.connection.target
        actions = []
        for lid, r in self.resources.items():
            if r["Type"] != "AWS::IAM::Policy" or self.owner.get(lid) != src:
                continue
            for st in r["Properties"]["PolicyDocument"]["Statement"]:
                if dst in {
                    self.owner.get(x) for x in _refs(st.get("Resource"))
                }:
                    act = st["Action"]
                    actions += [act] if isinstance(act, str) else act
        call = arrow.hint.split(": ", 1)[-1]
        if not actions:
            return [f"{src} has no IAM permission on {dst}; write {call}"]
        method = arrow.method
        reads = [a for a in actions if READ_ACTION.search(a)]
        writes = [a for a in actions if WRITE_ACTION.search(a)]
        read_only = "Read" in method and "Write" not in method
        write_only = (
            any(w in method for w in WRITE_METHODS) and "Read" not in method
        )
        wanted, wrong = ("read", writes) if read_only else ("write", reads)
        if (read_only or write_only) and not (reads if read_only else writes):
            return [
                (
                    f"{src} has no {wanted} access to {dst}, only {actions}; "
                    f"write {call}. Is something built in the opposite "
                    "direction?"
                )
            ]
        if (read_only or write_only) and wrong:
            return [
                (
                    f"want {wanted}-only access ({call}), but also got "
                    f"{wrong}. Is something built in the opposite direction?"
                )
            ]
        return []

    def authorizer_problems(self, arrow: graph.Arrow) -> list[str]:
        """Reports a missing authorizer or API methods that skip it.

        Find the authorizers tied to the arrow's source, then check that
        each method on the target API refers to one. OPTIONS is exempt.
        """
        src, dst = arrow.connection.source, arrow.connection.target
        authorizers = {
            lid
            for lid, r in self.resources.items()
            if r["Type"] == "AWS::ApiGateway::Authorizer"
            and src in self.touches(lid)
        }
        if not authorizers:
            return [f"no authorizer uses {src}; {arrow.hint}"]
        problems = []
        for lid, r in self.resources.items():
            props = r.get("Properties", {})
            if (
                r["Type"] == "AWS::ApiGateway::Method"
                and self.owner.get(lid) == dst
                and props.get("HttpMethod") != "OPTIONS"
                and not _refs(props.get("AuthorizerId")) & authorizers
            ):
                verb = props.get("HttpMethod")
                problems.append(
                    f"the {verb} method does not use the authorizer for "
                    f"{src}; pass it to every method of {dst}"
                )
        return problems
