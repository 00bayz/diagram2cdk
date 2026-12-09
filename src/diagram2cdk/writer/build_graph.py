"""Builds the connection graph from the installed CDK library.

We list the supported services and the kinds of connections CDK accepts.
The library's JSII metadata tells us which service pairs fit each pattern.
For example, Lambda accepts an IEventSource, and SqsEventSource takes an
IQueue, so the graph gets an arrow from SQS to Lambda.

The app reads aws-cdk-lib/.jsii.gz at startup so the graph follows the
version installed in cdk_base.
"""

import collections
import gzip
import json

from diagram2cdk import config, schema

JSII = config.CDK_BASE / "node_modules" / "aws-cdk-lib" / ".jsii.gz"
P = "aws-cdk-lib."  # Prefix for type names from this library.

# Each entry gives the main CDK class, a flag for whether the service can be
# given permissions on other resources (a grant), and its CloudFormation type.
SERVICES = {
    "lambda": ("aws_lambda.Function", True, "AWS::Lambda::Function"),
    "ecs": ("aws_ecs.FargateService", True, "AWS::ECS::Service"),
    "ec2": ("aws_ec2.Instance", True, "AWS::EC2::Instance"),
    "step_functions": (
        "aws_stepfunctions.StateMachine",
        True,
        "AWS::StepFunctions::StateMachine",
    ),
    "s3": ("aws_s3.Bucket", False, "AWS::S3::Bucket"),
    "dynamodb": ("aws_dynamodb.Table", False, "AWS::DynamoDB::Table"),
    "rds": ("aws_rds.DatabaseInstance", False, "AWS::RDS::DBInstance"),
    "sqs": ("aws_sqs.Queue", False, "AWS::SQS::Queue"),
    "sns": ("aws_sns.Topic", False, "AWS::SNS::Topic"),
    "eventbridge": ("aws_events.EventBus", False, "AWS::Events::EventBus"),
    "kinesis": ("aws_kinesis.Stream", False, "AWS::Kinesis::Stream"),
    "api_gateway": (
        "aws_apigateway.RestApi",
        False,
        "AWS::ApiGateway::RestApi",
    ),
    "cloudfront": (
        "aws_cloudfront.Distribution",
        False,
        "AWS::CloudFront::Distribution",
    ),
    "elb": (
        "aws_elasticloadbalancingv2.ApplicationLoadBalancer",
        False,
        "AWS::ElasticLoadBalancingV2::LoadBalancer",
    ),
    "cognito": ("aws_cognito.UserPool", False, "AWS::Cognito::UserPool"),
}
# A constructor can name an ECS cluster or task definition, so include
# those types when looking up the ECS end of an arrow.
EXTRA_CLASSES = {"ecs": ["aws_ecs.Cluster", "aws_ecs.FargateTaskDefinition"]}

# Each pattern gives the accepted type, connection kind, fixed service and
# direction. An "in" arrow points to the fixed service, and an "out" arrow
# starts from it.
PATTERNS = [
    ("aws_lambda.IEventSource", "trigger", "lambda", "in"),
    ("aws_sns.ITopicSubscription", "subscription", "sns", "out"),
    ("aws_s3.IBucketNotificationDestination", "notification", "s3", "out"),
    ("aws_events.IRuleTarget", "rule target", "eventbridge", "out"),
    ("aws_lambda.IDestination", "async destination", "lambda", "out"),
    ("aws_apigateway.Integration", "integration", "api_gateway", "out"),
    ("aws_cloudfront.IOrigin", "origin", "cloudfront", "out"),
    (
        "aws_elasticloadbalancingv2.IApplicationLoadBalancerTarget",
        "target",
        "elb",
        "out",
    ),
    ("aws_stepfunctions.TaskStateBase", "task", "step_functions", "out"),
    ("aws_apigateway.IAuthorizer", "authorizer", "api_gateway", "in"),
    ("aws_elasticloadbalancingv2.ListenerAction", "authorizer", "elb", "in"),
]

