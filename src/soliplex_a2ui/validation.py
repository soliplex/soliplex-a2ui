"""Why a renderer would reject a surface, phrased for the generating model

Strict validation comes from `a2ui-core`. Its errors are rewritten as one
line per problem. A layout that passes it is checked for two mistakes it
lets through: a v0.9 binding or call, and a component with two parents.
"""

from __future__ import annotations

import re
import typing

from a2ui.core import basic_catalog as a2ui_basic_catalog
from a2ui.core.processing import message_processor as a2ui_message_processor
from a2ui.core.validation import payload_validator as a2ui_payload_validator

import soliplex_a2ui

CATALOG = a2ui_basic_catalog.BasicCatalog(soliplex_a2ui.PROTOCOL_VERSION)

Components = list[dict[str, typing.Any]]


def validation_errors(operations: list[dict[str, typing.Any]]) -> list[str]:
    """Messages describing why a renderer would reject the operations"""
    processor = a2ui_message_processor.MessageProcessor(
        catalogs=[CATALOG],
        options=a2ui_message_processor.MessageProcessorOptions(
            validation_config=a2ui_payload_validator.STRICT_VALIDATION,
        ),
    )
    components = _components(operations)
    by_id = {c["id"]: c for c in components if isinstance(c.get("id"), str)}
    errors = [
        line
        for error in processor.process_messages_with_errors(operations)
        for line in readable(error["error"], by_id)
    ]
    if errors:
        return errors
    return spelling_errors(components) + placement_errors(components)


def _components(operations: list[dict[str, typing.Any]]) -> Components:
    """The components the operations update, skipping malformed ones

    Strict validation reports the malformed ones.
    """
    components: Components = []
    for operation in operations:
        update = operation.get("updateComponents")
        if isinstance(update, dict) and isinstance(
            update.get("components"), list
        ):
            components += [
                c for c in update["components"] if isinstance(c, dict)
            ]
    return components


def _old_spelling(value: typing.Any) -> str | None:
    """'path' or 'call' when the value is a v0.9 binding or function call"""
    if not isinstance(value, dict):
        return None
    if value.keys() == {"path"} and isinstance(value["path"], str):
        return "path"
    if isinstance(value.get("call"), str) and value.keys() <= {
        "call",
        "args",
        "catalogId",
    }:
        return "call"
    return None


def spelling_errors(components: Components) -> list[str]:
    """Bindings and function calls written in v0.9 instead of 1.0

    `a2ui-core` accepts `path` and `call` as well as `@path` and `@call`,
    but a 1.0 renderer only reads the latter. The context of an action event
    and the args of a function call map names to values, so the names
    themselves are not tested.
    """
    errors: list[str] = []

    def visit(value: typing.Any, where: str, component_id: str) -> None:
        spelling = _old_spelling(value)
        if spelling is not None:
            errors.append(
                f"component '{component_id}' {where}: write "
                f'{{"@{spelling}": ...}}, not {{"{spelling}": ...}}'
            )
        if isinstance(value, dict):
            name_maps = set()
            if where.endswith("action.event"):
                name_maps.add("context")
            if "@call" in value or "call" in value:
                name_maps.add("args")
            for key, item in value.items():
                path = f"{where}.{key}" if where else key
                if key in name_maps and isinstance(item, dict):
                    for name, entry in item.items():
                        visit(entry, f"{path}.{name}", component_id)
                else:
                    visit(item, path, component_id)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                visit(item, f"{where}[{index}]", component_id)

    for component in components:
        visit(component, "", component["id"])
    return errors


def placement_errors(components: Components) -> list[str]:
    """Components referenced by more than one parent"""
    places: dict[str, list[str]] = {}
    for component in components:
        spec = CATALOG.component_ref_map[component["component"]]
        for ref, path in spec.extract_child_references(component):
            places.setdefault(ref, []).append(f"{component['id']}.{path}")
    errors = []
    for ref, paths in places.items():
        if len(paths) > 1:
            error = (
                f"component '{ref}' is placed more than once, by "
                f"{' and '.join(paths)}: a component goes in one place."
            )
            if any(path.endswith(".trigger") for path in paths):
                error += (
                    " A Modal shows its trigger where the Modal is placed."
                )
            errors.append(error)
    return errors


# Each failing component's lines start with its type, the first also with
# "Validation failed for component".
COMPONENT_PREFIX = re.compile(
    r"^(Validation failed for component )?'[^']*': (?=components\.)"
)
COMPONENT_ID = re.compile(r"^components\.([^.:\s]+)")
DIAGNOSTIC = re.compile(
    r"^components\.(?P<id>[^.:\s]+)\.?(?P<path>[^:]*): (?P<problem>.*)$"
)
VALIDATOR = re.compile(r"(function-(after|before|wrap|plain)|list)\[")
BRANCHES = {
    "ActionEventWrapper": "event",
    "ActionFunctionCallWrapper": "functionCall",
}


def readable(
    error: dict[str, typing.Any],
    components: dict[str, dict[str, typing.Any]],
) -> list[str]:
    """One line per problem, without pydantic's validator names or repeats

    Lines about the union alternative an action does not take are dropped,
    unless that would drop them all. Anything not shaped as a component
    diagnostic passes through unchanged.
    """
    message = error["message"]
    if error.get("code") != "VALIDATION_FAILED":
        return [message]
    lines: list[str] = []
    dropped: list[str] = []
    for raw in message.splitlines():
        stripped = COMPONENT_PREFIX.sub("", raw)
        named = COMPONENT_ID.match(stripped)
        component = components.get(named[1], {}) if named else {}
        line, branches = without_validators(stripped, keys_of(component))
        found = DIAGNOSTIC.match(line)
        if found is None:
            lines.append(raw)
            continue
        action = component.get("action")
        taken = {"event", "functionCall"} & (
            action.keys() if isinstance(action, dict) else set()
        )
        path = f" {found['path']}" if found["path"] else ""
        rewritten = f"component '{found['id']}'{path}: {found['problem']}"
        if len(taken) == 1 and branches and not branches & taken:
            dropped.append(rewritten)
        else:
            lines.append(rewritten)
    return list(dict.fromkeys(lines or dropped))


def keys_of(value: typing.Any) -> set[str]:
    """Every key in a JSON value, at any depth"""
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in keys_of(v)}
    if isinstance(value, list):
        return {k for v in value for k in keys_of(v)}
    return set()


def without_validators(text: str, keys: set[str]) -> tuple[str, set[str]]:
    """The text without pydantic's `name[...]` validator segments

    Also returns the union branches those segments named. A segment that is
    one of the component's own `keys` is a property, and stays.
    """
    kept: list[str] = []
    branches: set[str] = set()
    i = 0
    while i < len(text):
        found = VALIDATOR.match(text, i)
        if found is None or (i > 0 and text[i - 1] not in ".'"):
            kept.append(text[i])
            i += 1
            continue
        depth, j = 0, found.end() - 1
        while j < len(text):
            depth += {"[": 1, "]": -1}.get(text[j], 0)
            if depth == 0:
                break
            j += 1
        else:
            kept.append(text[i:])
            break
        if text[i : j + 1] in keys:
            kept.append(text[i : j + 1])
            i = j + 1
            continue
        inner = text[found.end() : j]
        branches |= {
            branch for name, branch in BRANCHES.items() if name in inner
        }
        i = j + 1
    cleaned = re.sub(r"\.{2,}", ".", "".join(kept))
    cleaned = cleaned.replace(".:", ":").replace(".'", "'").replace("'.", "'")
    return cleaned, branches
