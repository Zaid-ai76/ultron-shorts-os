"""Read-only check of the studio state used by a workflow runner."""

import json
import os
import urllib.request


def main() -> None:
    url = os.environ["SUPABASE_URL"].rstrip("/")
    key = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
    request = urllib.request.Request(
        url + "/rest/v1/studio_state?select=key,value",
        headers={"apikey": key, "Authorization": "Bearer " + key},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        rows = json.load(response)
    state = {row["key"]: row["value"] for row in rows}
    arc = state["story_arcs"]["active_arc"]
    if arc["title"] != "The Seven-Day Offline Chronicle":
        raise SystemExit("Unexpected active story title")
    if arc["arc_id"] != state["series_bible"]["arc_id"]:
        raise SystemExit("Story and bible IDs differ")
    if not isinstance(state["lessons_learned"], dict):
        raise SystemExit("Lessons state is unavailable")
    print("Studio state verified:", arc["title"], arc["arc_id"])


if __name__ == "__main__":
    main()
