# soliplex-a2ui

[A2UI](https://a2ui.org/) surfaces over [AG-UI](https://docs.ag-ui.com/)
for pydantic-ai agents.

The payloads follow `@ag-ui/a2ui-middleware`:

- `surface_event(tool_call_id, operations)` builds the `ACTIVITY_SNAPSHOT`
  event that carries a surface's A2UI operations to the client. Its
  activity type is `a2ui-surface`. A tool returns it in
  `ToolReturn.metadata`.
- `surface_operations(surface_id, components, data)` builds the A2UI
  messages that create one surface with its data model.
- `apply_user_action(*, run_input, request, agent_deps)` appends the user
  action in `forwardedProps.a2uiAction.userAction` to the run's messages
  as a user message named `a2ui_action_context_<hash of the run id>`.
  When the messages already hold that message, it returns the run input
  unchanged. Its signature is soliplex's run-input fixup, and it ignores
  `request` and `agent_deps`.

## Capability

`soliplex_a2ui.capability.A2UICapability` gives a pydantic-ai agent a
`generate_a2ui(description, data)` tool:

```python
from pydantic_ai import Agent
from soliplex_a2ui.capability import A2UICapability

agent = Agent("openai:gpt-5", capabilities=[A2UICapability()])
```

- A separate generating agent writes the surface's components from the
  description, against the A2UI 1.0 basic catalog from `a2ui-core`. Only
  it receives the catalog.
- The surface's data model is `data` exactly as the agent passed it.
  Components bind to it with `{"@path": ...}`.
- Every layout passes `a2ui-core`'s strict validation before it is shown,
  then two checks of its own: no binding or function call in the v0.9
  spelling (`path`, `call` instead of `@path`, `@call`), and no component
  with two parents. The generating agent gets the errors one line per
  problem. An invalid layout is retried up to `max_retries` times
  (default 3). After that the tool paints nothing and tells the agent why.
- The generating agent runs on `model`, or on the calling agent's model
  and model settings when `model` is not set, and counts towards the
  calling run's usage and usage limits.
- The tool returns the surface as an `a2ui-surface` activity in
  `ToolReturn.metadata`.
- The calling agent's instructions explain the `A2UI user action:`
  message that a click sends. `apply_user_action` writes that message,
  and the host must call it on every run's input.

## Soliplex

A soliplex installation registers the capability and the fixup in its
metaconfig. `run_input_fixups` needs a soliplex with soliplex/soliplex#1603.

```yaml
meta:
  agent_capability_types:
    - "soliplex_a2ui.capability.A2UICapability"
  run_input_fixups:
    - func: "soliplex_a2ui.apply_user_action"
```

A room then lists `A2UICapability` under `agent.capabilities`. A tool
that builds its own surface returns `surface_event(tool_call_id,
operations)` in `ToolReturn.metadata` and needs only the fixup.

## Example installation

`example/` is a soliplex installation with both entries, on Ollama's
`inkling-2-mini:latest`:

- `rooms/a2ui`: the `soliplex_a2ui.examples.name_form` tool shows a form
  asking for the user's name, and the agent greets the user by the
  submitted name.
- `rooms/a2ui_generate`: `A2UICapability` generates cards, tables and
  forms.

In a soliplex checkout, install this package into its environment, then
serve the example:

```bash
uv pip install <path to soliplex-a2ui>
OLLAMA_BASE_URL=http://localhost:11434 \
    uv run soliplex-cli serve <path to>/example --no-auth-mode
```

## Web harness

`harness/index.html` is a single page that chats with a soliplex room and
renders its A2UI surfaces with `@a2ui/lit`, loaded from esm.sh. A click on
a surface starts the next run with the action in `forwardedProps`. It is a
test client, not part of the package.

```bash
uv run soliplex-cli serve <path to>/example --no-auth-mode   # in soliplex
python -m http.server 8001 --directory harness
```

Open `http://127.0.0.1:8001/index.html`. The query parameters `server`
(default `http://127.0.0.1:8000`) and `room` (default `a2ui`) pick the
soliplex server and room, e.g.
`index.html?server=http://127.0.0.1:8765&room=a2ui`.

## Development

```bash
uv sync
uv run pytest
uv run ruff check
uv run ruff format --check
uvx ty check
```
