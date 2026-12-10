"""TERRITORY HACK: PublishedFile mirroring of synced Versions."""
import pytest

import territory_published_files as tpf

SCHEMA = {
    "code": "text", "name": "text", "project": "entity",
    "version": "entity", "entity": "entity", "task": "entity",
    "path": "url", "sg_publish_path": "url",
    "sg_publish_first_frame": "number", "sg_publish_last_frame": "number",
    "sg_first_frame": "number", "sg_last_frame": "number",
    "sg_step_output": "text", "sg_publish_type": "list",
}
PUBLISH_TYPES = ["Comp", "Graphics"]


class FakeShotgrid:
    def __init__(self, local_storage_ok=True, schema=None):
        self.local_storage_ok = local_storage_ok
        self.schema = schema or SCHEMA
        self.published = {}
        self.version_updates = []
        self.version_field_ok = True

    def schema_field_read(self, entity_type, field_name=None):
        schema = {
            name: {
                "data_type": {"value": data_type},
                "properties": {"valid_values": {"value": PUBLISH_TYPES}},
            }
            for name, data_type in self.schema.items()
        }
        if field_name:
            return {field_name: schema[field_name]}
        return schema

    def find_one(self, entity_type, filters, fields):
        if entity_type == "Version":
            return {"type": "Version", "id": 55,
                    "code": "O_0001_BUF_0010_comp_v028",
                    "project": {"type": "Project", "id": 9779},
                    "entity": {"type": "Shot", "id": 31246},
                    "sg_task": {"type": "Task", "id": 112763},
                    "sg_first_frame": 1001, "sg_last_frame": 1021,
                    "sg_primary_published_file": self.primary}
        for pf_id, data in self.published.items():
            if data["version"] == filters[0][2]:
                return {"type": "PublishedFile", "id": pf_id}
        return None

    def _check(self, data):
        unknown = set(data) - set(self.schema)
        assert not unknown, unknown
        for field in ("path", "sg_publish_path"):
            value = data.get(field)
            if (isinstance(value, dict) and "local_path" in value
                    and not self.local_storage_ok):
                raise RuntimeError("no LocalStorage matches the path")

    def create(self, entity_type, data):
        self._check(data)
        pf_id = len(self.published) + 1
        self.published[pf_id] = dict(data)
        return {"type": entity_type, "id": pf_id}

    primary = None

    def update(self, entity_type, entity_id, data):
        if entity_type == "Version":
            if not self.version_field_ok:
                raise RuntimeError("Version.sg_primary_published_file "
                                   "doesn't exist")
            self.version_updates.append(data)
            self.primary = data.get("sg_primary_published_file", self.primary)
            return {"type": entity_type, "id": entity_id}
        self._check(data)
        self.published[entity_id].update(data)
        return {"type": entity_type, "id": entity_id}


@pytest.fixture(autouse=True)
def clear_schema_cache():
    tpf._schema_cache.clear()


PATHS = {"sg_path_to_movie": "X:/p/v028/comp.mov",
         "sg_path_to_frames": "X:\\p\\v028\\comp.####.exr"}


def test_create_then_update():
    sg = FakeShotgrid()
    tpf.sync_published_file_for_version(sg, 55, PATHS)
    assert len(sg.published) == 1
    data = sg.published[1]
    link = {"local_path": "X:/p/v028/comp.%04d.exr",
            "name": "comp.%04d.exr"}
    assert data["sg_publish_path"] == link
    assert data["path"] == link
    assert data["code"] == "comp.%04d.exr"
    assert data["name"] == "O_0001_BUF_0010_comp_v028"
    assert data["project"] == {"type": "Project", "id": 9779}
    assert data["version"] == {"type": "Version", "id": 55}
    assert (data["sg_publish_first_frame"],
            data["sg_publish_last_frame"]) == (1001, 1021)
    assert (data["sg_first_frame"], data["sg_last_frame"]) == (1001, 1021)
    assert data["entity"]["type"] == "Shot" and data["task"]["id"] == 112763

    # Same Version again (e.g. a second media path event): update.
    tpf.sync_published_file_for_version(
        sg, 55, {"sg_path_to_movie": "X:/p/v028/comp_v2.mov"})
    assert len(sg.published) == 1
    assert sg.published[1]["code"] == "comp_v2.mov"


