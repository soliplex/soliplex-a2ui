import copy

import pytest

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
LABEL = {"id": "l", "component": "Text", "text": "Go"}


def _errors(components):
    operations = a2ui_capability.surface_operations(
        SURFACE_ID, components, DATA
    )
    return validation.validation_errors(operations)


def _components(mutate):
    components = copy.deepcopy(VALID_COMPONENTS)
    mutate(components)
    return components


def _button(**fields):
    return [
        {"id": "root", "component": "Button", "child": "l", **fields},
        LABEL,
    ]


def _event(**event):
    return _button(action={"event": {"name": "go", **event}})


def test_validation_errors_accepts_valid_surface():
    assert _errors(VALID_COMPONENTS) == []


def _unknown_component(cs):
    cs[2]["component"] = "Marquee"


def _missing_required(cs):
    del cs[2]["text"]


def _wrong_type(cs):
    cs[2]["text"] = 42


def _duplicate_id(cs):
    cs[3]["id"] = "title"


def _no_root(cs):
    cs[0]["id"] = "card"


def _dangling_child(cs):
    cs[1]["children"].append("missing")


def _cycle(cs):
    cs[1]["children"].append("root")


@pytest.mark.parametrize(
    "mutate, expected",
    [
        (_unknown_component, "Marquee"),
        (_missing_required, "component 'title': 'text' is a required"),
        (_wrong_type, "component 'title' text.str: Expected string"),
        (_duplicate_id, "Duplicate component ID"),
        (_no_root, "Missing root component"),
        (_dangling_child, "Dangling reference"),
        (_cycle, "Circular reference"),
    ],
)
def test_validation_errors_rejects(mutate, expected):
    errors = _errors(_components(mutate))

    assert any(expected in error for error in errors), errors


V09_PATH = {"path": "/title"}
V09_CALL = {"call": "formatString", "args": {"value": "Hi"}}
PATH_FIX = 'write {"@path": ...}, not {"path": ...}'
CALL_FIX = 'write {"@call": ...}, not {"call": ...}'


@pytest.mark.parametrize(
    "components, expected",
    [
        (
            [{"id": "root", "component": "Text", "text": V09_PATH}],
            f"component 'root' text: {PATH_FIX}",
        ),
        (
            [{"id": "root", "component": "Text", "text": V09_CALL}],
            f"component 'root' text: {CALL_FIX}",
        ),
        (
            [
                {
                    "id": "root",
                    "component": "Text",
                    "text": {
                        **V09_CALL,
                        "catalogId": "https://a2ui.org/catalog.json",
                    },
                }
            ],
            f"component 'root' text: {CALL_FIX}",
        ),
        (
            [{"id": "root", "component": "Text", "text": {"call": "now"}}],
            f"component 'root' text: {CALL_FIX}",
        ),
        (
            _event(context={"title": V09_PATH}),
            f"component 'root' action.event.context.title: {PATH_FIX}",
        ),
        (
            _event(context={"args": V09_PATH}),
            f"component 'root' action.event.context.args: {PATH_FIX}",
        ),
        (
            _event(context={"context": V09_PATH}),
            f"component 'root' action.event.context.context: {PATH_FIX}",
        ),
        (
            _event(userMessage=V09_PATH),
            f"component 'root' action.event.userMessage: {PATH_FIX}",
        ),
        (
            [
                {
                    "id": "root",
                    "component": "Text",
                    "text": {
                        "@call": "formatString",
                        "args": {"value": V09_PATH},
                    },
                }
            ],
            f"component 'root' text.args.value: {PATH_FIX}",
        ),
        (
            _button(
                action={"event": {"name": "go"}},
                checks=[{"condition": V09_PATH, "message": "Required"}],
            ),
            f"component 'root' checks[0].condition: {PATH_FIX}",
        ),
        (
            [
                {
                    "id": "root",
                    "component": "Tabs",
                    "tabs": [{"title": V09_PATH, "child": "l"}],
                },
                LABEL,
            ],
            f"component 'root' tabs[0].title: {PATH_FIX}",
        ),
        (
            [
                {
                    "id": "root",
                    "component": "Text",
                    "text": "Hi",
                    "accessibility": {"label": V09_PATH},
                }
            ],
            f"component 'root' accessibility.label: {PATH_FIX}",
        ),
    ],
    ids=[
        "path",
        "call",
        "call with catalogId",
        "call without args",
        "context value",
        "context entry named args",
        "context entry named context",
        "userMessage",
        "call argument",
        "check condition",
        "tab title",
        "accessibility label",
    ],
)
def test_v09_spelling_is_rejected(components, expected):
    assert _errors(components) == [expected]


@pytest.mark.parametrize(
    "components",
    [
        _event(context={"path": "/document"}),
        _event(context={"call": "phone"}),
        [
            {
                "id": "root",
                "component": "List",
                "children": {"path": "/items", "componentId": "item"},
            },
            {"id": "item", "component": "Text", "text": {"@path": "name"}},
        ],
    ],
    ids=[
        "context entry named path",
        "context entry named call",
        "template child list",
    ],
)
def test_names_and_templates_are_not_bindings(components):
    assert _errors(components) == []


def test_a_component_with_two_parents_is_rejected():
    components = [
        {"id": "root", "component": "Column", "children": ["a", "b"]},
        {"id": "a", "component": "Card", "child": "shared"},
        {"id": "b", "component": "Card", "child": "shared"},
        {"id": "shared", "component": "Text", "text": "hi"},
    ]

    assert _errors(components) == [
        "component 'shared' is placed more than once, by a.child and "
        "b.child: a component goes in one place."
    ]


