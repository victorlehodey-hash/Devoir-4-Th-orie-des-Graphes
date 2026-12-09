import json
import math
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
HTML_DIR = ROOT_DIR / "html"

OSM_CACHE_IN = DATA_DIR / "osm_4vallees_cache.json"
GRAPH_JSON_IN = DATA_DIR / "graphe_4vallees.json"
HTML_OUT = HTML_DIR / "comparaison_avant_apres.html"


def haversine_m(p1, p2):
    R = 6371000.0
    lat1, lon1 = math.radians(p1[0]), math.radians(p1[1])
    lat2, lon2 = math.radians(p2[0]), math.radians(p2[1])
    a = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * R * math.asin(math.sqrt(min(1.0, a)))


def find_interesting_spots(raw_runs, raw_lifts, nodes, edges):
    """Détecte automatiquement de bons zooms pour illustrer chaque étape de modélisation."""
    hubs = [n for n in nodes if n["is_hub"] and n.get("scc", 1) == 1]
    juncs = [n for n in nodes if (not n["is_hub"]) and n.get("scc", 1) == 1]

    # 1. Meilleur exemple de fusion de hubs (< 135 m) : hub avec le plus de gares brutes
    raw_stations = []
    for lf in raw_lifts:
        if lf.get("t") == "Tapis roulant":
            continue
        raw_stations.append({"lat": lf["p"][0][0], "lon": lf["p"][0][1], "label": f"Bas {lf['n']}"})
        raw_stations.append({"lat": lf["p"][-1][0], "lon": lf["p"][-1][1], "label": f"Haut {lf['n']}"})

    hub_counts = []
    for h in hubs:
        cnt = sum(1 for st in raw_stations if haversine_m((h["lat"], h["lon"]), (st["lat"], st["lon"])) < 135)
        hub_counts.append((cnt, h))
    hub_counts.sort(key=lambda x: -x[0])
    best_hub = hub_counts[0][1] if hub_counts else hubs[0]

    # 2. Meilleur exemple de fusion de jonction inter-pistes (< 45 m)
    raw_ends = []
    for r in raw_runs:
        raw_ends.append((r["p"][0][0], r["p"][0][1], r["n"]))
        raw_ends.append((r["p"][-1][0], r["p"][-1][1], r["n"]))

    junc_scores = []
    for j in juncs:
        near = [
            pt for pt in raw_ends
            if 2.0 < haversine_m((j["lat"], j["lon"]), (pt[0], pt[1])) < 45.0
        ]
        distinct_names = len({pt[2] for pt in near})
        junc_scores.append((len(near), distinct_names, j))
    junc_scores.sort(key=lambda x: (-x[0], -x[1]))
    best_junc = junc_scores[0][2] if junc_scores else (juncs[0] if juncs else best_hub)

    # 3. Meilleur exemple de découpage au passage (< 30 m d'un hub)
    best_cut = None
    for r in raw_runs:
        pts = r["p"]
        if len(pts) < 3:
            continue
        for h in hubs:
            hpt = (h["lat"], h["lon"])
            if haversine_m(pts[0], hpt) < 135 or haversine_m(pts[-1], hpt) < 135:
                continue
            for pt in pts[1:-1]:
                if haversine_m(pt, hpt) <= 30.0:
                    best_cut = {"name": f"Découpage <30m ({h['label']})", "lat": h["lat"], "lon": h["lon"], "zoom": 17}
                    break
            if best_cut:
                break
        if best_cut:
            break

    spots = [
        {"name": f"Hub fusionné ({best_hub['label']})", "lat": best_hub["lat"], "lon": best_hub["lon"], "zoom": 17},
        {"name": "Les Ruinettes (Hub)", "lat": 46.0968, "lon": 7.2587, "zoom": 17},
        {"name": f"Jonction pistes ({best_junc['label']})", "lat": best_junc["lat"], "lon": best_junc["lon"], "zoom": 18},
    ]
    if best_cut:
        spots.append(best_cut)
    spots.extend([
        {"name": "L'Eteygeon (Variantes)", "lat": 46.1335, "lon": 7.3815, "zoom": 15},
        {"name": "Jean Blanc (Variantes)", "lat": 46.1430, "lon": 7.3260, "zoom": 16},
        {"name": "Col des Gentianes", "lat": 46.0855, "lon": 7.3025, "zoom": 16},
    ])
    return spots