def test_only_existing_fields_and_text_paths():
    schema = {"code": "text", "project": "entity", "version": "entity",
              "path": "url", "sg_publish_path": "text"}
    sg = FakeShotgrid(schema=schema)
    tpf.sync_published_file_for_version(sg, 55, PATHS)
    data = sg.published[1]
    assert set(data) == set(schema)
    assert data["sg_publish_path"] == "X:/p/v028/comp.%04d.exr"


def test_falls_back_to_file_url_without_local_storage():
    sg = FakeShotgrid(local_storage_ok=False)
    tpf.sync_published_file_for_version(sg, 55, PATHS)
    assert sg.published[1]["path"]["url"] == "file:///X:/p/v028/comp.%04d.exr"
    assert sg.published[1]["sg_publish_path"]["url"].startswith("file:///")


def test_to_printf():
    assert tpf.to_printf("a/b.####.exr") == "a/b.%04d.exr"
    assert tpf.to_printf("a/b.%04d.exr") == "a/b.%04d.exr"


def test_no_paths_no_published_file():
    sg = FakeShotgrid()
    assert tpf.sync_published_file_for_version(sg, 55, {}) is None
    assert not sg.published


def test_sets_primary_published_file_once():
    sg = FakeShotgrid()
    tpf.sync_published_file_for_version(sg, 55, PATHS)
    primary = [u for u in sg.version_updates
               if "sg_primary_published_file" in u]
    assert primary == [
        {"sg_primary_published_file": {"type": "PublishedFile", "id": 1}}]
    # Already linked: no second primary update.
    tpf.sync_published_file_for_version(sg, 55, PATHS)
    assert len([u for u in sg.version_updates
                if "sg_primary_published_file" in u]) == 1


def test_primary_field_failure_keeps_published_file():
    sg = FakeShotgrid()
    sg.version_field_ok = False
    result = tpf.sync_published_file_for_version(sg, 55, PATHS)
    assert result == {"type": "PublishedFile", "id": 1}
    assert len(sg.published) == 1


def test_task_category_fields():
    sg = FakeShotgrid()
    tpf.sync_published_file_for_version(sg, 55, PATHS, "Comp")
    data = sg.published[1]
    assert data["sg_step_output"] == "comp"
    # List field: the valid value matching case-insensitively.
    assert data["sg_publish_type"] == "Comp"


def test_other_task_types_are_graphics():
    sg = FakeShotgrid()
    tpf.sync_published_file_for_version(sg, 55, PATHS, "ScreenGraphics")
    data = sg.published[1]
    # Each field has its own value for the category.
    assert data["sg_step_output"] == "graphic"
    assert data["sg_publish_type"] == "Graphics"


def test_get_task_category():
    assert tpf.get_task_category("comp") == "comp"
    assert tpf.get_task_category(" Compositing ") == "comp"
    assert tpf.get_task_category("Graphics") == "graphics"
    assert tpf.get_task_category(None) == "graphics"


def test_version_gets_task_category_fields():
    sg = FakeShotgrid()
    tpf.sync_published_file_for_version(sg, 55, PATHS, "ScreenGraphics")
    assert {"sg_step_output": "graphic", "sg_publish_type": "Graphics"} \
        in sg.version_updates
    sg.version_updates.clear()
    tpf.sync_published_file_for_version(sg, 55, PATHS, "Comp")
    assert sg.version_updates == [
        {"sg_step_output": "comp", "sg_publish_type": "Comp"}]
