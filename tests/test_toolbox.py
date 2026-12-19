import json

import pytest

from ads_weekly_brief.agent.loop import tool_definitions
from ads_weekly_brief.config import Thresholds
from ads_weekly_brief.tools import TOOL_DEFINITIONS, Toolbox, ToolInputError, to_json
from ads_weekly_brief.warehouse import Warehouse


@pytest.fixture
def toolbox(tiny_db):
    with Warehouse(tiny_db) as wh:
        yield Toolbox(wh, Thresholds())


@pytest.mark.parametrize(
    ("name", "args", "message"),
    [
        (
            "rank_campaigns",
            {"metric": "nope", "direction": "up", "channel": None, "limit": 3},
            "métrica",
        ),
        (
            "rank_campaigns",
            {"metric": "spend", "direction": "x", "channel": None, "limit": 3},
            "direction",
        ),
        (
            "rank_campaigns",
            {"metric": "spend", "direction": "up", "channel": "tiktok", "limit": 3},
            "canal",
        ),
        (
            "rank_campaigns",
            {"metric": "spend", "direction": "up", "channel": None, "limit": 50},
            "limit",
        ),
        ("get_funnel_breakdown", {"channel": None, "campaign_id": "zzz"}, "campanha"),
        ("unknown_tool", {}, "ferramenta desconhecida"),
    ],
)
def test_bad_inputs_raise_tool_input_error(toolbox, name, args, message):
    with pytest.raises(ToolInputError, match=f"(?i){message}"):
        toolbox.call(name, args)
    assert toolbox.calls[-1].error is not None
    assert len(toolbox.calls) == 1  # recorded once


def test_same_fact_same_id_across_tools(toolbox):
    first = toolbox.call("get_week_overview", {})
    n = len(toolbox.registry)
    second = toolbox.call("get_week_overview", {})
    assert first == second
    assert len(toolbox.registry) == n
    assert toolbox.calls[-1].fact_ids == []  # nothing new the second time


def test_tool_output_is_facts_only(toolbox):
    """Every value the model sees is a {id, value} cell: raw floats never leave the toolbox."""
    payload = toolbox.call(
        "rank_campaigns", {"metric": "spend", "direction": "up", "channel": None, "limit": 3}
    )

    def walk(node):
        if isinstance(node, dict):
            if set(node) == {"id", "value"}:
                assert toolbox.registry.get(node["id"]).display == node["value"]
                return
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
        else:
            assert not isinstance(node, float), node

    walk(payload)
    json.loads(to_json(payload))


def test_tool_definitions_are_strict_and_complete():
    names = {t["name"] for t in tool_definitions()}
    assert names == {t["name"] for t in TOOL_DEFINITIONS} | {"submit_report"}
    for tool in tool_definitions():
        assert tool["strict"] is True
        schema = tool["input_schema"]
        assert schema["additionalProperties"] is False
        assert set(schema.get("required", [])) == set(schema.get("properties", {}))
