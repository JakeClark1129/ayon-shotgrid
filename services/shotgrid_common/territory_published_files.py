"""TERRITORY HACK: mirror synced Versions as Flow PublishedFiles.

Temporary, studio specific, not meant for upstream. Territory's legacy
client tools read publish paths from PublishedFile entities, which AYON does
not create. After the media paths of a Version are synced (the
'flow.version.mediapath' event sent at the end of every AYON publish), a
PublishedFile linked to that Version is created, or updated if one exists.

Fields written: path, sg_publish_path, project, sg_first_frame,
sg_last_frame, version, code (plus entity and task when known).

To remove: delete this module and its call in `utils.update_movie_paths`.
"""
from utils import get_logger

log = get_logger(__file__)

# Path preference: frames first, then the movie.
PATH_FIELDS = ("sg_path_to_frames", "sg_path_to_movie")


def sync_published_file_for_version(sg_session, sg_version_id, media_paths):
    """Create or update the PublishedFile mirroring a Flow Version.

    Args:
        sg_session (shotgun_api3.Shotgun): Flow session.
        sg_version_id (int): The synced Flow Version.
        media_paths (dict): The media path fields just written on the
            Version ('sg_path_to_frames', 'sg_path_to_movie', ...).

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
    path = path.replace("\\", "/")

    sg_version = sg_session.find_one(
        "Version",
        [["id", "is", int(sg_version_id)]],
        ["code", "project", "entity", "sg_task",
         "sg_first_frame", "sg_last_frame"],
    )
    if not sg_version:
        log.warning(f"Flow Version {sg_version_id} not found, "
                    "PublishedFile not created.")
        return None

    version_link = {"type": "Version", "id": sg_version["id"]}
    data = {
        "code": sg_version["code"],
        "project": sg_version["project"],
        "version": version_link,
        "sg_publish_path": path,
        "sg_first_frame": sg_version.get("sg_first_frame"),
        "sg_last_frame": sg_version.get("sg_last_frame"),
    }
    if sg_version.get("entity"):
        data["entity"] = sg_version["entity"]
    if sg_version.get("sg_task"):
        data["task"] = sg_version["sg_task"]

    existing = sg_session.find_one(
        "PublishedFile", [["version", "is", version_link]], ["id"])

    # 'path' is a file/link field: a local file link needs a Flow
    # LocalStorage matching the path; fall back to a file:// URL.
    for path_value in (
        {"local_path": path, "name": sg_version["code"]},
        {"url": f"file:///{path.lstrip('/')}", "name": sg_version["code"]},
    ):
        data["path"] = path_value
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
            return result
        except Exception as exc:
            if "local_path" in path_value:
                log.warning(
                    f"Local file link failed for '{path}' ({exc}); "
                    "retrying as a file:// URL. Add a Flow LocalStorage "
                    "for this root to get local links.")
                continue
            log.error(f"Unable to create PublishedFile for Version "
                      f"{sg_version['code']}: {exc}")
            return None
    return None
