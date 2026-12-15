# nfhs-5 health risk surveillance

**live demo:** https://groovycatblaze.github.io/samsung-health-surveillance/

state-level health risk analysis across india using nfhs-5 (2019–21) data. computes a composite risk index, clusters states via bfs graph traversal, and serves everything through a fastapi backend with an interactive choropleth dashboard.

---

## what it does

takes eight nfhs-5 indicators (overweight/obesity, anaemia, high blood sugar and high blood pressure, split by women/men, plus child anaemia) across 31 indian states and uts and runs them through:

1. **min-max normalisation** across all indicators
2. **weighted composite scoring** to produce a single composite health risk index (chri) per state
3. **bfs graph clustering** — each state is a node; two states are linked when their normalised 8-indicator profiles are mutual 3-nearest neighbours; bfs finds the connected components
4. **quartile-based tier labelling** — low / moderate / high / critical
5. a **fastapi backend** serving all of this as json, plus a folium choropleth map as an html fragment

---

## stack

- python 3, fastapi, uvicorn
- pandas, numpy
- folium
- geojson for india state boundaries

---

## quickstart

```bash
git clone https://github.com/groovycatblaze/samsung-health-surveillance
cd samsung-health-surveillance
pip install -r requirements.txt
uvicorn main:app --reload
```

open `http://localhost:8000`. the dashboard is served from `static/index.html`.

the map uses `data/india_state.geojson` (included). if it is missing, `/api/map` returns a fallback message instead of crashing.

---

## api endpoints

| endpoint | returns |
|---|---|
| `GET /api/health-data` | raw state metrics + region labels |
| `GET /api/risk-index` | chri scores, risk tiers, bfs cluster ids |
| `GET /api/clusters` | all bfs clusters as grouped state lists |
| `GET /api/summary` | national averages + tier distribution |
| `GET /api/map` | folium choropleth as embeddable html |

---

## repo structure

```
├── main.py                        # fastapi app + full analysis pipeline
├── NFHS-5.ipynb                   # original analysis notebook
├── cleaned_nfhs5.csv              # preprocessed dataset
├── Composite_Health_Risk_Index.csv
├── data/
│   └── india_state.geojson        # state boundaries (36 states/uts)
├── static/
│   └── index.html                 # dashboard frontend
└── requirements.txt
```

---

## key findings

- **puducherry, punjab, tamil nadu, andhra pradesh and delhi** have the highest composite risk (0.756, 0.683, 0.662, 0.646, 0.631); **nagaland and meghalaya** the lowest (0.160, 0.176)
- **double burden:** punjab has 40.8% of women overweight/obese *and* 58.7% anaemic
- **kerala** has the lowest child anaemia (39.4%) but the highest high blood sugar (24.8% of women, 27.0% of men): its burden has shifted to lifestyle disease
- **gujarat** has the highest child anaemia (79.7%), above bihar (69.4%); **west bengal** the highest anaemia among women (71.4%)
- bfs finds **5 clusters**: a 17-state "double burden" group (south, west, punjab, haryana, delhi, west bengal); a 7-state "anaemia belt" with low lifestyle disease (up, bihar, mp, rajasthan, jharkhand, chhattisgarh, assam); a 5-state north-east/hill group with low anaemia; and two outliers, j&k and meghalaya

### why the clustering changed

the first version linked states whose composite scores were within 0.05. a threshold on one number *chains* (a~b and b~c joins a to c however far apart they are) and put 27 of 31 states in one cluster. it also grouped states by how bad they are rather than by what is wrong. mutual k-nearest neighbours on the full profile stops chaining, and the clusters now describe the kind of burden, which is what a policy response depends on.

## dataset

national family health survey (nfhs-5), 2019–21. `cleaned_nfhs5.csv` is the notebook's output (state fact-sheet values, in percent); `main.py` loads it at startup. state boundaries: `data/india_state.geojson`, current 36 states/uts (from apache superset's country map plugin, apache-2.0).

## static site

`python build_static.py` calls every endpoint in-process, saves the responses under `docs/api/`, and writes `docs/index.html` in static mode, which is what github pages serves.

## team

built as a team project for samsung innovation campus, with [nitheesh](https://github.com/Nitheesh21) and [arnav vasisht sharma](https://github.com/ArnavVasishtSharma).
