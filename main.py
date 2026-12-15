"""
NFHS-5 India Health Atlas — FastAPI Backend
Runs the full analysis pipeline from the notebook and exposes:
  GET /api/health-data      → state-level health metrics (JSON)
  GET /api/risk-index       → composite risk scores, tiers, BFS clusters (JSON)
  GET /api/summary          → national summary stats (JSON)
  GET /api/map              → Folium interactive choropleth (HTML fragment)
  GET /                     → serves the dashboard HTML
"""

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
import pandas as pd
import numpy as np
import json
import os
import io
import base64
import traceback
from collections import deque
from pathlib import Path

# ── optional folium ──────────────────────────────────────────────────────────
try:
    import folium
    FOLIUM_AVAILABLE = True
except ImportError:
    FOLIUM_AVAILABLE = False

app = FastAPI(title="NFHS-5 Health Atlas API", version="1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── paths ────────────────────────────────────────────────────────────────────
BASE_DIR   = Path(__file__).parent
DATA_DIR   = BASE_DIR / "data"
STATIC_DIR = BASE_DIR / "static"
STATIC_DIR.mkdir(exist_ok=True)

# Serve static files (CSS/JS/images)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

# ─────────────────────────────────────────────────────────────────────────────
# NFHS-5 DATA
# cleaned_nfhs5.csv is the notebook's output: NFHS-5 (2019-21) state fact-sheet
# values, in percent. The analysis covers the 31 states and UTs in STATE_META.
# ─────────────────────────────────────────────────────────────────────────────
INDICATORS = [
    "Obesity_Women", "Obesity_Men", "Anaemia_Women", "Anaemia_Children",
    "BloodSugar_Women", "BloodSugar_Men", "Hypertension_Women", "Hypertension_Men",
]
CSV_NAME_FIXES = {"NCT Delhi": "Delhi"}


def load_nfhs5() -> list[dict]:
    df = pd.read_csv(BASE_DIR / "cleaned_nfhs5.csv")
    df["State"] = df["State"].replace(CSV_NAME_FIXES)
    df = df[df["State"].isin(STATE_META)]
    missing = set(STATE_META) - set(df["State"])
    if missing:
        raise ValueError(f"states missing from cleaned_nfhs5.csv: {sorted(missing)}")
    return df[["State"] + INDICATORS].round(1).to_dict(orient="records")


# State abbreviation + region mapping
STATE_META = {
    "Andhra Pradesh":     ("AP","South"),
    "Arunachal Pradesh":  ("AR","North East"),
    "Assam":              ("AS","North East"),
    "Bihar":              ("BR","East"),
    "Chhattisgarh":       ("CG","Central"),
    "Goa":                ("GA","West"),
    "Gujarat":            ("GJ","West"),
    "Haryana":            ("HR","North"),
    "Himachal Pradesh":   ("HP","North"),
    "Jharkhand":          ("JH","East"),
    "Karnataka":          ("KA","South"),
    "Kerala":             ("KL","South"),
    "Madhya Pradesh":     ("MP","Central"),
    "Maharashtra":        ("MH","West"),
    "Manipur":            ("MN","North East"),
    "Meghalaya":          ("ML","North East"),
    "Mizoram":            ("MZ","North East"),
    "Nagaland":           ("NL","North East"),
    "Odisha":             ("OD","East"),
    "Punjab":             ("PB","North"),
    "Rajasthan":          ("RJ","North West"),
    "Sikkim":             ("SK","North East"),
    "Tamil Nadu":         ("TN","South"),
    "Telangana":          ("TS","South"),
    "Tripura":            ("TR","North East"),
    "Uttar Pradesh":      ("UP","North"),
    "Uttarakhand":        ("UK","North"),
    "West Bengal":        ("WB","East"),
    "Delhi":              ("DL","North"),
    "Jammu & Kashmir":    ("JK","North"),
    "Puducherry":         ("PY","South"),
}

NFHS5 = load_nfhs5()

KNN_K = 3  # mutual nearest neighbours per state in the clustering graph

# ── Analysis pipeline ─────────────────────────────────────────────────────────

def run_pipeline():
    """
    Executes Tasks 1 & 2 from the notebook:
    Task 1 — Composite Health Risk Index
    Task 2 — State Clustering via Graph + BFS
    Returns (health_df, risk_df, clusters)
    """
    health_df = pd.DataFrame(NFHS5)
    health_df["Gender_Obesity_Gap"] = health_df["Obesity_Women"] - health_df["Obesity_Men"]

    # ── Task 1: Composite Risk ───────────────────────────────────────────────
    risk_df = health_df.copy()
    risk_columns = [
        "Obesity_Women","Obesity_Men",
        "Anaemia_Children","Anaemia_Women",
        "BloodSugar_Women","BloodSugar_Men",
        "Hypertension_Women","Hypertension_Men",
    ]

    # Min-max normalise
    for col in risk_columns:
        mn, mx = risk_df[col].min(), risk_df[col].max()
        risk_df[col] = (risk_df[col] - mn) / (mx - mn)

    risk_df["Composite_Risk"] = (
          0.20 * risk_df["Obesity_Women"]
        + 0.15 * risk_df["Obesity_Men"]
        + 0.20 * risk_df["Anaemia_Children"]
        + 0.15 * risk_df["Anaemia_Women"]
        + 0.10 * risk_df["BloodSugar_Women"]
        + 0.10 * risk_df["BloodSugar_Men"]
        + 0.05 * risk_df["Hypertension_Women"]
        + 0.05 * risk_df["Hypertension_Men"]
    )

    q1 = risk_df["Composite_Risk"].quantile(0.25)
    q2 = risk_df["Composite_Risk"].quantile(0.50)
    q3 = risk_df["Composite_Risk"].quantile(0.75)

    def assign(x):
        if x >= q3: return "Critical"
        elif x >= q2: return "High"
        elif x >= q1: return "Moderate"
        return "Low"

    risk_df["Risk_Tier"] = risk_df["Composite_Risk"].apply(assign)
    risk_df = risk_df.sort_values("Composite_Risk", ascending=False).reset_index(drop=True)
    risk_df["Rank"] = risk_df.index + 1

    # ── Task 2: BFS Clustering ───────────────────────────────────────────────
    # Nodes are states; an edge joins two states whose 8-indicator health
    # PROFILES (min-max normalised) are mutual k-nearest neighbours. BFS then
    # finds the connected components.
    #
    # The first version linked states whose composite scores were within 0.05.
    # A threshold on one number chains: A~B and B~C link A to C however far
    # apart they are, and 27 of 31 states fell into a single cluster. It also
    # grouped states by how bad they are rather than by what is wrong. Mutual
    # kNN on the full profile stops chaining and groups by the kind of burden.
    states = risk_df["State"].tolist()
    profile = risk_df.set_index("State").loc[states, risk_columns].to_numpy()
    dist = np.sqrt(((profile[:, None, :] - profile[None, :, :]) ** 2).sum(axis=-1))
    neighbours = [set(np.argsort(dist[i])[1:KNN_K + 1]) for i in range(len(states))]

    graph = {s: [] for s in states}
    for i in range(len(states)):
        for j in neighbours[i]:
            if i in neighbours[j] and states[j] not in graph[states[i]]:
                graph[states[i]].append(states[j])
                graph[states[j]].append(states[i])

    visited, clusters, cluster_map = set(), [], {}
    for state in graph:
        if state not in visited:
            queue = deque([state])
            visited.add(state)
            cluster = []
            while queue:
                node = queue.popleft()
                cluster.append(node)
                for nb in graph[node]:
                    if nb not in visited:
                        visited.add(nb)
                        queue.append(nb)
            clusters.append(cluster)
            cid = len(clusters)
            for s in cluster:
                cluster_map[s] = cid

    risk_df["BFS_Cluster"] = risk_df["State"].map(cluster_map)
    return health_df, risk_df, clusters


# Run once at startup
_health_df, _risk_df, _clusters = run_pipeline()


# ── API routes ────────────────────────────────────────────────────────────────

@app.get("/api/health-data")
def get_health_data():
    """Returns raw health metrics per state with abbr + region."""
    rows = []
    for row in NFHS5:
        abbr, region = STATE_META.get(row["State"], ("??", "Other"))
        rows.append({**row, "abbr": abbr, "region": region})
    return JSONResponse(content=rows)


@app.get("/api/risk-index")
def get_risk_index():
    """Returns composite risk scores, tiers, ranks, BFS cluster IDs."""
    result = []
    for _, row in _risk_df.iterrows():
        abbr, region = STATE_META.get(row["State"], ("??", "Other"))
        result.append({
            "rank":          int(row["Rank"]),
            "state":         row["State"],
            "abbr":          abbr,
            "region":        region,
            "composite_risk": round(float(row["Composite_Risk"]), 4),
            "risk_tier":     row["Risk_Tier"],
            "bfs_cluster":   int(row["BFS_Cluster"]),
        })
    return JSONResponse(content=result)


@app.get("/api/clusters")
def get_clusters():
    """Returns BFS cluster details."""
    return JSONResponse(content={
        "total_clusters": len(_clusters),
        "clusters": [
            {"cluster_id": i+1, "states": sorted(c), "size": len(c),
             "mean_indicators": _health_df[_health_df["State"].isin(c)][INDICATORS].mean().round(1).to_dict()}
            for i, c in enumerate(_clusters)
        ]
    })


@app.get("/api/summary")
def get_summary():
    """National-level summary statistics."""
    df = pd.DataFrame(NFHS5)
    tier_counts = _risk_df["Risk_Tier"].value_counts().to_dict()
    return JSONResponse(content={
        "total_states":          int(len(df)),
        "total_clusters":        int(len(_clusters)),
        "avg_anaemia_women":     round(float(df["Anaemia_Women"].mean()), 1),
        "avg_anaemia_children":  round(float(df["Anaemia_Children"].mean()), 1),
        "avg_obesity_women":     round(float(df["Obesity_Women"].mean()), 1),
        "avg_hypertension_women":round(float(df["Hypertension_Women"].mean()), 1),
        "highest_risk_state":    str(_risk_df.iloc[0]["State"]),
        "lowest_risk_state":     str(_risk_df.iloc[-1]["State"]),
        "tier_counts":           tier_counts,
    })


@app.get("/api/map", response_class=HTMLResponse)
def get_map():
    """
    Returns an embedded Folium choropleth map as a self-contained HTML fragment.
    Requires india_state.geojson in the data/ directory.
    Falls back to a friendly message if GeoJSON or folium is unavailable.
    """
    geojson_path = DATA_DIR / "india_state.geojson"

    if not FOLIUM_AVAILABLE:
        return HTMLResponse(content=_map_unavailable("Folium library not installed. Run: pip install folium"))

    if not geojson_path.exists():
        return HTMLResponse(content=_map_unavailable(
            "Place <code>india_state.geojson</code> in the <code>data/</code> folder next to main.py "
            "to enable the interactive choropleth map.<br><br>"
            "You can download it from: "
            "<a href='https://github.com/Subhash9325/GeoJson-Data-of-Indian-States' target='_blank' style='color:#60a5fa'>GitHub — Indian States GeoJSON</a>"
        ))

    try:
        with open(geojson_path, "r", encoding="utf-8") as f:
            geojson_data = json.load(f)

        map_df = _risk_df.copy()
        state_mapping = {
            "Andaman & Nicobar Islands": "Andaman and Nicobar",
            "Dadra & Nagar Haveli and Daman & Diu": "Dadra and Nagar Haveli and Daman and Diu",
            "NCT of Delhi": "Delhi",
            "Jammu & Kashmir": "Jammu and Kashmir",
        }
        map_df["State"] = map_df["State"].replace(state_mapping)
        map_df = map_df[~map_df["State"].isin(["Lakshadweep", "Ladakh"])]

        india_map = folium.Map(location=[22.5, 79], zoom_start=5, tiles="OpenStreetMap")

        folium.Choropleth(
            geo_data=geojson_data,
            data=map_df,
            columns=["State", "Composite_Risk"],
            key_on="feature.properties.NAME_1",
            fill_color="YlOrRd",
            fill_opacity=0.8,
            line_opacity=0.4,
            legend_name="Composite Health Risk Index",
        ).add_to(india_map)

        risk_cols_norm = [
            "Obesity_Women","Obesity_Men","Anaemia_Children","Anaemia_Women",
            "BloodSugar_Women","BloodSugar_Men","Hypertension_Women","Hypertension_Men",
        ]
        color_map = {"Critical":"darkred","High":"red","Moderate":"orange","Low":"green"}

        for _, row in map_df.iterrows():
            state = row["State"]
            lat = lon = None
            for feat in geojson_data["features"]:
                if feat["properties"]["NAME_1"] == state:
                    coords = feat["geometry"]["coordinates"]
                    if feat["geometry"]["type"] == "Polygon":
                        lon = sum(p[0] for p in coords[0]) / len(coords[0])
                        lat = sum(p[1] for p in coords[0]) / len(coords[0])
                    else:
                        largest = max(coords, key=len)
                        lon = sum(p[0] for p in largest[0]) / len(largest[0])
                        lat = sum(p[1] for p in largest[0]) / len(largest[0])
                    break
            if lat is None:
                continue

            top2 = row[risk_cols_norm].sort_values(ascending=False).head(2).index.tolist()
            popup_html = f"""
            <div style='font-family:Inter,sans-serif;min-width:200px'>
              <b style='font-size:1rem'>{row['State']}</b><br>
              <span style='color:#64748b;font-size:0.8rem'>{row['Risk_Tier']} Risk · Cluster {row['BFS_Cluster']}</span>
              <hr style='border:none;border-top:1px solid #e2e8f0;margin:6px 0'>
              <b>Composite Risk:</b> {row['Composite_Risk']:.3f}<br>
              <b>Top Indicators:</b> {', '.join(top2)}
            </div>
            """
            color = color_map.get(row["Risk_Tier"], "blue")
            folium.CircleMarker(
                location=[lat, lon],
                radius=max(5, row["Composite_Risk"] * 30),
                color=color, fill=True, fill_color=color, fill_opacity=0.8,
                popup=folium.Popup(popup_html, max_width=300),
                tooltip=f"{row['State']} — {row['Risk_Tier']}"
            ).add_to(india_map)

        folium.LayerControl().add_to(india_map)

        # Extract only the body content (strip the full HTML wrapping)
        raw_html = india_map._repr_html_()
        return HTMLResponse(content=raw_html)

    except Exception as e:
        return HTMLResponse(content=_map_unavailable(f"Error generating map: {str(e)}"))


def _map_unavailable(reason: str) -> str:
    return f"""
    <div style="display:flex;flex-direction:column;align-items:center;justify-content:center;
                height:400px;background:#f0f4ff;border-radius:16px;padding:2rem;text-align:center">
      <div style="font-size:3rem;margin-bottom:1rem">🗺️</div>
      <div style="font-size:1.1rem;font-weight:600;color:#0f1535;margin-bottom:0.5rem">Map Unavailable</div>
      <div style="color:#64748b;font-size:0.9rem;max-width:480px;line-height:1.7">{reason}</div>
    </div>
    """


# ── Dashboard HTML (serves the frontend) ─────────────────────────────────────
DASHBOARD_PATH = BASE_DIR / "static" / "index.html"

@app.get("/", response_class=HTMLResponse)
def serve_dashboard():
    if DASHBOARD_PATH.exists():
        return HTMLResponse(content=DASHBOARD_PATH.read_text(encoding="utf-8"))
    return HTMLResponse(content="<h1>Dashboard not found — place index.html in static/</h1>", status_code=404)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
