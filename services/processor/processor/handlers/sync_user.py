"""Sync User - A `processor.handler` creating or linking the AYON user of a
ShotGrid user, from the leecher's HumanUser events ('User sync' setting).
"""
from user_sync import is_user_sync_enabled, sync_sg_user


REGISTER_EVENT_TYPE = ["sync-user"]


def process_event(
    sg_processor,
    event,
):
    if not is_user_sync_enabled(sg_processor.settings):
        sg_processor.log.info("User sync is disabled, event skipped.")
        return

    sg_payload = event.get("sg_payload") or {}
    meta = sg_payload.get("meta") or {}
    sg_user_id = (
        meta.get("entity_id") or (sg_payload.get("entity") or {}).get("id")
    )
    if not sg_user_id:
        raise ValueError("The event has no ShotGrid user id.")

    sync_sg_user(
        sg_processor.get_sg_connection(), sg_user_id, sg_processor.settings)
