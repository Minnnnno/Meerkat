"""The online demo (cloud.py): one private, temporary workspace per visitor.

Locally (streamlit run app.py) nothing changes: the usual uploads/, runs/, rooms/ and staff_colour.json are used.
Online, many people share one server, so each browser session gets its own copy under the temp folder, started
from the rooms that ship with the app. Workspaces left behind are deleted after KEEP_HOURS.
"""
import base64
import os
import shutil
import tempfile
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

from . import pipeline, rooms
from .config import hosted

BASE = Path(tempfile.gettempdir()) / "meerkat_demo"
KEEP_HOURS = 6


def clear_old(base=None, hours=KEEP_HOURS):
    """Delete workspaces not touched for this long."""
    base = Path(base or BASE)
    limit = time.time() - hours * 3600
    for d in base.iterdir() if base.exists() else []:
        if d.is_dir() and d.stat().st_mtime < limit:
            shutil.rmtree(d, ignore_errors=True)


def workspace(state):
    """Where this session's files live: .uploads, .runs, .rooms (folders) and .staff (file)."""
    if not hosted():
        return SimpleNamespace(uploads=Path("uploads"), runs=Path("runs"), rooms=rooms.ROOMS_DIR,
                               staff=pipeline.STAFF_FILE)
    sid = state.get("workspace_id")
    if sid is None:
        clear_old()
        sid = state["workspace_id"] = uuid.uuid4().hex
    d = BASE / sid
    if not (d / "rooms").exists():                 # first visit, or the workspace was cleared meanwhile
        if rooms.ROOMS_DIR.exists():
            shutil.copytree(rooms.ROOMS_DIR, d / "rooms")
        (d / "rooms").mkdir(parents=True, exist_ok=True)
    os.utime(d)                                    # in use: keep it
    return SimpleNamespace(uploads=d / "uploads", runs=d / "runs", rooms=d / "rooms", staff=d / "staff_colour.json")


# A data: address has no file name, so a download would be saved as "download": give it the name noted in it.
NAME_DOWNLOADS_JS = """<script>
if (!window.meerkatNames) {
  window.meerkatNames = true;
  const click = HTMLAnchorElement.prototype.click;
  HTMLAnchorElement.prototype.click = function () {
    const name = /^data:[^,]*;filename=([^;,]+)/.exec(this.href || "");
    if (name) this.download = decodeURIComponent(name[1]);
    return click.call(this);
  };
}
</script>"""


def inline_media():
    """Put videos, pictures and downloads inside the page, as data: addresses.

    Streamlit normally serves them from /media, out of the memory of the server that made them. Where requests can
    reach another copy of the server (Vercel), that fails with "not found": the video stays at 0:00. Sent this way
    they travel over the page's own connection, which always goes to the right copy.
    """
    from streamlit.runtime.memory_media_file_storage import MemoryMediaFileStorage

    def get_url(self, file_id):
        f = self.get_file(file_id)
        name = f";filename={quote(f.filename)}" if f.filename else ""        # downloads only
        return f"data:{f.mimetype}{name};base64,{base64.b64encode(f.content).decode()}"

    MemoryMediaFileStorage.get_url = get_url
