"""Helpers for the Graph Visualizer's system collections (_queries, _viewpoints, ...).

These collections are normally created by the ArangoDB web UI the first time the
Visualizer is opened, so on a fresh server the install scripts create them.
"""

from datetime import datetime, timezone


def now_iso() -> str:
    """UTC timestamp in the millisecond ISO format the web UI writes."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def ensure_collection(db, name: str, edge: bool = False) -> None:
    """Create `name` if missing (as a system collection when it starts with `_`)."""
    if not db.has_collection(name):
        db.create_collection(name, edge=edge, system=name.startswith("_"))


def upsert_by_fields(col, match: dict, doc: dict) -> str:
    """Replace the oldest document matching `match` (keeping its key/createdAt), else insert.

    Returns the `_id` of the written document.
    """
    existing = sorted(col.find(match), key=lambda d: d["_key"])
    now = now_iso()
    if existing:
        merged = {**doc, "_key": existing[0]["_key"],
                  "createdAt": existing[0].get("createdAt", now), "updatedAt": now}
        col.replace(merged, check_rev=False)
        return existing[0]["_id"]
    return col.insert({**doc, "createdAt": now, "updatedAt": now})["_id"]


def ensure_viewpoint(db, graph: str) -> str:
    """`_id` of the graph's Default viewpoint (else its first one), creating it if absent.

    Mirrors what the web UI does on first open; teardowns deliberately leave it.
    """
    ensure_collection(db, "_viewpoints")
    vp_col = db.collection("_viewpoints")
    vps = list(vp_col.find({"graphId": graph, "name": "Default"})) or list(vp_col.find({"graphId": graph}))
    if vps:
        return vps[0]["_id"]
    now = now_iso()
    return vp_col.insert({"graphId": graph, "name": "Default",
                          "description": f"Default viewpoint for {graph}",
                          "createdAt": now, "updatedAt": now})["_id"]
