from fastapi.testclient import TestClient

import main

client = TestClient(main.app)


def test_uses_real_nfhs5_values():
    rows = {r["State"]: r for r in client.get("/api/health-data").json()}
    assert len(rows) == 31
    assert rows["Andhra Pradesh"]["Anaemia_Children"] == 63.2
    assert rows["Kerala"]["Anaemia_Children"] == 39.4


def test_risk_index_is_ranked_and_tiered():
    r = client.get("/api/risk-index").json()
    scores = [x["composite_risk"] for x in r]
    assert scores == sorted(scores, reverse=True)
    assert {x["risk_tier"] for x in r} == {"Critical", "High", "Moderate", "Low"}
    assert all(0 <= s <= 1 for s in scores)


def test_clusters_partition_the_states():
    c = client.get("/api/clusters").json()
    states = [s for cl in c["clusters"] for s in cl["states"]]
    assert len(states) == len(set(states)) == 31
    assert c["total_clusters"] > 2  # the old score-threshold graph collapsed to one giant cluster


def test_map_renders():
    html = client.get("/api/map").text
    assert "Map Unavailable" not in html
