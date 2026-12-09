"""Builds the writer's API reference from installed CDK declarations.

The model sometimes invents a method or misses a wrapper class. Excerpts
from the installed aws-cdk-lib's .d.ts files give it the signatures for
the version we build with. The first prompt gets the service and arrow
types. A fix prompt can add types named in compiler errors.
"""

import functools
import logging
import pathlib
import re

from diagram2cdk import config
from diagram2cdk.schema import Architecture
from diagram2cdk.writer import graph
from diagram2cdk.writer.names import MODULES

log = logging.getLogger(__name__)

LIB = config.CDK_BASE / "node_modules" / "aws-cdk-lib"

# API Gateway builds routes on IResource. Include it alongside RestApi so
# the writer can see addResource and addMethod.
EXTRA = {"api_gateway": [("aws-apigateway", "IResource")]}

# Drop private, protected and static members along with internal
# declarations and boilerplate to keep the excerpts short.
SKIP_MEMBER = re.compile(
    r"^\s*(private|protected|static|/\*\* @internal|\[|readonly node\b)"
)

# A module folder and type name, e.g. ("aws-s3", "Bucket").
Wanted = tuple[str, str]


def for_architecture(
    arch: Architecture, arrows: list[graph.Arrow], seen: set[Wanted]
) -> str:
    """Collects declarations for the services and arrows in the first prompt.

    Args:
        arch: The architecture, with supported services only.
        arrows: The classified arrows whose hints name CDK types.
        seen: Type lookups already requested. Updated as we look up more.

    Returns:
        Excerpts for the main service classes, their props and the types
        named in the arrow hints.
    """
    wanted: list[Wanted] = []
    for service_type in sorted({s.type for s in arch.services}):
        jsii_module, cls = graph.load().classes[service_type].split(".")
        module = jsii_module.replace("_", "-")  # aws_s3 -> aws-s3
        wanted += [(module, cls), (module, f"{cls}Props")]
        wanted += EXTRA.get(service_type, [])
    for arrow in arrows:
        wanted += named_classes(arrow.hint)
    text = _declarations(wanted, seen)
    log.info("Reference: %d characters", len(text))
    return text


def for_errors(errors: str, seen: set[Wanted]) -> str:
    """Finds declarations for types named in compiler errors.

    Both aws-lambda and aws-cloudfront define Function. Search every module
    in seen first so the types we've looked up for this diagram take
    priority. If none defines the name, take the first match elsewhere.

    Args:
        errors: The compiler output to search for type names.
        seen: Type lookups already requested. Updated as we look up more.

    Returns:
        New declaration excerpts for the fix prompt.
    """
    names = set(re.findall(r"'([A-Z]\w+)'", errors))
    names |= set(re.findall(r"type '([A-Z]\w+)", errors))
    names |= set(re.findall(r"typeof (\w+)", errors))
    used = sorted({module for module, _ in seen})
    others = [m for m in MODULES.values() if m not in used]
    out = []
    for name in sorted(names):
        modules = [m for m in used if _find(m, name)]
        modules = modules or [m for m in others if _find(m, name)][:1]
        for module in modules:
            out += declaration(module, name, seen)
    return "\n".join(out)


def where_exported(errors: str) -> str:
    """Suggests CDK import aliases for names the compiler couldn't resolve.

    For example, if the model looks for SqsEventSource in the Lambda
    module, point it to lambdaEventSources.SqsEventSource.
    """
    wrong_module = (
        r"Property '(\w+)' does not exist on type 'typeof import\(\"[^\"]*"
        r"aws-cdk-lib/([\w-]+)/index\"\)'"
    )
    hints = set()
    for name, wrong in re.findall(wrong_module, errors):
        for alias, module in MODULES.items():
            if module != wrong and _find(module, name):
                hints.add(
                    f"- {name} is not in 'aws-cdk-lib/{wrong}'; it is in "
                    f"'aws-cdk-lib/{module}': use {alias}.{name}"
                )
    # The compiler can also report an unqualified name such as RemovalPolicy.
    for name in re.findall(r"Cannot find name '(\w+)'", errors):
        for alias, module in MODULES.items():
            if _find(module, name):
                hints.add(
                    f"- {name} is in 'aws-cdk-lib/{module}', imported as "
                    f"{alias}: use {alias}.{name}"
                )
                break
    return "\n".join(sorted(hints))


def named_classes(hint: str) -> list[Wanted]:
    """Pulls (module folder, type name) pairs out of an arrow hint.

    A hint may use an import alias, like apigateway.LambdaIntegration,
    or a JSII module name, like aws_s3_notifications.SqsDestination.
    """
    found = [
        (MODULES[alias], name)
        for alias, name in re.findall(r"\b([a-z]\w*)\.([A-Z]\w*)", hint)
        if alias in MODULES
    ]
    found += [
        (module.replace("_", "-"), name)
        for module, name in re.findall(r"\b(aws_[a-z0-9_]+)\.([A-Z]\w*)", hint)
    ]
    return found


def declaration(module: str, name: str, seen: set[Wanted]) -> list[str]:
    """Extracts a short declaration and its parent types in the same module.

    Leave out doc comments to keep the focus on the signatures.

    Args:
        module: The CDK module folder to search.
        name: The name of the type to find.
        seen: Type lookups already requested, including misses. Updated
            with this lookup and any parent lookups.

    Returns:
        The declaration lines with their source file, or an empty list
        if the type was already looked up or could not be found.
    """
    if (module, name) in seen:
        return []
    seen.add((module, name))
    found = _find(module, name)
    if found is None:
        return []
    path, lines, start = found
    block, in_comment = [], False
    for line in lines[start:]:
        stripped = line.strip()
        if stripped.startswith("/**") or in_comment:
            in_comment = not stripped.endswith("*/")
            continue
        if stripped and not SKIP_MEMBER.match(line):
            block.append(line)
        if line == "}":
            break
    out = [f"// {module}: {path.relative_to(LIB)}", *block]
    # Include parents so the model sees inherited methods such as
    # grantInvoke, which Lambda's Function gets from FunctionBase.
    parents = re.findall(
        r"extends ([\w., ]+?)(?: implements|\s*\{)", lines[start]
    )
    for parent in parents[0].split(",") if parents else []:
        out += declaration(module, parent.strip().split(".")[-1], seen)
    return out


def _find(module: str, name: str) -> tuple[pathlib.Path, list[str], int] | None:
    """Finds where a module declares an exported type.

    Returns:
        The path, file lines and zero-based line index as a tuple, or None
        if the module has no matching declaration.
    """
    head = re.compile(
        rf"^export (declare )?(abstract )?(class|interface|enum) {name}\b"
    )
    for path, lines in _dts_files(module):
        for i, line in enumerate(lines):
            if head.match(line):
                return path, lines, i
    return None


def _declarations(wanted: list[Wanted], seen: set[Wanted]) -> str:
    """Joins new declarations in the order they were requested."""
    out = []
    for module, name in wanted:
        out += declaration(module, name, seen)
    return "\n".join(out)


@functools.cache
def _dts_files(module: str) -> list[tuple[pathlib.Path, list[str]]]:
    """Caches a module's .d.ts paths and lines across runs in this process."""
    return [
        (path, path.read_text().splitlines())
        for path in sorted((LIB / module).rglob("*.d.ts"))
    ]
