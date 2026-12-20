"""Kipps workflow campaigns defined as code.

The graph (nodes, router rules, every connection) is built here and saved through
PATCH /campaign/campaigns/{uuid}/ after POST .../workflow/check/ finds no issue. Settings that only exist in the
Kipps UI (chosen template, voice agent, phone number) are kept from the saved workflow, so running the build
again never wipes them.

Routers read the live contact field. ConfirmIt keeps `order_stage` on the Contact up to date, so "Still awaiting
confirmation?" skips the reminder and the call for a buyer who already answered the AI agent.
Output handles (read from the Kipps canvas, 19 Dec 2026):
  apiTriggerNode: success | failed            routerNode: true | false
  whatsappNode: sent | delivered | replied | failed
  callNode: completed | answered but did not speak | no answer | cut mid ring | voicemail | failed
  whatsappNotificationNode: success | failed
"""

from dataclasses import dataclass, field
from typing import Any

CALL_UNANSWERED = ("answered but did not speak", "no answer", "cut mid ring", "voicemail", "failed")
SENDER_KEYS = ("agentId", "numberId", "numberLabel")
LEAD_FIELDS = (  # payload keys sent by app.integrations.payloads.lead_payload (order_stage is never sent)
    "order_id", "order_amount", "items_summary", "pincode", "address_short", "risk_score", "risk_reasons",
    "language", "stage_updated_at", "last_event", "ndr_reason", "ndr_attempt", "handoff_summary",
)
TRIGGER_MAPPING = [
    {"payloadField": "phone", "contactField": "phone_number"},
    {"payloadField": "first_name", "contactField": "first_name"},
    *({"payloadField": f, "contactField": f} for f in LEAD_FIELDS),
]
X_STEP = 300
Y_STEP = 190


@dataclass(frozen=True)
class Node:
    id: str
    type: str
    name: str
    column: int
    row: float
    settings: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Edge:
    source: str
    handle: str
    target: str


def router(node_id: str, name: str, column: int, row: float, contact_field: str, operator: str, value: str) -> Node:
    return Node(node_id, "routerNode", name, column, row,
                {"contactField": contact_field, "operator": operator, "value": value})


TEMPLATE_PARAMS: dict[str, tuple[str, ...]] = {  # {{1}}, {{2}} ... filled from Contact fields when Kipps sends
    "cod_confirm": ("first_name", "order_id", "order_amount", "items_summary", "address_short"),
    "cod_reminder": ("first_name", "order_id", "order_amount"),
    "ndr_rescue": ("first_name", "order_id", "ndr_reason"),
}


def template_step(node_id: str, name: str, column: int, row: float, base: str, language: str) -> Node:
    """A WhatsApp Template step. Each language has its own template name: Kipps matches templates by name only."""
    body = [{"id": str(i), "key": str(i), "value": f"{{{{{field}}}}}", "useValue": True}
            for i, field in enumerate(TEMPLATE_PARAMS[base], start=1)]
    return Node(node_id, "whatsappNode", name, column, row,
                {"templateName": f"{base}_{language}", "parameters": {"BODY": body}})


def confirmation_graph() -> tuple[list[Node], list[Edge]]:
    """Campaign A: confirm a new COD order, remind once, call high-risk buyers, alert the team otherwise."""
    nodes = [
        Node("dndnode_1", "apiTriggerNode", "New COD order (ConfirmIt backend)", 0, 2,
             {"fieldMapping": TRIGGER_MAPPING}),
        router("dndnode_2", "Buyer language is Hindi?", 1, 2, "language", "equals", "hi"),
        template_step("dndnode_3", "Confirm order (English)", 2, 1, "cod_confirm", "en"),
        template_step("dndnode_4", "Confirm order (Hindi)", 2, 3, "cod_confirm", "hi"),
        router("dndnode_10", "Still awaiting confirmation?", 3, 2, "order_stage", "equals", "awaiting_confirmation"),
        router("dndnode_11", "Buyer language is Hindi? (reminder)", 4, 2, "language", "equals", "hi"),
        template_step("dndnode_5", "Reminder (English)", 5, 1, "cod_reminder", "en"),
        template_step("dndnode_6", "Reminder (Hindi)", 5, 3, "cod_reminder", "hi"),
        router("dndnode_12", "Still awaiting after reminder?", 6, 2, "order_stage", "equals", "awaiting_confirmation"),
        router("dndnode_7", "High risk (score 60+)?", 7, 2, "risk_score", "greater_than_or_equal", "60"),
        Node("dndnode_8", "callNode", "Hindi confirmation call", 8, 1),
        Node("dndnode_9", "whatsappNotificationNode", "Alert seller team", 8, 3.2),
    ]
    edges = [
        Edge("dndnode_1", "success", "dndnode_2"),
        Edge("dndnode_2", "true", "dndnode_4"), Edge("dndnode_2", "false", "dndnode_3"),
        Edge("dndnode_3", "delivered", "dndnode_10"), Edge("dndnode_4", "delivered", "dndnode_10"),
        Edge("dndnode_10", "true", "dndnode_11"),
        Edge("dndnode_11", "true", "dndnode_6"), Edge("dndnode_11", "false", "dndnode_5"),
        Edge("dndnode_5", "delivered", "dndnode_12"), Edge("dndnode_6", "delivered", "dndnode_12"),
        Edge("dndnode_12", "true", "dndnode_7"),
        Edge("dndnode_7", "true", "dndnode_8"), Edge("dndnode_7", "false", "dndnode_9"),
        *[Edge(t, "failed", "dndnode_9") for t in ("dndnode_3", "dndnode_4", "dndnode_5", "dndnode_6")],
        *[Edge("dndnode_8", h, "dndnode_9") for h in CALL_UNANSWERED],
    ]
    return nodes, edges


