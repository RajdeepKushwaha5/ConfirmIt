from collections.abc import Callable

import pytest

from app.integrations.kipps_workflows import (
    CALL_UNANSWERED,
    Edge,
    Node,
    call_graph,
    confirmation_graph,
    render,
    rescue_graph,
)

HANDLES = {
    "apiTriggerNode": {"success", "failed"},
    "routerNode": {"true", "false"},
    "whatsappNode": {"sent", "delivered", "replied", "failed"},
    "callNode": {"completed", *CALL_UNANSWERED},
    "whatsappNotificationNode": {"success", "failed"},
}
Graph = Callable[[], tuple[list[Node], list[Edge]]]


@pytest.mark.parametrize("graph", [confirmation_graph, rescue_graph, call_graph])
def test_every_edge_uses_a_real_kipps_handle_and_every_node_is_reachable(graph: Graph) -> None:
    nodes, edges = graph()
    types = {n.id: n.type for n in nodes}
    for edge in edges:
        assert edge.handle in HANDLES[types[edge.source]], edge
    reachable, frontier = {"dndnode_1"}, ["dndnode_1"]
    while frontier:
        current = frontier.pop()
        for e in edges:
            if e.source == current and e.target not in reachable:
                reachable.add(e.target)
                frontier.append(e.target)
    assert reachable == set(types)


def test_replied_leads_are_left_to_the_ai_agent() -> None:
    _, edges = confirmation_graph()
    assert not [e for e in edges if e.handle == "replied"]


@pytest.mark.parametrize("graph", [confirmation_graph, rescue_graph])
def test_no_step_follows_a_delivered_message(graph: Graph) -> None:
    """Kipps workflows have no wait step: anything after "delivered" would run seconds later, before the buyer
    could answer. Reminders and calls are timed by the backend instead."""
    nodes, edges = graph()
    types = {n.id: n.type for n in nodes}
    assert not [e for e in edges if types[e.source] == "whatsappNode" and e.handle != "failed"]
    assert "callNode" not in types.values()


def test_call_campaign_alerts_the_team_when_the_buyer_does_not_answer() -> None:
    nodes, edges = call_graph()
    assert [n.type for n in nodes] == ["apiTriggerNode", "callNode", "whatsappNotificationNode"]
    assert {e.handle for e in edges if e.source == "dndnode_2"} == set(CALL_UNANSWERED)


def test_render_keeps_ui_settings_and_drops_frozen_stage_mapping() -> None:
    saved = {"nodes": [
        {"id": "dndnode_3", "data": {"templateId": "t-1", "numberId": "n-1", "customName": "old"}},
        {"id": "dndnode_1", "data": {"fieldMapping": [
            {"payloadField": "phone", "contactField": "phone_number"},
            {"payloadField": "order_stage", "contactField": "order_stage"}]}},
    ]}
    out = render(confirmation_graph(), "camp-1", saved)
    nodes = {n["id"]: n for n in out["nodes"]}
    assert nodes["dndnode_3"]["data"]["templateId"] == "t-1"
    assert nodes["dndnode_3"]["data"]["customName"] == "Confirm order (English)"
    mapped = [m["payloadField"] for m in nodes["dndnode_1"]["data"]["fieldMapping"]]
    assert mapped[0] == "phone" and "order_id" in mapped and "order_stage" not in mapped
    assert all(n["data"]["campaignUuid"] == "camp-1" for n in out["nodes"])
    assert out["edges"][0]["sourceHandle"] == "success"


def test_render_rejects_dangling_edges() -> None:
    nodes = [Node("dndnode_1", "apiTriggerNode", "t", 0, 0)]
    with pytest.raises(ValueError, match="unknown nodes"):
        render((nodes, [Edge("dndnode_1", "success", "dndnode_9")]), "c")


def test_render_copies_the_chosen_whatsapp_number_to_every_template_step() -> None:
    saved = {"nodes": [{"id": "dndnode_3", "data": {"numberId": "n-1", "numberLabel": "+91 7", "agentId": "a-1"}}]}
    out = render(confirmation_graph(), "c", saved)
    senders = {n["id"]: n["data"].get("numberId") for n in out["nodes"] if n["type"] == "whatsappNode"}
    assert set(senders.values()) == {"n-1"}


def test_trigger_mapping_matches_the_lead_payload(session, settings) -> None:  # type: ignore[no-untyped-def]
    from app.integrations.kipps_workflows import TRIGGER_MAPPING
    from app.integrations.payloads import lead_payload
    from app.services.orders import create_order
    from tests.conftest import new_order

    order, _ = create_order(session, new_order(), settings)
    assert {m["payloadField"] for m in TRIGGER_MAPPING} == set(lead_payload(order))


def test_render_puts_the_voice_agent_on_every_call_step() -> None:
    out = render(call_graph(), "c", voice_agent={"agentId": "v-1", "agentName": "Hindi call"})
    calls = [n["data"] for n in out["nodes"] if n["type"] == "callNode"]
    assert calls and all(d["agentId"] == "v-1" for d in calls)


def test_template_steps_use_language_specific_names_and_contact_placeholders() -> None:
    out = render(confirmation_graph(), "c", components={"cod_confirm_hi": [{"type": "BODY", "text": "नमस्ते {{1}}"}]})
    steps = {n["data"]["customName"]: n["data"] for n in out["nodes"] if n["type"] == "whatsappNode"}
    assert steps["Confirm order (English)"]["templateName"] == "cod_confirm_en"
    values = [p["value"] for p in steps["Confirm order (English)"]["parameters"]["BODY"]]
    assert values == ["{{first_name}}", "{{order_id}}", "{{order_amount}}", "{{items_summary}}", "{{address_short}}"]
    assert steps["Confirm order (Hindi)"]["components"][0]["text"] == "नमस्ते {{1}}"
    assert "components" not in steps["Confirm order (English)"]


def test_alert_steps_use_the_kipps_alert_template_and_the_configured_numbers() -> None:
    out = render(rescue_graph(), "c", alert_numbers=["919876543210"], alert_components=[{"type": "BODY"}])
    alerts = [n["data"] for n in out["nodes"] if n["type"] == "whatsappNotificationNode"]
    assert alerts and all(a["templateName"] == "account_event_alert_v1" for a in alerts)
    assert alerts[0]["notifyNumbers"] == ["919876543210"]
    assert [p["value"] for p in alerts[0]["parameters"]["BODY"]] == ["ConfirmIt order {{order_id}}", "{{last_event}}"]
    assert alerts[0]["components"] == [{"type": "BODY"}]