def test_a_modal_trigger_placed_elsewhere_too_is_rejected():
    components = [
        {"id": "root", "component": "Column", "children": ["row", "modal"]},
        {"id": "row", "component": "Row", "children": ["edit"]},
        {
            "id": "edit",
            "component": "Button",
            "child": "label",
            "action": {"event": {"name": "go"}},
        },
        {"id": "label", "component": "Text", "text": "Edit"},
        {
            "id": "modal",
            "component": "Modal",
            "trigger": "edit",
            "content": "body",
        },
        {"id": "body", "component": "Text", "text": "Editing"},
    ]

    assert _errors(components) == [
        "component 'edit' is placed more than once, by row.children[0] and "
        "modal.trigger: a component goes in one place. A Modal shows its "
        "trigger where the Modal is placed."
    ]


def test_layout_checks_wait_for_strict_validation():
    components = [
        {"id": "root", "component": "Column", "children": ["a", "a"]},
        {"id": "a", "component": "Text", "text": V09_PATH, "x": 1},
    ]

    (error,) = _errors(components)

    assert error.startswith("component 'a' x: Additional properties")


@pytest.mark.parametrize(
    "components, expected",
    [
        (
            _button(action={"event": {"name": "go"}}, id_note=""),
            [
                "component 'root' id_note: Additional properties are not "
                "allowed: unrecognized key(s) in object: 'id_note' (extra "
                "inputs are not permitted)"
            ],
        ),
        (
            _event(args={}),
            [
                "component 'root' action.event.args: Additional properties "
                "are not allowed: unrecognized key(s) in object: 'args' "
                "(extra inputs are not permitted)"
            ],
        ),
        (
            [
                {
                    "id": "root",
                    "component": "Button",
                    "action": {"event": {"name": "go"}},
                }
            ],
            ["component 'root': 'child' is a required property"],
        ),
        (
            [
                {
                    "id": "root",
                    "component": "Column",
                    "children": [
                        {"id": "x", "component": "Text", "text": "a"}
                    ],
                }
            ],
            [
                "component 'root' children.0: Expected string, received "
                "object (input should be a valid string)",
                "component 'root' children.TemplateChildList: Expected "
                "dictionary or instance of TemplateChildList, received "
                "array (input should be a valid dictionary or instance of "
                "TemplateChildList)",
            ],
        ),
        (
            _button(
                action={
                    "event": {"name": "go"},
                    "functionCall": {"call": "openUrl", "args": {}},
                }
            ),
            [
                "component 'root' action.functionCall: Additional "
                "properties are not allowed: unrecognized key(s) in object: "
                "'functionCall' (extra inputs are not permitted)",
                "component 'root' action.event: Additional properties are "
                "not allowed: unrecognized key(s) in object: 'event' (extra "
                "inputs are not permitted)",
            ],
        ),
        (
            _button(action={}),
            [
                "component 'root': 'action.event' is a required property",
                "component 'root': 'action.functionCall' is a required "
                "property",
            ],
        ),
        (
            [
                {
                    "id": "root",
                    "component": "Tabs",
                    "tabs": [{"title": "A", "child": "l", "x": 1}],
                },
                LABEL,
            ],
            [
                "component 'root' tabs.0.x: Additional properties are not "
                "allowed: unrecognized key(s) in object: 'x' (extra inputs "
                "are not permitted)"
            ],
        ),
        (
            [{"id": "root", "component": "Text", "text": {"foo": 1}}],
            [
                "component 'root' text.str: Expected string, received "
                "object (input should be a valid string)",
                "component 'root': 'text.@path' is a required property",
                "component 'root' text.foo: Additional properties are not "
                "allowed: unrecognized key(s) in object: 'foo' (extra inputs "
                "are not permitted)",
                "component 'root': 'text.@call' is a required property",
            ],
        ),
        (
            [{"id": "root", "component": "Column", "children": ["nope"]}],
            [
                "Dangling reference: Component 'root' references "
                "non-existent component 'nope' in field 'children[0]'"
            ],
        ),
    ],
    ids=[
        "extra key",
        "event action with an extra key",
        "missing required property",
        "nested child object",
        "both event and functionCall",
        "neither event nor functionCall",
        "nested property path",
        "union without validator names or repeats",
        "not a component diagnostic",
    ],
)
def test_errors_read_one_line_per_problem(components, expected):
    assert _errors(components) == expected


def test_call_arguments_are_names_not_bindings():
    components = [
        {
            "id": "root",
            "component": "Text",
            "text": {"@call": "custom", "args": {"call": "phone"}},
        }
    ]

    assert validation.spelling_errors(components) == []


def test_a_failed_validation_line_without_a_component_passes_through():
    error = {"code": "VALIDATION_FAILED", "message": "Payload is not JSON"}

    assert validation.readable(error, {}) == ["Payload is not JSON"]


def test_a_property_named_like_a_validator_stays():
    text = "components.root.list[a]: bad"

    assert validation.without_validators(text, {"list[a]"}) == (text, set())


def test_an_unclosed_validator_segment_stays():
    text = "components.root.list[a: bad"

    assert validation.without_validators(text, set()) == (text, set())


def test_a_v09_call_and_the_v09_binding_in_its_args_are_both_rejected():
    components = [
        {
            "id": "root",
            "component": "Text",
            "text": {"call": "formatString", "args": {"value": V09_PATH}},
        }
    ]

    assert _errors(components) == [
        f"component 'root' text: {CALL_FIX}",
        f"component 'root' text.args.value: {PATH_FIX}",
    ]


@pytest.mark.parametrize(
    "update",
    [{"components": None}, {"components": [None]}, None],
    ids=["no list", "not a component", "no update"],
)
def test_malformed_operations_are_reported_not_raised(update):
    operations = a2ui_capability.surface_operations(SURFACE_ID, [], DATA)
    operations[1]["updateComponents"] = update

    assert validation.validation_errors(operations)
