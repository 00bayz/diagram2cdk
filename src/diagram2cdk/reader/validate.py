"""Checks the vision model's replies before the pipeline uses them.

The reader sometimes wraps its JSON in prose or gives a service label
where the prompt asks for an ID. We handle those cases here and collect
the problems we find so the reader can fix them in one reply.
"""

import collections
import json
import re

import pydantic

from diagram2cdk.schema import Connection, Service


def _items(raw: str, key: str) -> tuple[list[object] | None, list[str]]:
    """Reads the list under key from the reply's JSON object.

    Args:
        raw: Text returned by the model. It may include a <think> block or
            Markdown code fences around the JSON.
        key: "services" or "connections".

    Returns:
        A tuple of the items and an empty error list on success, or None
        and a list containing the problem.
    """
    text = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL)
    # Take the outer braces so the parser gets the object and its nested
    # entries even when prose or code fences surround it.
    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if match is None:
        return None, [
            (
                "The response does not contain a complete JSON object "
                "(it is missing or was cut off)."
            )
        ]
    try:
        data = json.loads(match.group())
    except json.JSONDecodeError as e:
        return None, [f"Invalid JSON: {e}"]
    items = data.get(key)
    if not isinstance(items, list):
        return None, [f"{key}: must be a list."]
    return items, []


def _check_each[M: pydantic.BaseModel](
    items: list[object], key: str, model: type[M]
) -> tuple[list[M], list[str]]:
    """Checks each entry so one bad item can't hide problems in the others.

    Args:
        items: The entries in the reply's list.
        key: The list name to use in errors such as "services.0.type".
        model: The Pydantic class to validate each entry against.

    Returns:
        A tuple of the valid entries and the errors from the other entries.
    """
    parsed: list[M] = []
    errors: list[str] = []
    for i, item in enumerate(items):
        try:
            parsed.append(model.model_validate(item))
        except pydantic.ValidationError as e:
            errors += [
                ".".join(str(p) for p in (key, i, *err["loc"]))
                + ": "
                + err["msg"]
                for err in e.errors()
            ]
    return parsed, errors


def assign_ids(services: list[Service]) -> None:
    """Assigns service IDs in place from their labels.

    "Search Books" becomes search_books, and a repeated base gets a suffix
    like search_books_2. If the cleaned label is empty, we use the type and
    position, e.g. lambda_3 for the third service.

    When the model chose the IDs, it called two functions "lambda". We
    assign the IDs here so the arrow pass can tell them apart.

    Args:
        services: The services in the order the reader returned them.
    """
    seen = collections.Counter()
    for position, service in enumerate(services, start=1):
        base = re.sub(r"[^a-z0-9]+", "_", service.label.lower()).strip("_")
        base = base or f"{service.type}_{position}"
        seen[base] += 1
        service.id = base if seen[base] == 1 else f"{base}_{seen[base]}"


def validate_services(raw: str) -> tuple[list[Service] | None, list[str]]:
    """Checks the first reader reply and assigns service IDs.

    Args:
        raw: The reader's reply for the service pass.

    Returns:
        (services, []) if the reply is valid, otherwise (None, errors) with
        the problems to send back for correction.
    """
    items, errors = _items(raw, "services")
    if items is None:
        return None, errors
    services, errors = _check_each(items, "services", Service)
    if errors:
        return None, errors
    assign_ids(services)
    return services, []


def validate_connections(
    raw: str, services: list[Service]
) -> tuple[list[Connection] | None, list[str]]:
    """Checks the reader's arrows against the services from the first pass.

    Try an exact ID first. If the reader gives a label, match it ignoring
    case when it identifies just one service. Requiring exact IDs keeps
    "Worker" from being taken as worker when worker and worker_2 share
    that label. If neither lookup works, report the endpoint and list the
    IDs the reader can use.

    Args:
        raw: The reader's reply for the arrow pass.
        services: The services with their IDs and labels from the first pass.

    Returns:
        (connections, []) if the reply is valid, otherwise (None, errors).
        A diagram can have no arrows, so ([], []) is a valid result.
    """
    items, errors = _items(raw, "connections")
    if items is None:
        return None, errors
    connections, errors = _check_each(items, "connections", Connection)
    ids = [s.id for s in services]
    id_list = ", ".join(ids)
    labels = collections.Counter(s.label.lower() for s in services)
    by_label = {
        s.label.lower(): s.id
        for s in services
        if s.label and labels[s.label.lower()] == 1
    }
    for conn in connections:
        for end in ("source", "target"):
            name = getattr(conn, end)
            if name in ids:
                continue
            if name.lower() in by_label:
                setattr(conn, end, by_label[name.lower()])
            else:
                errors.append(
                    f"Connection {conn.source} -> {conn.target}: '{name}' is "
                    f"not a service id; use one of: {id_list}."
                )
    if errors:
        return None, errors
    return connections, []
