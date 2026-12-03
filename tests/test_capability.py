import copy
import json
from types import SimpleNamespace

import pytest
from pydantic_ai import Agent
from pydantic_ai import exceptions as ai_exc
from pydantic_ai import messages as ai_messages
from pydantic_ai import usage as ai_usage
from pydantic_ai.models import function as ai_function

import soliplex_a2ui
from soliplex_a2ui import capability as a2ui_capability
from soliplex_a2ui import validation

SURFACE_ID = "surface_s1"
DATA = {"person": {"name": "Ada", "tags": ["x"]}, "note": None}
VALID_COMPONENTS = [
    {"id": "root", "component": "Card", "child": "col"},
    {"id": "col", "component": "Column", "children": ["title", "name"]},
    {"id": "title", "component": "Text", "text": "Person"},
    {"id": "name", "component": "Text", "text": {"@path": "/person/name"}},
]


def _components(mutate):
    components = copy.deepcopy(VALID_COMPONENTS)
    mutate(components)
    return components


def test_surface_operations():
    found = a2ui_capability.surface_operations(
        SURFACE_ID, VALID_COMPONENTS, DATA
    )

    assert found == [
        {
            "version": "1.0",
            "createSurface": {
                "surfaceId": SURFACE_ID,
                "catalogId": soliplex_a2ui.BASIC_CATALOG_ID,
            },
        },
        {
            "version": "1.0",
            "updateComponents": {
                "surfaceId": SURFACE_ID,
                "components": VALID_COMPONENTS,
            },
        },
        {
            "version": "1.0",
            "updateDataModel": {
                "surfaceId": SURFACE_ID,
                "path": "/",
                "value": DATA,
            },
        },
    ]


def _no_root(cs):
    cs[0]["id"] = "card"


def _layout_call(info, components):
    (output_tool,) = info.output_tools
    return ai_messages.ModelResponse(
        parts=[
            ai_messages.ToolCallPart(
                tool_name=output_tool.name,
                args={"components": components},
            )
        ]
    )


def _calling_model(generator, data=DATA):
    """One function model for both agents

    The calling agent calls 'generate_a2ui' and then answers. 'generator'
    answers the generating agent, which is the only one offered an output
    tool.
    """

    def respond(messages, info):
        if info.output_tools:
            return generator(messages, info)
        last = messages[-1].parts[-1]
        if isinstance(last, ai_messages.ToolReturnPart):
            return ai_messages.ModelResponse(
                parts=[ai_messages.TextPart(content="done")]
            )
        return ai_messages.ModelResponse(
            parts=[
                ai_messages.ToolCallPart(
                    tool_name="generate_a2ui",
                    args={"description": "a person card", "data": data},
                    tool_call_id="call1",
                )
            ]
        )

    return ai_function.FunctionModel(respond)


def _tool_return(result):
    (part,) = [
        part
        for message in result.all_messages()
        for part in message.parts
        if isinstance(part, ai_messages.ToolReturnPart)
        and part.tool_name == "generate_a2ui"
    ]
    return part


class _Generator:
    """Answer the generating agent's requests in order."""

    def __init__(self, *responses):
        self.responses = responses
        self.calls = []
        self.infos = []

    def __call__(self, messages, info):
        response = self.responses[len(self.calls)]
        self.calls.append(messages)
        self.infos.append(info)
        return response(info)


def _valid(info):
    return _layout_call(info, VALID_COMPONENTS)


def _invalid(info):
    return _layout_call(info, _components(_no_root))


def _malformed(info):
    (output_tool,) = info.output_tools
    return ai_messages.ModelResponse(
        parts=[
            ai_messages.ToolCallPart(
                tool_name=output_tool.name,
                args={"components": "not a list"},
            )
        ]
    )


def _agent(generator, **kwargs):
    return Agent(
        _calling_model(generator),
        capabilities=[a2ui_capability.A2UICapability(**kwargs)],
    )


async def test_generate_a2ui_paints_surface():
    generator = _Generator(_valid)
    data = copy.deepcopy(DATA)
    agent = Agent(
        _calling_model(generator, data=data),
        capabilities=[a2ui_capability.A2UICapability()],
    )

    result = await agent.run("show Ada")

    part = _tool_return(result)
    exp_operations = a2ui_capability.surface_operations(
        "ui-1", VALID_COMPONENTS, DATA
    )
    assert part.metadata == [
        soliplex_a2ui.surface_event("call1", exp_operations)
    ]
    assert a2ui_capability.placement_fence("ui-1") in part.content
    # The data model holds the calling agent's data, and the calling
    # agent's copy is unchanged.
    (event,) = part.metadata
    assert event.content["a2ui_operations"][2]["updateDataModel"]["value"] == (
        DATA
    )
    assert data == DATA
    (prompt,) = [
        p
        for p in generator.calls[0][0].parts
        if isinstance(p, ai_messages.UserPromptPart)
    ]
    assert "a person card" in prompt.content
    assert json.dumps(DATA) in prompt.content