# A shared interface such as IResource can belong to many services, so
# leave it out of the service lookup.
GENERIC = {
    "IConnectable", "IGrantable", "IPrincipal", "IResource", "IConstruct",
    "IDependable", "ITaggable", "ITaggableV2", "IResourceWithPolicy",
    "IResourceWithPolicyV2", "IEnvironmentAware", "IEncryptedResource",
    "IInspectable",
}  # fmt: skip


def build() -> dict:
    """Derives service metadata and directed edges from the CDK types.

    The parsed type data takes hundreds of MB, so we keep only the graph.

    Returns:
        A dictionary with "services" keyed by service type and "edges"
        listing the source, target, kind and CDK mechanisms for each edge.

    Raises:
        FileNotFoundError: The installed aws-cdk-lib JSII file is missing.
        ValueError: SERVICES does not list exactly the supported services.
    """
    if set(SERVICES) != set(schema.SUPPORTED):
        raise ValueError("SERVICES must list exactly schema.SUPPORTED")
    with gzip.open(JSII) as file:
        library = _Library(json.load(file)["types"])
    edges = library.pattern_edges()
    grants = {s: library.grant_methods(c) for s, (c, _, _) in SERVICES.items()}
    # A grant arrow goes from the service that gets permission to the
    # resource it can access. The grant method lives on that target.
    for target, names in grants.items():
        for source, (_, compute, _) in SERVICES.items():
            if compute and names:
                edges[(source, target, "grant")].update(names)
    return {
        "services": {
            s: {
                "class": cls,
                "compute": compute,
                "cfn": cfn,
                "grants": grants[s],
            }
            for s, (cls, compute, cfn) in SERVICES.items()
        },
        "edges": [
            {"source": s, "target": t, "kind": k, "via": sorted(v)}
            for (s, t, k), v in sorted(edges.items())
        ],
    }


