"""Example tools showing A2UI surfaces"""

import typing

import pydantic_ai

import soliplex_a2ui


def name_form_operations(surface_id: str) -> list[dict[str, typing.Any]]:
    """A card asking for a name, with a button sending it back"""
    components = [
        {"id": "root", "component": "Card", "child": "form"},
        {
            "id": "form",
            "component": "Column",
            "children": ["prompt", "name_field", "submit"],
        },
        {
            "id": "prompt",
            "component": "Text",
            "text": "What should I call you?",
        },
        {
            "id": "name_field",
            "component": "TextField",
            "label": "Name",
            "value": {"@path": "/name"},
        },
        {
            "id": "submit",
            "component": "Button",
            "child": "submit_label",
            "variant": "primary",
            "action": {
                "event": {
                    "name": "submit_name",
                    "context": {"name": {"@path": "/name"}},
                },
            },
        },
        {"id": "submit_label", "component": "Text", "text": "Submit"},
    ]
    return soliplex_a2ui.surface_operations(
        surface_id, components, {"name": ""}
    )


async def name_form(
    ctx: pydantic_ai.RunContext,
) -> pydantic_ai.ToolReturn:
    """Show the user a form asking for their name"""
    tool_call_id = ctx.tool_call_id or "unknown"
    operations = name_form_operations(f"name_form_{tool_call_id}")

    return pydantic_ai.ToolReturn(
        return_value=(
            "Showed the user a form asking for their name. "
            "Their answer arrives as an 'A2UI user action' message."
        ),
        metadata=[soliplex_a2ui.surface_event(tool_call_id, operations)],
    )
