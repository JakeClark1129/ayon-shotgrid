"""Sync ShotGrid (Flow) users to AYON users.

Service-side version of the 'Sync Users' button of the addon page: a
ShotGrid HumanUser is linked to the AYON user whose data has its id
('sg_user_id'), else to the AYON user with the matching name, else a new
AYON user is created. Used by the processor for the leecher's HumanUser
events when 'User sync' is enabled.
"""
import re
from typing import Any, Dict, Iterable, Optional

import ayon_api

from utils import get_logger

log = get_logger(__file__)

SG_USER_FIELDS = ["login", "name", "email", "sg_status_list"]
# HumanUser fields whose change triggers a sync.
SG_USER_SYNC_FIELDS = ["login", "name", "email", "sg_status_list"]
SG_ACTIVE_STATUS = "act"
DEFAULT_IGNORE_EMAIL_PATTERNS = ("dummy", "root", "support")

_VALID_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.\-]*[a-zA-Z0-9]$")


def get_user_sync_settings(addon_settings: Optional[dict]) -> dict:
    return (addon_settings or {}).get("user_sync") or {}


def is_user_sync_enabled(addon_settings: Optional[dict]) -> bool:
    return bool(get_user_sync_settings(addon_settings).get("enabled"))


def ayon_name_from_login(login: str, strip_email_domain: bool) -> str:
    """AYON user name for a ShotGrid login (same as the addon frontend)."""
    name = login or ""
    if strip_email_domain and "@" in name:
        name = name.split("@")[0]
    name = name.replace("@", "_")
    if not _VALID_NAME_RE.match(name):
        name = re.sub(r"[^a-zA-Z0-9_.\-]", "", name)
        name = re.sub(r"^[^a-zA-Z0-9]+", "", name)
        name = re.sub(r"[^a-zA-Z0-9]+$", "", name)
        if len(name) < 2:
            name = "user" + name
    return name


def legacy_ayon_name(login: str) -> str:
    """Name the user sync produced before email domains could be stripped."""
    return (login or "").replace("@", "_")


def is_ignored(email: Optional[str], patterns: Iterable[str]) -> bool:
    email = (email or "").lower()
    return any(pattern and pattern.lower() in email for pattern in patterns)


def _get_ayon_users() -> Dict[str, dict]:
    return {
        user["name"]: user
        for user in ayon_api.get_users(fields={"name", "active"})
    }


def _find_by_sg_id(ayon_users: Dict[str, dict], sg_user_id: int):
    """AYON user linked to the SG user (its data has 'sg_user_id').

    Uses the addon's 'get_ayon_name_by_sg_id' endpoint, as user data is
    not available through GraphQL.
    """
    endpoint = "/".join((
        "addons",
        ayon_api.get_service_addon_name(),
        ayon_api.get_service_addon_version(),
        "get_ayon_name_by_sg_id",
        str(sg_user_id),
    ))
    response = ayon_api.get(endpoint)
    response.raise_for_status()
    name = response.data
    if isinstance(name, str) and name.strip():
        return ayon_users.get(name) or {"name": name, "active": True}
    return None


def _rename_user(old_name: str, new_name: str):
    endpoint = f"users/{old_name}/rename"
    response = ayon_api.post(endpoint, name=new_name)
    if response.status_code in (404, 405):
        # Older servers only have the deprecated PATCH endpoint.
        response = ayon_api.patch(endpoint, newName=new_name)
    response.raise_for_status()


def sync_sg_user(
    sg_session,
    sg_user_id: int,
    addon_settings: Optional[dict],
) -> Optional[str]:
    """Create, link, rename or (de)activate the AYON user of a SG user.

    Returns:
        Optional[str]: What was done, for logging ('created', 'linked',
            'renamed', 'deactivated', 'activated'), or None.
    """
    settings = get_user_sync_settings(addon_settings)
    strip_domain = bool(
        (addon_settings or {}).get("user_login_strip_email_domain"))
    patterns = settings.get("ignore_email_patterns")
    if patterns is None:
        patterns = DEFAULT_IGNORE_EMAIL_PATTERNS

    sg_user = sg_session.find_one(
        "HumanUser", [["id", "is", int(sg_user_id)]], SG_USER_FIELDS)
    if not sg_user:
        log.warning(f"ShotGrid user {sg_user_id} not found.")
        return None
    login = sg_user.get("login")
    if not login:
        log.info(f"ShotGrid user {sg_user_id} has no login, skipped.")
        return None
    if is_ignored(sg_user.get("email"), patterns):
        log.info(f"ShotGrid user '{login}' matches the ignored emails, "
                 "skipped.")
        return None

    is_active = sg_user.get("sg_status_list") == SG_ACTIVE_STATUS
    ayon_users = _get_ayon_users()
    linked = _find_by_sg_id(ayon_users, sg_user["id"])

    if linked:
        return _update_linked_user(
            linked, sg_user, is_active, strip_domain, settings, ayon_users)

    if not is_active:
        log.info(f"ShotGrid user '{login}' is not active, not synced.")
        return None

    name = ayon_name_from_login(login, strip_domain)
    if name in ayon_users:
        response = ayon_api.patch(
            f"users/{name}", data={"sg_user_id": sg_user["id"]})
        response.raise_for_status()
        log.info(f"Linked AYON user '{name}' to ShotGrid user '{login}'.")
        return "linked"

    response = ayon_api.put(
        f"users/{name}",
        active=True,
        attrib={
            "fullName": sg_user.get("name") or name,
            "email": sg_user.get("email") or "",
        },
        data={"sg_user_id": sg_user["id"]},
        # Same initial password as the 'Sync Users' button.
        password=login,
    )
    response.raise_for_status()
    log.info(f"Created AYON user '{name}' for ShotGrid user '{login}'.")
    return "created"


def _update_linked_user(
    ayon_user: Dict[str, Any],
    sg_user: Dict[str, Any],
    is_active: bool,
    strip_domain: bool,
    settings: dict,
    ayon_users: Dict[str, dict],
) -> Optional[str]:
    name = ayon_user["name"]
    login = sg_user["login"]

    if settings.get("deactivate_users") and (
        bool(ayon_user.get("active", True)) != is_active
    ):
        response = ayon_api.patch(f"users/{name}", active=is_active)
        response.raise_for_status()
        action = "activated" if is_active else "deactivated"
        log.info(f"{action.capitalize()} AYON user '{name}' "
                 f"(ShotGrid user '{login}').")
        return action

    # Users created with the email-style name before email domains were
    # stripped are renamed, like the 'Sync Users' button does.
    expected = ayon_name_from_login(login, strip_domain)
    if (
        strip_domain
        and name != expected
        and name == legacy_ayon_name(login)
    ):
        if expected in ayon_users:
            log.warning(f"Cannot rename AYON user '{name}' to '{expected}': "
                        "that user already exists.")
            return None
        _rename_user(name, expected)
        log.info(f"Renamed AYON user '{name}' to '{expected}'.")
        return "renamed"

    log.debug(f"AYON user '{name}' is already linked to '{login}'.")
    return None