class _Library:
    """An index of CDK types by their full JSII names.

    Attributes:
        types: The metadata for each type, keyed by its full name.
        owner: The service each recognized type represents. For example,
            aws-cdk-lib.aws_sqs.IQueue maps to "sqs".
    """

    def __init__(self, types: dict[str, dict]) -> None:
        self.types = types
        self._ancestors: dict[str, tuple[str, ...]] = {}
        self.owner = self._service_types()

    def ancestors(self, fqn: str) -> tuple[str, ...]:
        """Returns the type, its base classes and all inherited interfaces."""
        if fqn not in self._ancestors:
            out, todo = [], [fqn]
            while todo:
                name = todo.pop()
                if name in out or name not in self.types:
                    continue
                out.append(name)
                t = self.types[name]
                todo += [t["base"]] if t.get("base") else []
                todo += t.get("interfaces", [])
            self._ancestors[fqn] = tuple(out)
        return self._ancestors[fqn]

    def is_a(self, fqn: str, wanted: str) -> bool:
        """Checks whether the type matches, extends or implements wanted."""
        return wanted in self.ancestors(fqn)

    def _service_types(self) -> dict[str, str]:
        """Maps recognized CDK types to the services they represent."""
        owner: dict[str, str] = {}
        for service, (cls, _, _) in SERVICES.items():
            for one in [cls, *EXTRA_CLASSES.get(service, [])]:
                module = (P + one).rsplit(".", 1)[0]
                for fqn in self.ancestors(P + one):
                    name = fqn.rsplit(".", 1)[1]
                    if _in_module(fqn, module) and name not in GENERIC:
                        owner.setdefault(fqn, service)
            # Related resources can start with the main interface's name,
            # like IFunctionUrl. Require IResource to leave out helpers
            # such as IBucketNotificationDestination.
            module = (P + cls).rsplit(".", 1)[0]
            main_class = cls.rsplit(".", 1)[1]
            stem = f"{module}.I{main_class}"
            for fqn in self.types:
                if fqn.startswith(stem) and self.is_a(fqn, P + "IResource"):
                    owner.setdefault(fqn, service)
        return owner

    def struct_fields(self, fqn: str) -> list[tuple[str, dict]]:
        """Returns a struct's own and inherited fields as (name, type) pairs."""
        return [
            (p["name"], p["type"])
            for name in self.ancestors(fqn)
            if self.types[name].get("datatype")
            for p in self.types[name].get("properties", [])
        ]

    def connected_services(self, cls: str) -> dict[str, list[str]]:
        """Finds which services a connection class can represent or accept.

        A class can represent its own service, as when an ECS service is a
        load balancer target. Direct constructor parameters also identify
        services. We look in props fields only when neither finds a match.

        Returns:
            A map from service type to the matching parameters or props
            fields, with "is one" when the class represents the service.
        """
        found = collections.defaultdict(list)
        for fqn in self.ancestors(cls):
            if fqn in self.owner:
                found[self.owner[fqn]].append("is one")
                break
        initializer = self.types[cls].get("initializer") or {}
        params = initializer.get("parameters", [])
        for p in params:
            for f in _refs(p["type"]):
                if f in self.owner:
                    found[self.owner[f]].append(p["name"])
        # The topic parameter identifies an SNS event source. Looking into
        # its deadLetterQueue prop here would also infer an SQS trigger.
        if found:
            return found
        for p in params:
            for f in _refs(p["type"]):
                if self.types.get(f, {}).get("datatype"):
                    for field, ftype in self.struct_fields(f):
                        for g in _refs(ftype):
                            if g in self.owner:
                                name = p["name"]
                                found[self.owner[g]].append(f"{name}.{field}")
        return found

    def factories(self, pattern: str) -> list[tuple[str, str, list]]:
        """Finds static methods that return the requested connection type.

        For example, StepFunctionsIntegration.startExecution() returns an
        API Gateway integration.

        Returns:
            Tuples of the class name, method name and parameter metadata.
        """
        out = []
        for cls, t in self.types.items():
            for m in t.get("methods", []):
                ret = _refs((m.get("returns") or {}).get("type"))
                if m.get("static") and ret and self.is_a(ret[0], pattern):
                    out.append((cls, m["name"], m.get("parameters", [])))
        return out

    def pattern_edges(self) -> dict[tuple[str, str, str], set[str]]:
        """Maps (source, target, kind) to the classes or factories to use."""
        edges = collections.defaultdict(set)
        for accepted, kind, fixed, direction in PATTERNS:
            for other, via in self.providers(P + accepted):
                pair = (other, fixed) if direction == "in" else (fixed, other)
                edges[(*pair, kind)].add(via.removeprefix(P))
        return edges

    def providers(self, accepted: str) -> list[tuple[str, str]]:
        """Finds the CDK classes and factories that fit an accepted type.

        Returns:
            Pairs of the connected service type and a description of the
            class or factory that connects it, including matching arguments.
        """
        out = []
        for cls, t in self.types.items():
            if (
                t["kind"] == "class"
                and cls != accepted
                and self.is_a(cls, accepted)
            ):
                for other, via in self.connected_services(cls).items():
                    args = ", ".join(via)
                    out.append((other, f"{cls}({args})"))
        for cls, method, params in self.factories(accepted):
            for p in params:
                name = p["name"]
                for fqn in _refs(p["type"]):
                    if fqn in self.owner:
                        service = self.owner[fqn]
                        out.append((service, f"{cls}.{method}({name})"))
        return out

    def grant_methods(self, cls: str) -> list[str]:
        """Finds grant methods on a construct, including inherited methods.

        The first parameter must be iam.IGrantable, the service that gets
        the permission.
        """
        names = set()
        for fqn in self.ancestors(P + cls):
            for m in self.types[fqn].get("methods", []):
                params = m.get("parameters", [])
                first = _refs(params[0]["type"]) if params else []
                if m["name"].startswith("grant") and first == [
                    P + "aws_iam.IGrantable"
                ]:
                    names.add(m["name"])
        return sorted(names)


def _in_module(fqn: str, module: str) -> bool:
    """Recognizes types in a CDK module and its reference interfaces."""
    short = module.removeprefix(P)
    return fqn.startswith((f"{module}.", f"{P}interfaces.{short}."))


def _refs(typeref: object) -> list[str]:
    """Finds the type names in a JSII reference, even inside a collection."""
    if not isinstance(typeref, dict):
        return []
    if "fqn" in typeref:
        return [typeref["fqn"]]
    if "collection" in typeref:
        return _refs(typeref["collection"]["elementtype"])
    if "union" in typeref:
        return [f for t in typeref["union"]["types"] for f in _refs(t)]
    return []
