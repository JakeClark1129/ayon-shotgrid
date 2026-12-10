"""TERRITORY HACK: mirror synced Versions as Flow PublishedFiles.

Temporary, studio specific, not meant for upstream. Territory's legacy
client tools (e.g. the Nuke QuickTime render script) read publish paths
from PublishedFile entities, which AYON does not create. After the media
paths of a Version are synced (the 'flow.version.mediapath' event sent at
the end of every AYON publish), a PublishedFile linked to that Version is
created, or updated if one exists.

What the legacy render script reads:
    sg_publish_path   file/link field: 'local_path', else 'url'.
    code              contains '%' for image sequences (file name).
    sg_publish_first_frame / sg_publish_last_frame   used when it does.
    sg_step_output, sg_publish_type   from the AYON task type: 'comp', or
                      'graphic' / 'graphics' for any other task type.
    project, version, entity, task   re-queried for slate data.
    path              file/link field ('local_path').

The Version's 'sg_primary_published_file' is then set to the PublishedFile.

Fields are written only when they exist on PublishedFile, and file/link
fields get a link dict while text fields get the plain path.

To remove: delete this module and its call in `utils.update_movie_paths`.
"""
import os
import re

from utils import get_logger, get_sg_field_value_for_text

log = get_logger(__file__)

# Path preference: frames first, then the movie.
PATH_FIELDS = ("sg_path_to_frames", "sg_path_to_movie")
# Path fields of the PublishedFile.
PUBLISHED_PATH_FIELDS = ("path", "sg_publish_path")
# Version field pointing at its PublishedFile.
PRIMARY_FIELD = "sg_primary_published_file"
# PublishedFile field -> {task category: value}. The value is matched to
# the field type (text, list value or linked entity by code/name); the two
# fields link to different entities, named 'graphic' and 'graphics'.
TASK_CATEGORY_FIELDS = {
    "sg_step_output": {"comp": "comp", "graphics": "graphic"},
    "sg_publish_type": {"comp": "comp", "graphics": "graphics"},
}
# AYON task type (lowercase) -> task category; any other task type, or no
# task, is DEFAULT_TASK_CATEGORY.
TASK_CATEGORY_BY_TASK_TYPE = {
    "comp": "comp",
    "compositing": "comp",
}
DEFAULT_TASK_CATEGORY = "graphics"
# PublishedFile frame fields -> Version frame fields.
FRAME_FIELDS = {
    "sg_publish_first_frame": "sg_first_frame",
    "sg_publish_last_frame": "sg_last_frame",
    "sg_first_frame": "sg_first_frame",
    "sg_last_frame": "sg_last_frame",
}

_schema_cache = {}


def _get_field_types(sg_session):
    """PublishedFile field name -> Flow data type (cached per process)."""
    if "PublishedFile" not in _schema_cache:
        schema = sg_session.schema_field_read("PublishedFile")
        _schema_cache["PublishedFile"] = {
            name: info.get("data_type", {}).get("value")
            for name, info in schema.items()
        }
    return _schema_cache["PublishedFile"]


def to_printf(path):
    """Replace '####' frame tokens by '%04d', as the legacy tools expect."""
    return re.sub(r"#+", lambda m: f"%0{len(m.group(0))}d", path)


def get_task_category(task_type):
    """'comp' for Comp task types, 'graphics' for everything else."""
    return TASK_CATEGORY_BY_TASK_TYPE.get(
        (task_type or "").strip().lower(), DEFAULT_TASK_CATEGORY)


