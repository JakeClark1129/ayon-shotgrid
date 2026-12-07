"""TERRITORY HACK: PublishedFile mirroring of synced Versions."""
import mock

import territory_published_files as tpf
import utils


class FakeShotgrid:
    def __init__(self, local_storage_ok=True):
        self.local_storage_ok = local_storage_ok
        self.published = {}
        self.calls = []

    def find_one(self, entity_type, filters, fields):
        if entity_type == "Version":
            return {"type": "Version", "id": 55,
                    "code": "O_0001_BUF_0010_comp_v028",
                    "project": {"type": "Project", "id": 9779},
                    "entity": {"type": "Shot", "id": 31246},
                    "sg_task": {"type": "Task", "id": 112763},
                    "sg_first_frame": 1001, "sg_last_frame": 1021}
        for pf_id, data in self.published.items():
            if data["version"] == filters[0][2]:
                return {"type": "PublishedFile", "id": pf_id}
        return None

    def _check_path(self, data):
        if "local_path" in data["path"] and not self.local_storage_ok:
            raise RuntimeError("no LocalStorage matches the path")

    def create(self, entity_type, data):
        self._check_path(data)
        pf_id = len(self.published) + 1
        self.published[pf_id] = dict(data)
        self.calls.append(("create", data))
        return {"type": entity_type, "id": pf_id}

    def update(self, entity_type, entity_id, data):
        if entity_type == "PublishedFile":
            self._check_path(data)
            self.published[entity_id].update(data)
        self.calls.append(("update", entity_type, data))
        return {"type": entity_type, "id": entity_id}


PATHS = {"sg_path_to_movie": "X:/p/v028/comp.mov",
         "sg_path_to_frames": "X:\\p\\v028\\comp.%04d.exr"}


def test_create_then_update():
    sg = FakeShotgrid()
    tpf.sync_published_file_for_version(sg, 55, PATHS)
    assert len(sg.published) == 1
    data = sg.published[1]
    assert data["sg_publish_path"] == "X:/p/v028/comp.%04d.exr"
    assert data["path"] == {"local_path": "X:/p/v028/comp.%04d.exr",
                            "name": "O_0001_BUF_0010_comp_v028"}
    assert data["code"] == "O_0001_BUF_0010_comp_v028"
    assert data["project"] == {"type": "Project", "id": 9779}
    assert data["version"] == {"type": "Version", "id": 55}
    assert (data["sg_first_frame"], data["sg_last_frame"]) == (1001, 1021)
    assert data["entity"]["type"] == "Shot" and data["task"]["id"] == 112763

    # Same Version again (e.g. a second media path event): update.
    tpf.sync_published_file_for_version(
        sg, 55, {"sg_path_to_movie": "X:/p/v028/comp_v2.mov"})
    assert len(sg.published) == 1
    assert sg.published[1]["sg_publish_path"] == "X:/p/v028/comp_v2.mov"


def test_falls_back_to_file_url_without_local_storage():
    sg = FakeShotgrid(local_storage_ok=False)
    tpf.sync_published_file_for_version(sg, 55, PATHS)
    assert sg.published[1]["path"]["url"] == "file:///X:/p/v028/comp.%04d.exr"


def test_no_paths_no_published_file():
    sg = FakeShotgrid()
    assert tpf.sync_published_file_for_version(sg, 55, {}) is None
    assert not sg.published


def test_update_movie_paths_creates_published_file():
    sg = FakeShotgrid()
    version = mock.Mock()
    version.attribs.get.side_effect = {
        "shotgridId": 55, "shotgridType": "Version"}.get
    hub = mock.Mock()
    hub.get_version_by_id.return_value = version
    utils.update_movie_paths(sg, hub, dict(PATHS, versionId="v1"))
    assert sg.calls[0][:2] == ("update", "Version")
    assert len(sg.published) == 1
