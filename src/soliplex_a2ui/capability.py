"""A capability that lets an agent show generated A2UI surfaces

The calling agent describes a surface and passes its data. A separate
generating agent writes the components, and only it holds the catalog.
The data reaches the client exactly as the calling agent passed it.
"""

from __future__ import annotations

import dataclasses
import json
import typing

import pydantic
from pydantic_ai import Agent
from pydantic_ai import RunContext
from pydantic_ai import ToolReturn
from pydantic_ai import capabilities as ai_capabilities
from pydantic_ai import exceptions as ai_exc
from pydantic_ai import messages as ai_messages
from pydantic_ai import models as ai_models
from pydantic_ai import toolsets as ai_toolsets

import soliplex_a2ui
from soliplex_a2ui import validation

DEFAULT_MAX_RETRIES = 3
_OUTPUT_RETRIES_EXHAUSTED = "Exceeded maximum output retries"
SURFACE_ID_PREFIX = "ui-"


def placement_fence(surface_id: str) -> str:
    """The fenced block that places a surface in an agent's reply"""
    return f"```{soliplex_a2ui.PLACEMENT_FENCE_LANGUAGE}\n{surface_id}\n```"


AGENT_INSTRUCTIONS = (
    "The 'generate_a2ui' tool shows the user an interface inside your "
    "reply. Use it:\n"
    "- to show what markdown cannot, such as content split across tabs, "
    "or cards that carry images and buttons;\n"
    "- on your own initiative, to offer a short form when a few choices "
    "(checkboxes, toggles, a pick from a list) would tell you what you "
    "need to answer well. Keep it to a handful of questions, and tell the "
    "user they can also just reply in text;\n"
    "- whenever the user asks for an interface.\n"
    "Never use it for what markdown can show: tables, lists, headings, "
    "code and prose. A comparison laid out in rows and columns is a "
    "markdown table, not an interface.\n\n"
    "Call the tool before writing the part of your reply around it. Its "
    f"result names the surface, e.g. '{SURFACE_ID_PREFIX}1'. To place the "
    "surface in your reply, write these lines on their own where it "
    f"belongs:\n{placement_fence(f'{SURFACE_ID_PREFIX}1')}\n"
    "Place each surface once. A surface you do not place shows after "
    "your reply.\n\n"
    "When the user acts on an interface, for instance by pressing a "
    "button, you receive a user message starting with "
    f'"{soliplex_a2ui.USER_ACTION_PREFIX.rstrip()}", followed by JSON. '
    "In it, 'name' is the action, 'surfaceId' is the surface it came "
    "from, and 'context' holds the submitted values. Treat it as the "
    "user's answer to that surface. A reply typed in text answers a form "
    "just as well, and a form never asks the user for permission."
)
EXAMPLE_DESCRIPTION = (
    "A shopping list: its title, each item with a Remove button, and a "
    "field with an Add button for a new item."
)
EXAMPLE_DATA = {"title": "Groceries", "items": [{"name": "Milk"}]}
EXAMPLE_COMPONENTS = [
    {"id": "root", "component": "Card", "child": "body"},
    {
        "id": "body",
        "component": "Column",
        "children": ["title", "items", "new_item", "add"],
    },
    {"id": "title", "component": "Text", "text": {"@path": "/title"}},
    {
        "id": "items",
        "component": "List",
        "children": {"path": "/items", "componentId": "item"},
    },
    {"id": "item", "component": "Row", "children": ["name", "remove"]},
    {"id": "name", "component": "Text", "text": {"@path": "name"}},
    {
        "id": "remove",
        "component": "Button",
        "child": "remove_label",
        "action": {
            "event": {"name": "remove", "context": {"name": {"@path": "name"}}}
        },
    },
    {"id": "remove_label", "component": "Text", "text": "Remove"},
    {
        "id": "new_item",
        "component": "TextField",
        "label": "New item",
        "value": {"@path": "/new_item"},
    },
    {
        "id": "add",
        "component": "Button",
        "child": "add_label",
        "action": {
            "event": {
                "name": "add",
                "context": {"name": {"@path": "/new_item"}},
            }
        },
    },
    {"id": "add_label", "component": "Text", "text": "Add"},
]