def rescue_graph() -> tuple[list[Node], list[Edge]]:
    """Campaign B: after a failed delivery, offer a new date / address fix; call if the buyer stays silent."""
    nodes = [
        Node("dndnode_1", "apiTriggerNode", "Delivery failed (courier NDR)", 0, 2, {"fieldMapping": TRIGGER_MAPPING}),
        router("dndnode_2", "Buyer language is Hindi?", 1, 2, "language", "equals", "hi"),
        template_step("dndnode_3", "Rescue options (English)", 2, 1, "ndr_rescue", "en"),
        template_step("dndnode_4", "Rescue options (Hindi)", 2, 3, "ndr_rescue", "hi"),
        router("dndnode_5", "Still undelivered, no choice made?", 3, 2, "order_stage", "equals", "delivery_failed"),
        Node("dndnode_6", "callNode", "Hindi rescue call", 4, 1),
        Node("dndnode_7", "whatsappNotificationNode", "Alert seller team", 4, 3.2),
    ]
    edges = [
        Edge("dndnode_1", "success", "dndnode_2"),
        Edge("dndnode_2", "true", "dndnode_4"), Edge("dndnode_2", "false", "dndnode_3"),
        Edge("dndnode_3", "delivered", "dndnode_5"), Edge("dndnode_4", "delivered", "dndnode_5"),
        Edge("dndnode_5", "true", "dndnode_6"),
        Edge("dndnode_3", "failed", "dndnode_7"), Edge("dndnode_4", "failed", "dndnode_7"),
        *[Edge("dndnode_6", h, "dndnode_7") for h in CALL_UNANSWERED],
    ]
    return nodes, edges


def _edge_json(edge: Edge) -> dict[str, Any]:
    return {
        "id": f"xy-edge__{edge.source}{edge.handle}-{edge.target}", "type": "default", "style": {"strokeWidth": 2},
        "source": edge.source, "target": edge.target, "sourceHandle": edge.handle, "targetHandle": None,
        "animated": True, "markerEnd": {"type": "arrowclosed"},
    }


# Seller alerts use Kipps' own approved template, sent from the Kipps.AI number, so they work before Meta approves
# the store's number or templates. {{1}} and {{2}} are filled from the Contact.
ALERT_TEMPLATE = "account_event_alert_v1"
ALERT_PARAMS = ("ConfirmIt order {{order_id}}", "{{last_event}}")


def alert_settings(numbers: list[str]) -> dict[str, Any]:
    body = [{"id": str(i), "key": str(i), "value": v, "useValue": True} for i, v in enumerate(ALERT_PARAMS, start=1)]
    return {"templateName": ALERT_TEMPLATE, "parameters": {"BODY": body}, "notifyNumbers": numbers}


def alert_components_of(workflow: dict[str, Any] | None) -> Any:
    """The alert template's text, copied from a saved notification step (Kipps fills it when picked in the UI)."""
    for node in (workflow or {}).get("nodes", []):
        data = node.get("data", {})
        if node.get("type") == "whatsappNotificationNode" and data.get("templateName") == ALERT_TEMPLATE:
            return data.get("components")
    return None


def sender_of(workflow: dict[str, Any] | None) -> dict[str, Any]:
    """The WhatsApp number settings chosen in any template step of a saved workflow."""
    for node in (workflow or {}).get("nodes", []):
        data = node.get("data", {})
        if data.get("numberId"):
            return {k: data[k] for k in SENDER_KEYS if k in data}
    return {}


def render(graph: tuple[list[Node], list[Edge]], campaign_uuid: str, saved: dict[str, Any] | None = None,
           dropped_payload_fields: frozenset[str] = frozenset({"order_stage"}),
           sender: dict[str, Any] | None = None, voice_agent: dict[str, str] | None = None,
           components: dict[str, Any] | None = None, alert_numbers: list[str] | None = None,
           alert_components: Any = None) -> dict[str, Any]:
    """Return workflow_data. Keeps UI-only settings of saved nodes; this module owns names, rules and edges."""
    nodes, edges = graph
    ids = {n.id for n in nodes}
    unknown = [e for e in edges if e.source not in ids or e.target not in ids]
    if unknown:
        raise ValueError(f"edges point at unknown nodes: {unknown}")
    old = {n["id"]: n.get("data", {}) for n in (saved or {}).get("nodes", [])}
    sender = sender_of(saved) or sender or {}
    out_nodes = []
    for node in nodes:
        data = {**old.get(node.id, {}), "label": f"{node.type} node", "customName": node.name,
                "campaignUuid": campaign_uuid, **node.settings}
        if node.type == "whatsappNode" and not data.get("numberId"):
            data.update(sender)  # every template step sends from the same WhatsApp number
        if node.type == "whatsappNode" and components and data.get("templateName") in components:
            data["components"] = components[data["templateName"]]  # the template's text, shown in the Kipps canvas
        if node.type == "whatsappNotificationNode" and alert_numbers:
            data.update(alert_settings(alert_numbers))
            if alert_components and not data.get("components"):
                data["components"] = alert_components
        if node.type == "callNode" and voice_agent:
            data.update(voice_agent)  # {"agentId": ..., "agentName": ...}
        if node.type == "apiTriggerNode" and "fieldMapping" in data:
            mapping = data["fieldMapping"]
            data["fieldMapping"] = [m for m in mapping if m.get("payloadField") not in dropped_payload_fields]
        out_nodes.append({"id": node.id, "type": node.type, "data": data, "selected": False, "dragging": False,
                          "position": {"x": node.column * X_STEP, "y": node.row * Y_STEP}})
    return {"nodes": out_nodes, "edges": [_edge_json(e) for e in edges]}
