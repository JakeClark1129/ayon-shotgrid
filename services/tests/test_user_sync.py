"""ShotGrid -> AYON user sync from the leecher's HumanUser events."""
import importlib
import os
import sys
from unittest import mock

import pytest

import user_sync


@pytest.mark.parametrize("login, strip, expected", [
    ("jane.doe@studio.com", True, "jane.doe"),
    ("jane.doe@studio.com", False, "jane.doe_studio.com"),
    ("jdoe", True, "jdoe"),
    ("-xy-", False, "xy"),
    ("j", False, "userj"),
])
def test_ayon_name_from_login(login, strip, expected):
    assert user_sync.ayon_name_from_login(login, strip) == expected


class FakeResponse:
    def __init__(self, data=None, status_code=200):
        self.data = data
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class FakeAyon:
    """Records user calls; `links` maps SG user id -> AYON user name."""

    def __init__(self, users=None, links=None):
        self.users = users or {}
        self.links = links or {}
        self.calls = []

    def get_users(self, fields=None):
        return [{"name": n, "active": a} for n, a in self.users.items()]

    def get(self, endpoint):
        return FakeResponse(self.links.get(int(endpoint.rsplit("/", 1)[1])))

    def put(self, endpoint, **data):
        self.calls.append(("put", endpoint, data))
        return FakeResponse()

    def patch(self, endpoint, **data):
        self.calls.append(("patch", endpoint, data))
        return FakeResponse()

    def post(self, endpoint, **data):
        self.calls.append(("post", endpoint, data))
        return FakeResponse()


SG_USER = {"type": "HumanUser", "id": 42, "login": "jane.doe@studio.com",
           "name": "Jane Doe", "email": "jane.doe@studio.com",
           "sg_status_list": "act"}
SETTINGS = {"user_login_strip_email_domain": True,
            "user_sync": {"enabled": True, "deactivate_users": True,
                          "ignore_email_patterns": ["support"]}}


def _sync(fake_ayon, sg_user=None, settings=SETTINGS):
    sg = mock.Mock()
    sg.find_one.return_value = dict(sg_user or SG_USER)
    with mock.patch.object(user_sync, "ayon_api", fake_ayon), \
            mock.patch.object(fake_ayon, "get_service_addon_name",
                              create=True, return_value="shotgrid"), \
            mock.patch.object(fake_ayon, "get_service_addon_version",
                              create=True, return_value="1.0.0"):
        return user_sync.sync_sg_user(sg, 42, settings)


def test_creates_new_user():
    ayon = FakeAyon()
    assert _sync(ayon) == "created"
    method, endpoint, data = ayon.calls[0]
    assert (method, endpoint) == ("put", "users/jane.doe")
    assert data["data"] == {"sg_user_id": 42}
    assert data["attrib"] == {"fullName": "Jane Doe",
                              "email": "jane.doe@studio.com"}


def test_links_existing_user_with_same_name():
    ayon = FakeAyon(users={"jane.doe": True})
    assert _sync(ayon) == "linked"
    assert ayon.calls == [
        ("patch", "users/jane.doe", {"data": {"sg_user_id": 42}})]


def test_already_linked_user_is_left_alone():
    ayon = FakeAyon(users={"jane.doe": True}, links={42: "jane.doe"})
    assert _sync(ayon) is None
    assert ayon.calls == []


def test_renames_legacy_email_name():
    ayon = FakeAyon(users={"jane.doe_studio.com": True},
                    links={42: "jane.doe_studio.com"})
    assert _sync(ayon) == "renamed"
    assert ayon.calls == [("post", "users/jane.doe_studio.com/rename",
                           {"name": "jane.doe"})]


def test_inactive_unlinked_user_is_not_created():
    ayon = FakeAyon()
    assert _sync(ayon, {**SG_USER, "sg_status_list": "dis"}) is None
    assert ayon.calls == []


def test_deactivates_and_reactivates_linked_user():
    ayon = FakeAyon(users={"jane.doe": True}, links={42: "jane.doe"})
    assert _sync(ayon, {**SG_USER, "sg_status_list": "dis"}) == "deactivated"
    assert ayon.calls == [("patch", "users/jane.doe", {"active": False})]

    ayon = FakeAyon(users={"jane.doe": False}, links={42: "jane.doe"})
    assert _sync(ayon) == "activated"


def test_deactivation_is_optional():
    settings = {**SETTINGS, "user_sync": {"enabled": True}}
    ayon = FakeAyon(users={"jane.doe": True}, links={42: "jane.doe"})
    assert _sync(ayon, {**SG_USER, "sg_status_list": "dis"},
                 settings) is None
    assert ayon.calls == []


def test_ignored_emails():
    ayon = FakeAyon()
    assert _sync(ayon, {**SG_USER, "email": "Support@studio.com"}) is None
    assert ayon.calls == []


def _leecher(settings, sg_enabled_entities=("Shot",)):
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..",
                                    "leecher"))
    try:
        listener = importlib.import_module("leecher.listener")
    finally:
        sys.path.pop(0)
    leecher = listener.ShotgridListener.__new__(listener.ShotgridListener)
    leecher.sg_enabled_entities = list(sg_enabled_entities)
    leecher.settings = settings
    return leecher


def test_leecher_user_filter_only_when_enabled():
    projects = [{"type": "Project", "id": 5}]
    disabled = _leecher({})._build_shotgrid_filters(projects)
    assert "HumanUser" not in repr(disabled)

    enabled = _leecher(SETTINGS)._build_shotgrid_filters(projects)
    assert enabled[0]["filter_operator"] == "any"
    user_rule = enabled[0]["filters"][1]
    assert ["event_type", "is", "Shotgun_HumanUser_New"] in (
        user_rule["filters"])

    # User events are fetched even without synced projects.
    no_projects = _leecher(SETTINGS)._build_shotgrid_filters([])
    assert "Shotgun_HumanUser_New" in repr(no_projects)


def test_processor_handler():
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..",
                                    "processor"))
    try:
        handler = importlib.import_module("processor.handlers.sync_user")
    finally:
        sys.path.pop(0)
    processor = mock.Mock(settings=SETTINGS)
    event = {"sg_payload": {"meta": {"entity_id": 42}}}
    with mock.patch.object(handler, "sync_sg_user") as sync:
        handler.process_event(processor, event)
    sync.assert_called_once_with(
        processor.get_sg_connection.return_value, 42, SETTINGS)

    processor = mock.Mock(settings={})
    with mock.patch.object(handler, "sync_sg_user") as sync:
        handler.process_event(processor, event)
    sync.assert_not_called()