def _catalog_for_prompt() -> dict[str, typing.Any]:
    """The catalog without the examples in its instructions

    Those examples are A2UI messages, not the components list the
    generating agent answers with.
    """
    catalog = validation.CATALOG.to_json()
    guidelines = catalog["instructions"].split("## Examples")[0]
    return {**catalog, "instructions": guidelines.rstrip()}


GENERATING_INSTRUCTIONS = (
    "You design A2UI user interfaces. Given a description and a data "
    "model, return the components of one surface, as a flat list in the "
    f"A2UI {soliplex_a2ui.PROTOCOL_VERSION} format of the catalog below.\n"
    "- One component has the id 'root'. Every other component is reached "
    "from it through 'child' or 'children'.\n"
    "- Show values from the data model by binding to them with a JSON "
    'pointer, e.g. {"@path": "/title"}. Never copy values into the '
    "components.\n"
    "- To repeat a component for each item of a list in the data model, "
    'give its parent "children": {"path": "/items", "componentId": '
    '"item_template"}. Inside the template, bind to the item\'s fields '
    'with paths that do not start with "/", e.g. {"@path": "name"}: a '
    'path starting with "/" reads from the root of the data model, not '
    "from the item.\n"
    "- When the user is to fill in an input, bind it to a path missing "
    "from the data model.\n"
    "- A button that sends something back (submit, choose, confirm) has "
    '"action": {"event": {"name": "<verb>", "context": {...}}}, where '
    '"context" binds each value to send to the agent, e.g. '
    '{"title": {"@path": "/title"}}. The click reaches the agent with '
    'those values. Use "openUrl" only to open a real web address.\n'
    '- Bindings use "@path", never "path", and function calls use "@call", '
    'never "call".\n'
    "- Use only the components and properties defined in the catalog.\n\n"
    "An example of the shape, not of your task.\n"
    f"{EXAMPLE_DESCRIPTION}\n\n"
    f"Data model:\n{json.dumps(EXAMPLE_DATA)}\n\n"
    f"Answer:\n{json.dumps({'components': EXAMPLE_COMPONENTS})}\n\n"
    f"Catalog:\n{json.dumps(_catalog_for_prompt())}"
)


class NoGeneratingModel(ai_exc.UserError):
    def __init__(self, model):
        self.model = model
        super().__init__(
            f"The calling agent's model {model!r} cannot run the generating "
            "agent. Set 'model' on A2UICapability."
        )


class SurfaceLayout(pydantic.BaseModel):
    components: list[dict[str, typing.Any]] = pydantic.Field(
        description="The surface's components, a flat list including 'root'",
    )


def surface_operations(
    surface_id: str,
    components: list[dict[str, typing.Any]],
    data: dict[str, typing.Any],
) -> list[dict[str, typing.Any]]:
    """The A2UI messages that create one surface with its data model"""

    def message(kind: str, **body) -> dict[str, typing.Any]:
        return {
            "version": soliplex_a2ui.PROTOCOL_VERSION,
            kind: {"surfaceId": surface_id, **body},
        }

    return [
        message("createSurface", catalogId=soliplex_a2ui.BASIC_CATALOG_ID),
        message("updateComponents", components=components),
        message("updateDataModel", path="/", value=data),
    ]


def surface_id_for(
    messages: typing.Sequence[ai_messages.ModelMessage],
    tool_name: str,
    tool_call_id: str,
) -> str:
    """The short, thread-unique id of the surface one tool call shows

    Surfaces are numbered in the order of the calls to 'tool_name' in
    'messages', which hold the thread's earlier runs when the client sends
    its history. A call missing from them takes the next number.
    """
    call_ids: list[str] = []
    for message in messages:
        if not isinstance(message, ai_messages.ModelResponse):
            continue
        for part in message.parts:
            if (
                isinstance(part, ai_messages.ToolCallPart)
                and part.tool_name == tool_name
                and part.tool_call_id not in call_ids
            ):
                call_ids.append(part.tool_call_id)
    if tool_call_id in call_ids:
        number = call_ids.index(tool_call_id) + 1
    else:
        number = len(call_ids) + 1
    return f"{SURFACE_ID_PREFIX}{number}"


