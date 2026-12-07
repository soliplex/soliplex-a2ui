import pydantic_ai
from ag_ui import core as agui_core
from pydantic_ai.models import test as ai_test
from pydantic_ai.ui import ag_ui as ai_ag_ui

import soliplex_a2ui
from soliplex_a2ui import examples
from soliplex_a2ui import validation


def test_name_form_passes_validation():
    operations = examples.name_form_operations("s1")

    assert validation.validation_errors(operations) == []


async def test_name_form_streams_surface_activity():
    agent = pydantic_ai.Agent(
        ai_test.TestModel(),
        tools=[examples.name_form],
    )
    run_input = agui_core.RunAgentInput(
        thread_id="thread-1",
        run_id="run-1",
        state={},
        messages=[agui_core.UserMessage(id="m1", content="hi")],
        tools=[],
        context=[],
        forwarded_props=None,
    )
    adapter = ai_ag_ui.AGUIAdapter(agent=agent, run_input=run_input)

    events = [event async for event in adapter.run_stream()]

    (tool_call,) = [
        e for e in events if isinstance(e, agui_core.ToolCallStartEvent)
    ]
    (activity,) = [
        e for e in events if isinstance(e, agui_core.ActivitySnapshotEvent)
    ]
    # The adapter stamps every event it streams.
    assert activity.model_copy(update={"timestamp": None}) == (
        soliplex_a2ui.surface_event(
            tool_call.tool_call_id,
            examples.name_form_operations(
                f"name_form_{tool_call.tool_call_id}"
            ),
        )
    )
    (_, _, data) = activity.content[soliplex_a2ui.OPERATIONS_KEY]
    assert data["updateDataModel"]["value"] == {"name": ""}