def sync_published_file_for_version(
    sg_session, sg_version_id, media_paths, task_type=None
):
    """Create or update the PublishedFile mirroring a Flow Version.

    Args:
        sg_session (shotgun_api3.Shotgun): Flow session.
        sg_version_id (int): The synced Flow Version.
        media_paths (dict): The media path fields just written on the
            Version ('sg_path_to_frames', 'sg_path_to_movie', ...).
        task_type (Optional[str]): AYON task type of the version, for
            `TASK_CATEGORY_FIELDS`.

    Returns:
        Optional[dict]: The created or updated PublishedFile, or None.
    """
    path = next(
        (media_paths[field] for field in PATH_FIELDS
         if media_paths.get(field)),
        None,
    )
    if not path:
        log.debug(f"No media path for Version {sg_version_id}, "
                  "PublishedFile not created.")
        return None
    path = to_printf(path.replace("\\", "/"))
    file_name = os.path.basename(path)

    sg_version = sg_session.find_one(
        "Version",
        [["id", "is", int(sg_version_id)]],
        ["code", "project", "entity", "sg_task",
         "sg_first_frame", "sg_last_frame", PRIMARY_FIELD],
    )
    if not sg_version:
        log.warning(f"Flow Version {sg_version_id} not found, "
                    "PublishedFile not created.")
        return None
    if not sg_version.get("entity"):
        log.warning(f"Flow Version {sg_version['code']} has no entity link; "
                    "legacy tools need one on the PublishedFile.")

    field_types = _get_field_types(sg_session)
    version_link = {"type": "Version", "id": sg_version["id"]}
    data = {
        # File name, so image sequences keep their '%04d' token.
        "code": file_name,
        "name": sg_version["code"],
        "project": sg_version["project"],
        "version": version_link,
        "entity": sg_version.get("entity"),
        "task": sg_version.get("sg_task"),
    }
    for pf_field, version_field in FRAME_FIELDS.items():
        data[pf_field] = sg_version.get(version_field)
    task_category = get_task_category(task_type)
    for pf_field, values in TASK_CATEGORY_FIELDS.items():
        if pf_field in field_types:
            data[pf_field] = get_sg_field_value_for_text(
                sg_session, "PublishedFile", pf_field,
                values.get(task_category, task_category))
    data = {
        key: value for key, value in data.items()
        if key in field_types and value is not None
    }
    link_fields = [
        field for field in PUBLISHED_PATH_FIELDS
        if field_types.get(field) == "url"
    ]
    for field in PUBLISHED_PATH_FIELDS:
        if field in field_types and field not in link_fields:
            data[field] = path

    existing = sg_session.find_one(
        "PublishedFile", [["version", "is", version_link]], ["id"])

    # A local file link needs a Flow LocalStorage matching the path; fall
    # back to a file:// URL.
    for link in (
        {"local_path": path, "name": file_name},
        {"url": f"file:///{path.lstrip('/')}", "name": file_name},
    ):
        for field in link_fields:
            data[field] = dict(link)
        try:
            if existing:
                result = sg_session.update(
                    "PublishedFile", existing["id"], data)
                log.info(f"Updated PublishedFile {existing['id']} for "
                         f"Version {sg_version['code']}.")
            else:
                result = sg_session.create("PublishedFile", data)
                log.info(f"Created PublishedFile {result['id']} for "
                         f"Version {sg_version['code']}.")
        except Exception as exc:
            if link_fields and "local_path" in link:
                log.warning(
                    f"Local file link failed for '{path}' ({exc}); "
                    "retrying as a file:// URL. Add a Flow LocalStorage "
                    "for this root, legacy tools need local paths.")
                continue
            log.error(f"Unable to create PublishedFile for Version "
                      f"{sg_version['code']}: {exc}")
            return None
        set_primary_published_file(sg_session, sg_version, result)
        return result
    return None


def set_primary_published_file(sg_session, sg_version, published_file):
    """Point the Version's 'sg_primary_published_file' at the PublishedFile.

    Skipped when it already does; a failure (e.g. the field is missing) is
    logged and does not undo the PublishedFile.
    """
    link = {"type": "PublishedFile", "id": published_file["id"]}
    current = sg_version.get(PRIMARY_FIELD)
    if current and current.get("id") == link["id"]:
        return
    try:
        sg_session.update("Version", sg_version["id"], {PRIMARY_FIELD: link})
        log.info(f"Set {PRIMARY_FIELD} of Version {sg_version['code']} to "
                 f"PublishedFile {link['id']}.")
    except Exception as exc:
        log.error(f"Unable to set {PRIMARY_FIELD} of Version "
                  f"{sg_version['code']}: {exc}")