@dataclasses.dataclass
class A2UICapability(ai_capabilities.AbstractCapability[typing.Any]):
    """Give an agent a 'generate_a2ui' tool that shows a surface

    The generating agent runs on 'model', or on the calling agent's model
    and model settings when 'model' is not set, and shares the calling
    run's usage and usage limits. It retries invalid layouts up to
    'max_retries' times.
    """

    model: ai_models.Model | str | None = None
    max_retries: int = DEFAULT_MAX_RETRIES

    def get_instructions(self) -> str:
        return AGENT_INSTRUCTIONS

    def get_toolset(self) -> ai_toolsets.FunctionToolset[typing.Any]:
        async def generate_a2ui(
            ctx: RunContext[typing.Any],
            description: str,
            data: dict[str, typing.Any],
        ) -> ToolReturn | str:
            """Show the user an interface inside your reply: a comparison,
            a card, a short form, ...

            Args:
                description: What the interface shows and how it is laid
                    out, in words.
                data: The values the interface shows, as a JSON object.
                    They reach the user unchanged. Leave out what the user
                    is to fill in.
            """
            return await self._generate(ctx, description, data)

        return ai_toolsets.FunctionToolset([generate_a2ui])

    def _generating_model(
        self, ctx: RunContext[typing.Any]
    ) -> ai_models.Model | str:
        if self.model is not None:
            return self.model
        if isinstance(ctx.model, ai_models.Model):
            return ctx.model
        raise NoGeneratingModel(ctx.model)

    async def _generate(
        self,
        ctx: RunContext[typing.Any],
        description: str,
        data: dict[str, typing.Any],
    ) -> ToolReturn | str:
        assert ctx.tool_call_id is not None
        surface_id = surface_id_for(
            ctx.messages, ctx.tool_name or "generate_a2ui", ctx.tool_call_id
        )

        agent = Agent(
            self._generating_model(ctx),
            output_type=SurfaceLayout,
            instructions=GENERATING_INSTRUCTIONS,
            retries=self.max_retries,
        )

        @agent.output_validator
        def check(layout: SurfaceLayout) -> SurfaceLayout:
            operations = surface_operations(
                surface_id, layout.components, data
            )
            errors = validation.validation_errors(operations)
            if errors:
                raise ai_exc.ModelRetry("\n".join(errors))
            return layout

        data_json = json.dumps(data, ensure_ascii=False)
        prompt = f"{description}\n\nData model:\n{data_json}"
        # The calling run's settings belong to its model, not to 'model'.
        model_settings = ctx.model_settings if self.model is None else None
        try:
            result = await agent.run(
                prompt,
                # '_generating_model' rejects a realtime run, so these are
                # never 'RealtimeModelSettings'.
                model_settings=model_settings,  # ty: ignore[invalid-argument-type]
                usage=ctx.usage,
                usage_limits=ctx.usage_limits,
            )
        except ai_exc.UnexpectedModelBehavior as exc:
            # pydantic-ai raises no dedicated exception for exhausted output
            # retries. Only the message tells them apart from a model or
            # provider failure.
            if not exc.message.startswith(_OUTPUT_RETRIES_EXHAUSTED):
                raise
            return f"Could not generate a valid surface: {exc.__cause__}"

        operations = surface_operations(
            surface_id, result.output.components, data
        )
        return ToolReturn(
            return_value=(
                f"Showed surface '{surface_id}' to the user. To place it "
                "in your reply, write these lines on their own where it "
                f"belongs:\n{placement_fence(surface_id)}\n"
                "Otherwise it shows after your reply. The user's "
                "interaction with it arrives as an 'A2UI user action' "
                "message."
            ),
            metadata=[
                soliplex_a2ui.surface_event(ctx.tool_call_id, operations)
            ],
        )
