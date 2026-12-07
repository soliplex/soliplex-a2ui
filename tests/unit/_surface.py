SURFACE_ID = "surface_s1"
DATA = {"person": {"name": "Ada", "tags": ["x"]}, "note": None}
VALID_COMPONENTS = [
    {"id": "root", "component": "Card", "child": "col"},
    {"id": "col", "component": "Column", "children": ["title", "name"]},
    {"id": "title", "component": "Text", "text": "Person"},
    {"id": "name", "component": "Text", "text": {"@path": "/person/name"}},
]