def export_avant_apres():
    osm = json.loads(OSM_CACHE_IN.read_text(encoding="utf-8"))
    graph = json.loads(GRAPH_JSON_IN.read_text(encoding="utf-8"))

    raw_runs = osm["runs"]
    raw_lifts = [lf for lf in osm["lifts"] if lf.get("t") != "Tapis roulant"]

    # Objets AVANT (bruts OSM)
    before_runs = [
        {"n": r["n"], "c": r["c"], "l": r.get("l", 0), "p": r["p"]}
        for r in raw_runs
    ]
    before_lifts = [
        {"n": lf["n"], "t": lf["t"], "p": lf["p"]}
        for lf in raw_lifts
    ]
    before_stations = []
    for lf in raw_lifts:
        before_stations.append({"lat": lf["p"][0][0], "lon": lf["p"][0][1], "label": f"Bas {lf['n']} ({lf['t']})"})
        before_stations.append({"lat": lf["p"][-1][0], "lon": lf["p"][-1][1], "label": f"Haut {lf['n']} ({lf['t']})"})

    before_piste_ends = []
    for r in raw_runs:
        before_piste_ends.append({"lat": r["p"][0][0], "lon": r["p"][0][1], "label": f"Début {r['n']} ({r['c']})"})
        before_piste_ends.append({"lat": r["p"][-1][0], "lon": r["p"][-1][1], "label": f"Fin {r['n']} ({r['c']})"})

    # Objets APRÈS (graphe final)
    after_nodes = [
        {
            "id": n["id"], "lat": n["lat"], "lon": n["lon"],
            "label": n["label"], "is_hub": n["is_hub"], "scc": n.get("scc", 1),
        }
        for n in graph["nodes"]
    ]
    after_edges = [
        {
            "kind": e["kind"], "name": e["name"], "cat": e["cat"],
            "required": e.get("required", False), "p": e["p"],
        }
        for e in graph["edges"]
        if e["kind"] != "lift_down"
    ]

    spots = find_interesting_spots(raw_runs, raw_lifts, graph["nodes"], graph["edges"])

    payload = {
        "before_runs": before_runs,
        "before_lifts": before_lifts,
        "before_stations": before_stations,
        "before_piste_ends": before_piste_ends,
        "after_nodes": after_nodes,
        "after_edges": after_edges,
        "spots": spots,
    }

    html = f"""<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>4 Vallées — Comparaison Avant / Après Modélisation</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" />
<style>
  html, body, #map {{ height: 100%; width: 100%; margin: 0; padding: 0; font-family: 'Segoe UI', system-ui, sans-serif; }}
  #map {{ background: #f4f4f2; }}
  .panel {{
    position: absolute; top: 12px; right: 12px; z-index: 1000;
    background: rgba(255,255,255,0.96); padding: 12px 14px; border-radius: 10px;
    box-shadow: 0 4px 16px rgba(19,41,61,0.18); width: 275px; font-size: 12.5px; color: #13293D;
    border: 1px solid #cbd5e1;
  }}
  .panel h3 {{ margin: 0 0 8px 0; font-size: 14px; color: #13293D; border-bottom: 2px solid #E4572E; padding-bottom: 4px; }}
  .mode-btns {{ display: flex; gap: 5px; margin-bottom: 10px; }}
  .mode-btn {{
    flex: 1; padding: 6px 4px; border: 1px solid #cbd5e1; border-radius: 6px;
    background: #eef3f7; color: #13293D; font-weight: 600; cursor: pointer; font-size: 11.5px;
  }}
  .mode-btn.active {{ background: #E4572E; color: #fff; border-color: #E4572E; }}
  .sec-title {{ font-weight: 700; font-size: 11px; text-transform: uppercase; color: #475569; margin: 8px 0 4px 0; }}
  label.chk {{ display: flex; align-items: center; gap: 6px; margin: 3px 0; cursor: pointer; }}
  .spots {{ display: flex; flex-wrap: wrap; gap: 4px; margin-top: 4px; }}
  .spot-btn {{
    padding: 4px 7px; border: 1px solid #cbd5e1; border-radius: 5px; background: #fff;
    color: #13293D; font-size: 11px; cursor: pointer;
  }}
  .spot-btn:hover {{ background: #eef3f7; border-color: #13293D; }}
  .legend-dot {{ display: inline-block; width: 10px; height: 10px; border-radius: 50%; flex-shrink: 0; }}
  .hide-btn {{
    position: absolute; top: 12px; left: 54px; z-index: 1000;
    background: rgba(255,255,255,0.92); border: 1px solid #cbd5e1; border-radius: 6px;
    padding: 5px 10px; font-size: 12px; font-weight: 600; color: #13293D; cursor: pointer;
    box-shadow: 0 2px 8px rgba(0,0,0,0.12);
  }}
</style>
</head>
<body>
<div id="map"></div>
<button class="hide-btn" id="togglePanelBtn">Masquer le panneau (pour capture)</button>

<div class="panel" id="panel">
  <h3>Avant / Après Modélisation</h3>

  <div class="mode-btns">
    <button class="mode-btn active" id="btnBefore">AVANT (Brut)</button>
    <button class="mode-btn" id="btnAfter">APRÈS (Graphe)</button>
    <button class="mode-btn" id="btnBoth">SUPERPOSÉ</button>
  </div>

  <div class="sec-title">Couches AVANT (OSM brut)</div>
  <label class="chk"><input type="checkbox" id="chkBeforeRuns" checked /> Pistes brutes OSM (non fusionnées)</label>
  <label class="chk"><input type="checkbox" id="chkBeforeLifts" checked /> Remontées brutes OSM</label>
  <label class="chk"><input type="checkbox" id="chkBeforeStations" checked /> <span class="legend-dot" style="background:#dc2626;border:1.5px solid #fff;"></span> Gares brutes (avant fusion 135 m)</label>
  <label class="chk"><input type="checkbox" id="chkBeforeEnds" checked /> <span class="legend-dot" style="background:#f59e0b;border:1px solid #78350f;"></span> Extrémités pistes brutes (avant 45 m)</label>

  <div class="sec-title">Couches APRÈS (Graphe final)</div>
  <label class="chk"><input type="checkbox" id="chkAfterRuns" /> Pistes finales (simplifiées)</label>
  <label class="chk"><input type="checkbox" id="chkAfterLifts" /> Remontées & navettes finales</label>
  <label class="chk"><input type="checkbox" id="chkAfterHubs" /> <span class="legend-dot" style="background:#fff;border:2px solid #13293D;"></span> Hubs barycentres (89)</label>
  <label class="chk"><input type="checkbox" id="chkAfterJuncs" /> <span class="legend-dot" style="background:#13293D;"></span> Jonctions finales</label>

  <div class="sec-title">Rayons de fusion (aides visuelles)</div>
  <label class="chk"><input type="checkbox" id="chkRad135" /> Cercles 135 m (fusion hubs)</label>
  <label class="chk"><input type="checkbox" id="chkRad45" /> Cercles 45 m (fusion jonctions)</label>
  <label class="chk"><input type="checkbox" id="chkRad30" /> Cercles 30 m (découpage au passage)</label>

  <div class="sec-title">Zooms rapides (exemples slides)</div>
  <div class="spots" id="spotsBox"></div>
</div>

<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<script>
const DATA = {json.dumps(payload, ensure_ascii=False)};

const map = L.map('map', {{ center: [46.0968, 7.2587], zoom: 16, maxZoom: 19 }});
L.tileLayer('https://wmts.geo.admin.ch/1.0.0/ch.swisstopo.pixelkarte-grau/default/current/3857/{{z}}/{{x}}/{{y}}.jpeg', {{
  attribution: '&copy; swisstopo | OpenStreetMap',
  maxZoom: 19,
  maxNativeZoom: 18,
  opacity: 0.35
}}).addTo(map);
L.control.scale({{ imperial: false, position: 'bottomleft' }}).addTo(map);

const PISTE_COLS = {{
  blue: '#1f5fd6', novice: '#22c55e', red: '#dc2626',
  black: '#111827', freeride: '#d97706', unknown: '#64748b'
}};

const layers = {{
  beforeRuns: L.layerGroup(),
  beforeLifts: L.layerGroup(),
  beforeStations: L.layerGroup(),
  beforeEnds: L.layerGroup(),
  afterRuns: L.layerGroup(),
  afterLifts: L.layerGroup(),
  afterHubs: L.layerGroup(),
  afterJuncs: L.layerGroup(),
  rad135: L.layerGroup(),
  rad45: L.layerGroup(),
  rad30: L.layerGroup(),
}};

// --- AVANT ---
DATA.before_runs.forEach(r => {{
  L.polyline(r.p, {{
    color: PISTE_COLS[r.c] || '#64748b',
    weight: 2.6,
    opacity: 0.9
  }}).bindTooltip(`<b>[BRUT] ${{r.n}}</b> (${{r.c}}, ${{r.l}} m)`).addTo(layers.beforeRuns);
}});

DATA.before_lifts.forEach(lf => {{
  L.polyline(lf.p, {{
    color: '#334155',
    weight: 2.2,
    dashArray: '6,5',
    opacity: 0.85
  }}).bindTooltip(`<b>[BRUT] ${{lf.n}}</b> (${{lf.t}})`).addTo(layers.beforeLifts);
}});

DATA.before_stations.forEach(st => {{
  L.circleMarker([st.lat, st.lon], {{
    radius: 5.5,
    fillColor: '#dc2626',
    color: '#ffffff',
    weight: 1.8,
    fillOpacity: 0.95
  }}).bindTooltip(`Gare brute : ${{st.label}}`).addTo(layers.beforeStations);
}});

DATA.before_piste_ends.forEach(pt => {{
  L.circleMarker([pt.lat, pt.lon], {{
    radius: 3.6,
    fillColor: '#f59e0b',
    color: '#78350f',
    weight: 1.2,
    fillOpacity: 0.9
  }}).bindTooltip(`Extrémité brute : ${{pt.label}}`).addTo(layers.beforeEnds);
}});

// --- APRÈS ---
DATA.after_edges.forEach(e => {{
  if (e.kind === 'piste') {{
    L.polyline(e.p, {{
      color: PISTE_COLS[e.cat] || '#64748b',
      weight: e.required ? 3.2 : 1.7,
      opacity: e.required ? 0.95 : 0.65
    }}).bindTooltip(`<b>[FINAL] ${{e.name}}</b> (${{e.cat}})`).addTo(layers.afterRuns);
  }} else if (e.kind === 'lift') {{
    L.polyline(e.p, {{
      color: '#0f172a',
      weight: 2.4,
      dashArray: '6,4',
      opacity: 0.9
    }}).bindTooltip(`<b>[FINAL] ${{e.name}}</b> (${{e.cat}})`).addTo(layers.afterLifts);
  }} else if (e.kind === 'link') {{
    L.polyline(e.p, {{
      color: '#7e22ce',
      weight: 3.2,
      dashArray: '4,4',
      opacity: 0.95
    }}).bindTooltip(`<b>[LIAISON] ${{e.name}}</b>`).addTo(layers.afterLifts);
  }}
}});

DATA.after_nodes.forEach(n => {{
  if (n.is_hub) {{
    L.circleMarker([n.lat, n.lon], {{
      radius: 7.5,
      fillColor: '#ffffff',
      color: n.scc === 1 ? '#13293D' : '#dc2626',
      weight: 2.6,
      fillOpacity: 1.0
    }}).bindTooltip(`<b>Hub #${{n.id}}</b> : ${{n.label}}`).addTo(layers.afterHubs);

    L.circle([n.lat, n.lon], {{
      radius: 135,
      color: '#E4572E',
      weight: 1.4,
      dashArray: '5,5',
      fillColor: '#E4572E',
      fillOpacity: 0.08,
      interactive: false
    }}).addTo(layers.rad135);

    L.circle([n.lat, n.lon], {{
      radius: 30,
      color: '#2563eb',
      weight: 1.4,
      dashArray: '3,3',
      fillColor: '#2563eb',
      fillOpacity: 0.12,
      interactive: false
    }}).addTo(layers.rad30);
  }} else {{
    L.circleMarker([n.lat, n.lon], {{
      radius: 4.5,
      fillColor: n.scc === 1 ? '#13293D' : '#dc2626',
      color: '#ffffff',
      weight: 1.4,
      fillOpacity: 0.95
    }}).bindTooltip(`<b>Jonction #${{n.id}}</b> : ${{n.label}}`).addTo(layers.afterJuncs);

    L.circle([n.lat, n.lon], {{
      radius: 45,
      color: '#0d9488',
      weight: 1.2,
      dashArray: '4,4',
      fillColor: '#0d9488',
      fillOpacity: 0.10,
      interactive: false
    }}).addTo(layers.rad45);
  }}
}});

const chkMap = [
  ['chkBeforeRuns', 'beforeRuns'],
  ['chkBeforeLifts', 'beforeLifts'],
  ['chkBeforeStations', 'beforeStations'],
  ['chkBeforeEnds', 'beforeEnds'],
  ['chkAfterRuns', 'afterRuns'],
  ['chkAfterLifts', 'afterLifts'],
  ['chkAfterHubs', 'afterHubs'],
  ['chkAfterJuncs', 'afterJuncs'],
  ['chkRad135', 'rad135'],
  ['chkRad45', 'rad45'],
  ['chkRad30', 'rad30'],
];

function syncLayers() {{
  chkMap.forEach(([id, key]) => {{
    const el = document.getElementById(id);
    if (el.checked) {{
      if (!map.hasLayer(layers[key])) layers[key].addTo(map);
    }} else {{
      if (map.hasLayer(layers[key])) map.removeLayer(layers[key]);
    }}
  }});
}}

chkMap.forEach(([id]) => document.getElementById(id).addEventListener('change', syncLayers));

function setMode(mode) {{
  ['btnBefore', 'btnAfter', 'btnBoth'].forEach(b => document.getElementById(b).classList.remove('active'));
  const showBefore = (mode === 'before' || mode === 'both');
  const showAfter = (mode === 'after' || mode === 'both');
  document.getElementById(mode === 'before' ? 'btnBefore' : (mode === 'after' ? 'btnAfter' : 'btnBoth')).classList.add('active');

  ['chkBeforeRuns', 'chkBeforeLifts', 'chkBeforeStations', 'chkBeforeEnds'].forEach(id => document.getElementById(id).checked = showBefore);
  ['chkAfterRuns', 'chkAfterLifts', 'chkAfterHubs', 'chkAfterJuncs'].forEach(id => document.getElementById(id).checked = showAfter);
  syncLayers();
}}

document.getElementById('btnBefore').addEventListener('click', () => setMode('before'));
document.getElementById('btnAfter').addEventListener('click', () => setMode('after'));
document.getElementById('btnBoth').addEventListener('click', () => setMode('both'));

// Masquer le panneau pour des captures propres
const panelEl = document.getElementById('panel');
const toggleBtn = document.getElementById('togglePanelBtn');
toggleBtn.addEventListener('click', () => {{
  const hidden = panelEl.style.display === 'none';
  panelEl.style.display = hidden ? 'block' : 'none';
  toggleBtn.textContent = hidden ? 'Masquer le panneau (pour capture)' : 'Afficher le panneau';
}});

// Boutons de zooms rapides
const spotsBox = document.getElementById('spotsBox');
DATA.spots.forEach(sp => {{
  const b = document.createElement('button');
  b.className = 'spot-btn';
  b.textContent = sp.name;
  b.addEventListener('click', () => map.setView([sp.lat, sp.lon], sp.zoom));
  spotsBox.appendChild(b);
}});

setMode('before');
</script>
</body>
</html>
"""

    HTML_DIR.mkdir(parents=True, exist_ok=True)
    HTML_OUT.write_text(html, encoding="utf-8")
    print(f"Carte comparative générée : {HTML_OUT}")
    print("Spots détectés automatiquement :")
    for sp in spots:
        print(f"  - {sp['name']} ({sp['lat']:.4f}, {sp['lon']:.4f})")


if __name__ == "__main__":
    export_avant_apres()