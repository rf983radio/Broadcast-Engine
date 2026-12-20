"""Safe dynamic Icecast metadata updates for the RF983 source mount."""
from __future__ import annotations

import base64
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen


def update_icecast_metadata(source_url: str, username: str, password: str,
                            title: str, artist: str = "", timeout: float = 5.0) -> dict:
    """Update the source mount title; never return credentials or request URL."""
    source = urlsplit(source_url)
    if source.scheme != "icecast" or not source.hostname or not source.port or not source.path.startswith("/"):
        raise ValueError("invalid Icecast source URL")
    if not username or not password:
        raise ValueError("Icecast admin credentials are required")
    display = " - ".join(part.strip() for part in (title, artist) if part and part.strip())
    if not display:
        raise ValueError("metadata title is required")
    endpoint = f"http://{source.hostname}:{source.port}/admin/metadata"
    query = urlencode({"mode": "updinfo", "mount": source.path, "song": display})
    credentials = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
    request = Request(f"{endpoint}?{query}", headers={"Authorization": f"Basic {credentials}"})
    try:
        with urlopen(request, timeout=timeout) as response:
            status = int(response.status)
            return {"ok": 200 <= status < 300, "status": status,
                    "message": "Icecast metadata updated." if 200 <= status < 300 else "Icecast rejected metadata update."}
    except HTTPError as exc:
        return {"ok": False, "status": exc.code, "message": "Icecast rejected metadata update."}
    except (URLError, TimeoutError, OSError) as exc:
        return {"ok": False, "status": None, "message": f"Icecast metadata update failed: {type(exc).__name__}."}
