"""Freeze the FastAPI app into a static site for GitHub Pages.

    python build_static.py

1. Rewrites the `stateData` literal in static/index.html from the same NFHS-5
   rows the API serves, so the front-end charts can never drift from the data.
2. Calls every API endpoint in-process and saves the responses under
   docs/api/, then writes docs/index.html with STATIC_MODE on so the page reads
   those files instead of a live server.
"""
import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

import main

ROOT = Path(__file__).resolve().parent
INDEX = ROOT / "static" / "index.html"
DOCS = ROOT / "docs"


def state_data_literal() -> str:
    rows = []
    for r in main.NFHS5:
        abbr, region = main.STATE_META[r["State"]]
        vals = ", ".join(f"{k}:{r[k]}" for k in main.INDICATORS)
        rows.append(f'  {{ state:"{r["State"]}", abbr:"{abbr}", region:"{region}", {vals} }}')
    return "let stateData = [\n" + ",\n".join(rows) + "\n];"


def main_() -> None:
    html = INDEX.read_text(encoding="utf-8")
    html, n = re.subn(r"let stateData = \[\n.*?\n\];", state_data_literal(), html, count=1, flags=re.S)
    assert n == 1, "stateData literal not found"
    INDEX.write_text(html, encoding="utf-8")

    client = TestClient(main.app)
    (DOCS / "api").mkdir(parents=True, exist_ok=True)
    for name in ("health-data", "risk-index", "clusters", "summary"):
        r = client.get(f"/api/{name}")
        r.raise_for_status()
        (DOCS / "api" / f"{name}.json").write_text(json.dumps(r.json(), indent=1))
    (DOCS / "api" / "map.html").write_text(client.get("/api/map").text, encoding="utf-8")

    static = html.replace("const STATIC_MODE = false;", "const STATIC_MODE = true;", 1)
    (DOCS / "index.html").write_text(static, encoding="utf-8")

    s = client.get("/api/summary").json()
    print(f"{s['total_states']} states, {s['total_clusters']} clusters; highest risk {s['highest_risk_state']}, "
          f"lowest {s['lowest_risk_state']}; tiers {s['tier_counts']}")
    for c in client.get("/api/clusters").json()["clusters"]:
        print(f"  cluster {c['cluster_id']} ({c['size']}): {', '.join(c['states'])}")


if __name__ == "__main__":
    main_()