async def test_generate_a2ui_prompt_keeps_non_ascii_data():
    generator = _Generator(_valid)
    agent = Agent(
        _calling_model(generator, data={"person": {"name": "Γιώργης"}}),
        capabilities=[a2ui_capability.A2UICapability()],
    )

    await agent.run("show Γιώργης")

    (prompt,) = [
        p
        for p in generator.calls[0][0].parts
        if isinstance(p, ai_messages.UserPromptPart)
    ]
    assert '{"person": {"name": "Γιώργης"}}' in prompt.content


async def test_generate_a2ui_uses_calling_model_settings():
    generator = _Generator(_valid)

    await _agent(generator).run(
        "show Ada", model_settings={"temperature": 0.25}
    )

    (info,) = generator.infos
    assert info.model_settings == {"temperature": 0.25}


async def test_generating_agent_instructions_carry_catalog():
    generator = _Generator(_valid)

    await _agent(generator).run("show Ada")

    request = generator.calls[0][0]
    assert soliplex_a2ui.BASIC_CATALOG_ID in request.instructions
    assert '"TextField"' in request.instructions


async def test_calling_agent_instructions_explain_user_actions():
    generator = _Generator(_valid)
    prefix = soliplex_a2ui.USER_ACTION_PREFIX.rstrip()

    result = await _agent(generator).run("show Ada")

    calling_request = result.all_messages()[0]
    assert f'"{prefix}"' in calling_request.instructions
    generating_request = generator.calls[0][0]
    assert prefix not in generating_request.instructions


def test_generating_instructions_explain_agent_actions():
    """A submit button sends an event to the agent, not 'openUrl'

    Without this rule, live models give a form's Submit button
    'openUrl("#submit")', and the click never reaches the agent.
    """
    instructions = a2ui_capability.GENERATING_INSTRUCTIONS

    assert '"action": {"event": {"name":' in instructions
    assert '"context"' in instructions
    assert "openUrl" in instructions


async def test_generate_a2ui_retries_invalid_layout():
    generator = _Generator(_invalid, _valid)

    result = await _agent(generator).run("show Ada")

    part = _tool_return(result)
    assert part.metadata is not None
    # The second attempt is told what the validator rejected.
    assert "Missing root component" in str(generator.calls[1][-1])
    # calling agent: call + answer, generating agent: two attempts
    assert result.usage.requests == 4


async def test_generate_a2ui_reports_exhausted_validation():
    generator = _Generator(_invalid, _invalid)

    result = await _agent(generator, max_retries=1).run("show Ada")

    part = _tool_return(result)
    assert part.metadata is None
    assert part.content.startswith("Could not generate a valid surface")
    assert "Missing root component" in part.content


async def test_generate_a2ui_reports_exhausted_malformed_output():
    generator = _Generator(_malformed, _malformed)

    result = await _agent(generator, max_retries=1).run("show Ada")

    part = _tool_return(result)
    assert part.metadata is None
    assert part.content.startswith("Could not generate a valid surface")
    assert "components" in part.content


class InvalidProviderResponse(ai_exc.UnexpectedModelBehavior):
    def __init__(self):
        super().__init__("invalid provider response")


async def test_generate_a2ui_propagates_provider_failure():
    def broken(info):
        raise InvalidProviderResponse()

    with pytest.raises(
        ai_exc.UnexpectedModelBehavior, match="invalid provider response"
    ):
        await _agent(_Generator(broken)).run("show Ada")


async def test_generate_a2ui_respects_usage_limits():
    generator = _Generator(_invalid, _invalid, _invalid, _invalid)

    with pytest.raises(ai_exc.UsageLimitExceeded):
        await _agent(generator).run(
            "show Ada",
            usage_limits=ai_usage.UsageLimits(request_limit=2),
        )

    # The calling agent's first request and one generating request reach
    # the limit. The next generating request is refused.
    assert len(generator.calls) == 1


async def test_generate_a2ui_uses_configured_model():
    calling_generator = _Generator()
    generator = _Generator(_valid)
    capability = a2ui_capability.A2UICapability(
        model=ai_function.FunctionModel(generator)
    )
    agent = Agent(_calling_model(calling_generator), capabilities=[capability])

    result = await agent.run("show Ada")

    assert _tool_return(result).metadata is not None
    assert len(generator.calls) == 1
    assert calling_generator.calls == []


async def test_generate_a2ui_configured_model_ignores_calling_settings():
    generator = _Generator(_valid)
    capability = a2ui_capability.A2UICapability(
        model=ai_function.FunctionModel(generator)
    )
    agent = Agent(_calling_model(_Generator()), capabilities=[capability])

    await agent.run("show Ada", model_settings={"temperature": 0.25})

    (info,) = generator.infos
    assert not info.model_settings


def test_generating_model_requires_request_response_model():
    capability = a2ui_capability.A2UICapability()
    # A run whose model is not a request-response 'Model', e.g. realtime.
    ctx = SimpleNamespace(model=object())

    with pytest.raises(a2ui_capability.NoGeneratingModel):
        capability._generating_model(ctx)  # ty: ignore[invalid-argument-type]


