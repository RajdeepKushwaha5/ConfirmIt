"""Set up ConfirmIt's Kipps.AI side from code (idempotent).

    uv run python -m scripts.kipps_setup fields                      # create the contact custom fields
    uv run python -m scripts.kipps_setup campaign <name>             # create a workflow campaign (IST)
    uv run python -m scripts.kipps_setup workflow A <campaign-uuid>  # check, then save Campaign A's graph
    uv run python -m scripts.kipps_setup workflow B <uuid> --sender-from <A-uuid>  # Campaign B, same number
    uv run python -m scripts.kipps_setup workflow A <uuid> --dry-run # only run Kipps' workflow check
    uv run python -m scripts.kipps_setup workflow C <uuid>           # Hindi call campaign (needs a calling number)

Reads KIPPS_API_KEY from .env. Never prints the key.
"""

import argparse
import json
import sys
from typing import Any

import httpx

from app.config import get_settings
from app.integrations.kipps_workflows import (
    alert_components_of,
    call_graph,
    confirmation_graph,
    render,
    rescue_graph,
    sender_of,
)

STAGES = ["placed", "awaiting_confirmation", "address_fixed", "confirmed", "prepaid", "on_hold", "cancelled",
          "shipped", "out_for_delivery", "delivery_failed", "rescue_scheduled", "delivered", "returned", "needs_human"]
FIELDS: list[tuple[str, str, list[str] | None]] = [
    ("order_id", "text", None), ("order_amount", "number", None), ("items_summary", "text", None),
    ("pincode", "text", None), ("address_short", "text", None), ("risk_score", "number", None),
    ("risk_reasons", "text", None), ("order_stage", "single_select", STAGES),
    ("language", "single_select", ["en", "hi"]),
    ("stage_updated_at", "text", None), ("last_event", "text", None), ("ndr_reason", "text", None),
    ("ndr_attempt", "number", None), ("handoff_summary", "text", None),
]
GRAPHS = {"A": confirmation_graph, "B": rescue_graph, "C": call_graph}


def client() -> httpx.Client:
    settings = get_settings()
    if not settings.kipps_api_key:
        sys.exit("KIPPS_API_KEY is not set in .env")
    return httpx.Client(base_url=settings.kipps_base_url, timeout=30,
                        headers={"Authorization": f"Api-Key {settings.kipps_api_key}", "User-Agent": "ConfirmIt/0.1"})


def ensure_fields(http: httpx.Client) -> None:
    existing = {f["name"] for f in http.get("/api/v1/contacts/custom-fields/").json()}
    for name, kind, options in FIELDS:
        if name in existing:
            print(f"exists   {name}")
            continue
        body: dict[str, Any] = {"name": name, "type": kind, **({"options": options} if options else {})}
        response = http.post("/api/v1/contacts/custom-fields/", json=body)
        print(f"{'created' if response.is_success else 'FAILED '}  {name} ({response.status_code})")


def create_campaign(http: httpx.Client, name: str) -> None:
    response = http.post("/campaign/campaigns/", json={"name": name, "timezone": "Asia/Kolkata"})
    response.raise_for_status()
    uuid = response.json()["uuid"]
    print(f"created campaign {name}: {uuid}")
    print(f"trigger webhook URL: https://backend.kipps.ai/campaign/webhook/{uuid}/dndnode_1/inbound/")


def save_workflow(http: httpx.Client, which: str, campaign_uuid: str, dry_run: bool, sender_from: str = "") -> None:
    path = f"/campaign/campaigns/{campaign_uuid}/"
    saved = http.get(path).json().get("workflow_data") or {}
    other = http.get(f"/campaign/campaigns/{sender_from}/").json().get("workflow_data") if sender_from else None
    voice = get_settings().kipps_voice_agent_id
    name = http.get(f"/speech/voicebot/{voice}/").json().get("name", "") if voice else ""
    agent = {"agentId": voice, "agentName": name} if voice else None
    templates = {t["name"]: t.get("components") for t in http.get("/integrations/get-whatsapp-templates/").json()}
    numbers = [n.strip() for n in get_settings().seller_alert_numbers.split(",") if n.strip()]
    workflow = render(GRAPHS[which](), campaign_uuid, saved, sender=sender_of(other), voice_agent=agent,
                      components=templates, alert_numbers=numbers or None,
                      alert_components=alert_components_of(saved) or alert_components_of(other))
    check = http.post(f"{path}workflow/check/", json={"workflow_data": workflow})
    print(f"workflow check ({check.status_code}):", json.dumps(check.json(), ensure_ascii=False)[:1500])
    if dry_run:
        return
    response = http.patch(path, json={"workflow_data": workflow})
    print(f"saved {len(workflow['nodes'])} nodes, {len(workflow['edges'])} edges: HTTP {response.status_code}")
    response.raise_for_status()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("fields")
    sub.add_parser("campaign").add_argument("name")
    wf = sub.add_parser("workflow")
    wf.add_argument("which", choices=sorted(GRAPHS))
    wf.add_argument("campaign_uuid")
    wf.add_argument("--dry-run", action="store_true")
    wf.add_argument("--sender-from", default="", help="copy the WhatsApp number from this campaign's workflow")
    args = parser.parse_args()
    with client() as http:
        if args.command == "fields":
            ensure_fields(http)
        elif args.command == "campaign":
            create_campaign(http, args.name)
        else:
            save_workflow(http, args.which, args.campaign_uuid, args.dry_run, args.sender_from)


if __name__ == "__main__":
    main()