def test_generating_instructions_keep_catalog_guidelines_not_its_examples():
    instructions = a2ui_capability.GENERATING_INSTRUCTIONS

    assert "## Catalog Guidelines" in instructions
    assert "## Examples" not in instructions
    assert "createSurface" not in instructions


def test_generating_instructions_hold_an_example_in_the_output_shape():
    instructions = a2ui_capability.GENERATING_INSTRUCTIONS
    answer = {"components": a2ui_capability.EXAMPLE_COMPONENTS}

    assert a2ui_capability.EXAMPLE_DESCRIPTION in instructions
    assert json.dumps(a2ui_capability.EXAMPLE_DATA) in instructions
    assert json.dumps(answer) in instructions


def test_the_example_is_a_valid_surface():
    operations = a2ui_capability.surface_operations(
        "example",
        a2ui_capability.EXAMPLE_COMPONENTS,
        a2ui_capability.EXAMPLE_DATA,
    )

    assert validation.validation_errors(operations) == []


def _surface_ids(result):
    return [
        event.content["a2ui_operations"][0]["createSurface"]["surfaceId"]
        for message in result.all_messages()
        for part in message.parts
        if isinstance(part, ai_messages.ToolReturnPart) and part.metadata
        for event in part.metadata
    ]


def _earlier_call(tool_name, tool_call_id):
    return [
        ai_messages.ModelRequest(
            parts=[ai_messages.UserPromptPart(content="earlier")]
        ),
        ai_messages.ModelResponse(
            parts=[
                ai_messages.ToolCallPart(
                    tool_name=tool_name,
                    args={"description": "x", "data": {}},
                    tool_call_id=tool_call_id,
                )
            ]
        ),
        ai_messages.ModelRequest(
            parts=[
                ai_messages.ToolReturnPart(
                    tool_name=tool_name,
                    content="shown",
                    tool_call_id=tool_call_id,
                )
            ]
        ),
        ai_messages.ModelResponse(parts=[ai_messages.TextPart("ok")]),
    ]


async def test_generate_a2ui_numbers_surfaces_after_the_threads_earlier_ones():
    agent = _agent(_Generator(_valid))
    history = [
        *_earlier_call("generate_a2ui", "earlier"),
        *_earlier_call("search", "other"),
    ]

    result = await agent.run("show Ada", message_history=history)

    assert _surface_ids(result) == ["ui-2"]
    (part,) = [
        part
        for message in result.new_messages()
        for part in message.parts
        if isinstance(part, ai_messages.ToolReturnPart)
    ]
    assert a2ui_capability.placement_fence("ui-2") in part.content


async def test_generate_a2ui_numbers_parallel_calls_in_order():
    def respond(messages, info):
        if info.output_tools:
            return _valid(info)
        if isinstance(messages[-1].parts[-1], ai_messages.ToolReturnPart):
            return ai_messages.ModelResponse(
                parts=[ai_messages.TextPart(content="done")]
            )
        return ai_messages.ModelResponse(
            parts=[
                ai_messages.ToolCallPart(
                    tool_name="generate_a2ui",
                    args={"description": "a person card", "data": DATA},
                    tool_call_id=tool_call_id,
                )
                for tool_call_id in ("first", "second")
            ]
        )

    agent = Agent(
        ai_function.FunctionModel(respond),
        capabilities=[a2ui_capability.A2UICapability()],
    )

    result = await agent.run("show two")

    assert sorted(_surface_ids(result)) == ["ui-1", "ui-2"]
    by_call = {
        event.message_id: event.content["a2ui_operations"][0]["createSurface"][
            "surfaceId"
        ]
        for message in result.all_messages()
        for part in message.parts
        if isinstance(part, ai_messages.ToolReturnPart) and part.metadata
        for event in part.metadata
    }
    assert by_call == {
        "a2ui-surface-first": "ui-1",
        "a2ui-surface-second": "ui-2",
    }


def test_surface_id_for_a_call_missing_from_the_messages_takes_the_next():
    messages = _earlier_call("generate_a2ui", "earlier")

    found = a2ui_capability.surface_id_for(messages, "generate_a2ui", "new")

    assert found == "ui-2"


def test_surface_id_for_counts_a_repeated_call_once():
    messages = [
        *_earlier_call("generate_a2ui", "earlier"),
        *_earlier_call("generate_a2ui", "earlier"),
        *_earlier_call("generate_a2ui", "later"),
    ]

    found = a2ui_capability.surface_id_for(messages, "generate_a2ui", "later")

    assert found == "ui-2"


def test_placement_fence():
    assert a2ui_capability.placement_fence("ui-3") == "```a2ui\nui-3\n```"


def test_calling_agent_instructions_set_the_policy_and_placement():
    instructions = a2ui_capability.AGENT_INSTRUCTIONS

    # When to use the tool, and when markdown is enough.
    assert "on your own initiative" in instructions
    assert "whenever the user asks for an interface" in instructions
    assert "Never use it for what markdown can show: tables" in instructions
    assert "markdown table, not an interface" in instructions
    # A form never stands between the user and a typed answer.
    assert "reply in text" in instructions
    assert "never asks the user for permission" in instructions
    # How to place a surface.
    assert a2ui_capability.placement_fence("ui-1") in instructions
