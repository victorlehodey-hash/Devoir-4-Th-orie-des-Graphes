import json


def _fmt_delta(diff_min):
    sign = "+" if diff_min >= 0 else "-"
    total = int(round(abs(diff_min)))
    return f"{sign}{total // 60} h {total % 60:02d}"


def export_html_graph(data, out_path):
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    html_tpl = """<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Graphe orienté – 4 Vallées</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<style>
body{margin:0;font:15px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif;color:#0e1b2c;background:#f7f9fb}
.wrap{max-width:1200px;margin:0 auto;padding:18px 14px}
h2{margin:0 0 10px;font-size:24px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:10px;margin-bottom:12px}
.kpi{background:#fff;border:1px solid #dce3ec;border-radius:12px;padding:10px 14px}
.kpi .lbl{font-size:11.5px;color:#526277;text-transform:uppercase;letter-spacing:.03em}
.kpi .val{font-size:19px;font-weight:700;margin-top:2px}
.kpi .sub{font-size:12px;color:#64748b;margin-top:2px}
.bar{display:flex;flex-wrap:wrap;gap:10px 14px;align-items:center;margin:10px 0 12px}
.bar label{display:inline-flex;align-items:center;gap:6px;background:#fff;border:1px solid #dce3ec;padding:6px 12px;border-radius:999px;cursor:pointer;font-weight:600;font-size:14px}
#map{height:680px;border-radius:16px;border:1px solid #dce3ec}
#info{margin-top:8px;min-height:24px;font-weight:600}
.arrow-icon{pointer-events:none}
</style>
</head>
<body>
<div class="wrap">
  <h2>Graphe orienté des 4 Vallées (barycentres, 3D &amp; sens)</h2>
  <div class="kpis" id="kpis"></div>
  <div class="bar">
    <label><input type="checkbox" id="chkNodes" checked> Nœuds</label>
    <label><input type="checkbox" id="chkArrows" checked> Sens (flèches)</label>
    <label><input type="checkbox" id="chkOpt" checked> Jonctions optionnelles</label>
    <label><input type="checkbox" id="chkOnlyScc1"> Uniquement SCC 1</label>
  </div>
  <div id="map"></div>
  <div id="info">Survolez un arc ou un nœud pour voir ses détails (longueur 3D, dénivelé, temps).</div>
</div>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<script>
const HEAT = ['#e5e7eb','#84b9f3','#338ced','#1b64be','#0e3d7e'];
const DATA = __PAYLOAD__;
const NODE_BY_ID = Object.fromEntries(DATA.nodes.map(n => [n.id, n]));
const COLS = {blue:'#1f5fd6', novice:'#22c55e', red:'#dc2626', black:'#111827', freeride:'#eab308', unknown:'#64748b'};

const gris = L.tileLayer('https://wmts.geo.admin.ch/1.0.0/ch.swisstopo.pixelkarte-grau/default/current/3857/{z}/{x}/{y}.jpeg',{maxZoom:17,attribution:'© swisstopo'});
const couleur = L.tileLayer('https://wmts.geo.admin.ch/1.0.0/ch.swisstopo.pixelkarte-farbe/default/current/3857/{z}/{x}/{y}.jpeg',{maxZoom:17,attribution:'© swisstopo'});
const map = L.map('map',{layers:[gris],preferCanvas:true});
L.control.layers({'Swisstopo gris':gris,'Swisstopo couleur':couleur},null,{collapsed:true}).addTo(map);
L.control.scale({imperial:false}).addTo(map);

const info = document.getElementById('info');
const kpis = document.getElementById('kpis');
const layerEdges = L.layerGroup().addTo(map);
const layerArrows = L.layerGroup().addTo(map);
const layerNodes = L.layerGroup().addTo(map);

function arrowAtMidpoint(pts, color) {
  const mid = Math.floor((pts.length - 1) / 2);
  const a = pts[mid], b = pts[mid + 1];
  const lat = (a[0] + b[0]) / 2, lon = (a[1] + b[1]) / 2;
  const dy = (b[0] - a[0]), dx = (b[1] - a[1]) * Math.cos(lat * Math.PI / 180);
  const angle = Math.atan2(dx, dy) * 180 / Math.PI;
  const svg = `<svg width="13" height="13" viewBox="-7 -7 14 14" style="transform:rotate(${angle.toFixed(1)}deg)"><polygon points="0,-6 4.5,5 0,2.5 -4.5,5" fill="${color}" stroke="#fff" stroke-width="0.9"/></svg>`;
  return L.marker([lat, lon], {icon: L.divIcon({className:'arrow-icon',html:svg,iconSize:[13,13],iconAnchor:[6.5,6.5]}), interactive:false});
}

function render() {
  layerEdges.clearLayers(); layerArrows.clearLayers(); layerNodes.clearLayers();
  const showNodes = document.getElementById('chkNodes').checked;
  const showArrows = document.getElementById('chkArrows').checked;
  const showOpt = document.getElementById('chkOpt').checked;
  const onlyScc1 = document.getElementById('chkOnlyScc1').checked;

  let m3dPistes = 0, m2dPistes = 0, m3dReq = 0, m3dOpt = 0;
  let mLifts = 0, nLifts = 0, nSegs = 0;
  const pisteIds = new Set();

  DATA.edges.forEach(e => {
    if (e.kind === 'lift_down') return;
    const nu = NODE_BY_ID[e.u], nv = NODE_BY_ID[e.v];
    if (!nu || !nv) return;
    if (onlyScc1 && (nu.scc !== 1 || nv.scc !== 1)) return;
    if (e.kind === 'piste' && !e.required && !showOpt) return;

    if (e.kind === 'piste') {
      const l3d = e.length_3d_m ?? e.length_m;
      m3dPistes += l3d;
      m2dPistes += e.length_m;
      if (e.required) m3dReq += l3d; else m3dOpt += l3d;
      pisteIds.add(e.piste_id || e.name);
      nSegs++;
    } else if (e.kind === 'lift') {
      mLifts += e.length_m;
      nLifts++;
    }

    const color = e.kind === 'piste' ? (COLS[e.cat] || '#64748b') : (e.kind === 'link' ? '#9333ea' : '#0f172a');
    const dash = e.kind === 'piste' ? (e.required ? null : '4 5') : '6 6';
    const weight = e.kind === 'piste' ? (e.required ? 3.2 : 2) : 2.5;
    const line = L.polyline(e.p, {color, weight, dashArray: dash, opacity: 0.9}).addTo(layerEdges);
    const dropTxt = (e.elev_drop_m !== null && e.elev_drop_m !== undefined) ? ` · Δz ${e.elev_drop_m} m` : '';
    line.bindTooltip(`<b>${e.name}</b> (${e.cat})<br>${e.length_3d_m} m (3D)${dropTxt} · ${e.weight} min · ${e.required ? 'Obligatoire' : 'Optionnel'}`, {sticky:true});
    line.on('mouseover', () => info.textContent = `${e.name} (${e.u} → ${e.v}) : ${e.length_3d_m} m${dropTxt} · ${e.weight} min`);
    if (showArrows) arrowAtMidpoint(e.p, color).addTo(layerArrows);
  });

  let nNodesVis = 0;
  DATA.nodes.forEach(n => {
    if (onlyScc1 && n.scc !== 1) return;
    nNodesVis++;
    if (!showNodes) return;
    const isStart = n.id === DATA.start_node;
    const m = L.circleMarker([n.lat, n.lon], {
      radius: isStart ? 8 : (n.is_hub ? 5.5 : 3.5),
      color: '#0e1b2c',
      weight: isStart ? 2.5 : 1.4,
      fillColor: isStart ? '#ff7a1a' : (n.scc === 1 ? '#ffffff' : '#ef4444'),
      fillOpacity: 1
    }).addTo(layerNodes);
    m.bindTooltip(`<b>Nœud ${n.id} : ${n.label}</b><br>SCC ${n.scc} · in:${n.in_deg} / out:${n.out_deg}${n.is_hub ? ' · Hub' : ''}`);
  });

  kpis.innerHTML = `
    <div class="kpi">
      <div class="lbl">Longueur pistes affichées (3D)</div>
      <div class="val">${(m3dPistes / 1000).toFixed(1)} km</div>
      <div class="sub">2D : ${(m2dPistes / 1000).toFixed(1)} km</div>
    </div>
    <div class="kpi">
      <div class="lbl">Obligatoires / Optionnelles</div>
      <div class="val">${(m3dReq / 1000).toFixed(1)} / ${(m3dOpt / 1000).toFixed(1)} km</div>
      <div class="sub">${pisteIds.size} pistes uniques (${nSegs} arcs)</div>
    </div>
    <div class="kpi">
      <div class="lbl">Remontées mécaniques</div>
      <div class="val">${(mLifts / 1000).toFixed(1)} km</div>
      <div class="sub">${nLifts} installations</div>
    </div>
    <div class="kpi">
      <div class="lbl">Nœuds du graphe</div>
      <div class="val">${nNodesVis} nœuds</div>
      <div class="sub">${onlyScc1 ? 'Composante SCC 1' : 'Graphe complet'}</div>
    </div>
  `;
}

['chkNodes','chkArrows','chkOpt','chkOnlyScc1'].forEach(id => document.getElementById(id).addEventListener('change', render));
render();

const bounds = L.latLngBounds(DATA.nodes.map(n => [n.lat, n.lon]));
map.fitBounds(bounds, {padding: [20, 20]});
map.setMinZoom(map.getZoom());
const zone = bounds.pad(0.08);
map.setMaxBounds(zone);
map.options.maxBoundsViscosity = 1;
gris.options.bounds = zone;
couleur.options.bounds = zone;
</script>
</body>
</html>"""
    out_path.write_text(html_tpl.replace("__PAYLOAD__", payload), encoding="utf-8")


def build_grouped_edges(data, edge_passages, active_node_ids, wait_min, speed_factor=1.0):
    node_by_id = {n["id"]: n for n in data["nodes"]}
    active_set = set(active_node_ids)
    grouped = []
    lifts_by_key = {}

    for e in data["edges"]:
        if e["u"] not in active_set or e["v"] not in active_set:
            continue
        if e["u"] not in node_by_id or e["v"] not in node_by_id:
            continue

        cnt = edge_passages.get(str(e["eid"]), 0)
        if e["kind"] in ("lift", "lift_down"):
            base_name = e["name"].removesuffix(" (descente)")
            key = (base_name, e["cat"], min(e["u"], e["v"]), max(e["u"], e["v"]))
            ride = e.get("ride_min", max(0.0, e["weight"] - data["params"].get("wait_lift_min", 3.0)))
            w_eff = round(ride + wait_min, 2)
            if key not in lifts_by_key:
                lifts_by_key[key] = {
                    "u": e["u"], "v": e["v"], "kind": "lift",
                    "name": base_name, "cat": e["cat"],
                    "length_m": e["length_m"], "length_3d_m": e.get("length_3d_m", e["length_m"]),
                    "elev_drop_m": e.get("elev_drop_m"),
                    "weight": w_eff, "p": e["p"],
                    "passages_up": 0, "passages_down": 0, "has_down": False,
                }
            if e["kind"] == "lift":
                lifts_by_key[key]["passages_up"] += cnt
                lifts_by_key[key]["p"] = e["p"]
            else:
                lifts_by_key[key]["passages_down"] += cnt
                lifts_by_key[key]["has_down"] = True
        else:
            w_eff = round(e["weight"] / speed_factor, 2) if e["kind"] == "piste" else e["weight"]
            grouped.append({
                "u": e["u"], "v": e["v"], "kind": e["kind"],
                "name": e["name"], "cat": e["cat"],
                "length_m": e["length_m"], "length_3d_m": e.get("length_3d_m", e["length_m"]),
                "elev_drop_m": e.get("elev_drop_m"),
                "weight": w_eff, "p": e["p"],
                "passages": cnt,
            })

    for lf in lifts_by_key.values():
        lf["passages"] = lf["passages_up"] + lf["passages_down"]
        grouped.append(lf)

    return grouped


def export_html_solution(data, results, robustness_rows, out_path):
    node_by_id = {n["id"]: n for n in data["nodes"]}
    scenarios_payload = {}
    summary_rows = []
    ref_T = results[0]["T_star_min"]

    for res in results:
        sid = res["id"]
        nodes_sc = [node_by_id[nid] for nid in res["scc1_nodes"] if nid in node_by_id]
        edges_sc = build_grouped_edges(
            data,
            res["edge_passages"],
            res["scc1_nodes"],
            res["params"]["wait_lift_min"],
            res["params"].get("speed_factor", 1.0),
        )
        diff = res["T_star_min"] - ref_T
        pct = (diff / ref_T * 100.0) if ref_T > 0 else 0.0
        scenarios_payload[sid] = {
            "id": sid,
            "group": res["group"],
            "label": res["label"],
            "start_node": res["start_node"],
            "start_label": res["start_label"],
            "T_star": res["T_star_fmt"],
            "T_req": res["T_req_fmt"],
            "T_extra": res["T_extra_fmt"],
            "ratio": res["ratio"],
            "n_pistes_req": res["n_pistes_req"],
            "km_req": res["km_req"],
            "km_total_ski": res["km_total_ski"],
            "total_lifts_taken": res["total_lifts_taken"],
            "n_steps": res["n_steps"],
            "has_bruson": res["has_bruson"],
            "has_savoleyres": res["has_savoleyres"],
            "nodes": nodes_sc,
            "edges": edges_sc,
        }
        summary_rows.append({
            "id": sid,
            "group": res["group"],
            "label": res["label"],
            "T_req": res["T_req_fmt"],
            "T_extra": res["T_extra_fmt"],
            "T_star": res["T_star_fmt"],
            "delta": "Référence" if sid == results[0]["id"] else f"{_fmt_delta(diff)} ({pct:+.1f}%)",
            "ratio": res["ratio"],
            "n_pistes_req": res["n_pistes_req"],
            "km_req": res["km_req"],
            "total_lifts_taken": res["total_lifts_taken"],
        })

    payload = json.dumps(
        {
            "default_id": results[0]["id"],
            "summary": summary_rows,
            "robustness": robustness_rows,
            "scenarios": scenarios_payload,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )

    html_tpl = """<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Parcours optimal – 4 Vallées (Comparateur &amp; Robustesse)</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<style>
body{margin:0;font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif;color:#0e1b2c;background:#f7f9fb}
.wrap{max-width:1260px;margin:0 auto;padding:18px 14px 36px}
h2{margin:0 0 12px;font-size:24px}
h3{margin:24px 0 8px;font-size:18px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(165px,1fr));gap:10px;margin-bottom:14px}
.kpi{background:#fff;border:1px solid #dce3ec;border-radius:12px;padding:10px 14px}
.kpi .lbl{font-size:11.5px;color:#526277;text-transform:uppercase;letter-spacing:.03em}
.kpi .val{font-size:19px;font-weight:700;margin-top:2px}
.bar{display:flex;flex-wrap:wrap;gap:10px 12px;align-items:center;margin:10px 0 12px}
.bar label,.bar select{background:#fff;border:1px solid #dce3ec;padding:7px 12px;border-radius:999px;font-weight:600;font-size:13.5px;color:#0e1b2c}
.bar label{display:inline-flex;align-items:center;gap:6px;cursor:pointer}
.leg{display:flex;flex-wrap:wrap;gap:14px;font-size:13px;margin-bottom:10px}
.leg i{display:inline-block;width:22px;height:0;border-top:4px solid;vertical-align:middle;margin-right:5px}
#map{height:600px;border-radius:16px;border:1px solid #dce3ec}
#info{margin-top:8px;min-height:22px;font-weight:600}
table{width:100%;border-collapse:collapse;background:#fff;border:1px solid #dce3ec;border-radius:12px;overflow:hidden;margin-top:10px;font-size:13.5px}
th,td{padding:8px 10px;border-bottom:1px solid #e7edf4;text-align:left}
th{background:#f1f5f9;font-weight:700}
tr.sc-row{cursor:pointer}
tr.sc-row:hover{background:#f8fafc}
tr.sc-row.active{background:#e8f0fe;font-weight:600}
.badge{display:inline-block;padding:2px 8px;border-radius:999px;font-size:11.5px;font-weight:700}
.b-Métier{background:#dbeafe;color:#1e40af}
.b-Skieur{background:#fef3c7;color:#92400e}
.b-Seuil{background:#f3e8ff;color:#6b21a8}
.arrow-icon{pointer-events:none}
</style>
</head>
<body>
<div class="wrap">
  <h2 id="title">Parcours optimal des 4 Vallées</h2>
  <div class="kpis" id="kpis"></div>

  <div class="bar">
    <select id="selScenario"></select>
    <label><input type="checkbox" id="chkNodes" checked> Nœuds</label>
    <label><input type="checkbox" id="chkArrows" checked> Sens (flèches)</label>
    <label><input type="checkbox" id="chkUnused"> Arcs non utilisés (0 ×)</label>
  </div>

  <div class="leg">
    <span><i style="border-color:#e5e7eb"></i>Arc non emprunté (0)</span>
    <span><i style="border-color:#84b9f3"></i>1 passage</span>
    <span><i style="border-color:#338ced"></i>2 passages</span>
    <span><i style="border-color:#1b64be"></i>3 passages</span>
    <span><i style="border-color:#0e3d7e"></i>4 passages et +</span>
  </div>

  <div id="map"></div>
  <div id="info">Survolez un arc ou un nœud pour voir le détail des passages.</div>

  <h3>1. Comparaison des scénarios (cliquer une ligne pour afficher sur la carte)</h3>
  <table>
    <thead>
      <tr>
        <th>Catégorie</th>
        <th>Scénario</th>
        <th>Pistes req.</th>
        <th>Km (3D)</th>
        <th>Ski req.</th>
        <th>Surcoût</th>
        <th>Total T*</th>
        <th>Écart vs réf.</th>
        <th>Ratio</th>
        <th>Remontées</th>
      </tr>
    </thead>
    <tbody id="tblBody"></tbody>
  </table>

  <div id="robSection" style="display:none">
    <h3>2. Tests de robustesse topologique &amp; modèle 2D vs 3D</h3>
    <table>
      <thead>
        <tr>
          <th>Configuration du graphe</th>
          <th>Nœuds SCC 1</th>
          <th>Pistes req.</th>
          <th>Km req.</th>
          <th>Ski req.</th>
          <th>Total T*</th>
          <th>Écart vs réf.</th>
          <th>Ratio</th>
          <th>Remontées</th>
        </tr>
      </thead>
      <tbody id="robBody"></tbody>
    </table>
  </div>
</div>

<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<script>
const APP = __PAYLOAD__;
const HEAT = ['#cbd5e1','#1f5fd6','#f2b705','#ff7a1a','#c2185b'];
const hcol = p => HEAT[Math.min(p, 4)];

const gris = L.tileLayer('https://wmts.geo.admin.ch/1.0.0/ch.swisstopo.pixelkarte-grau/default/current/3857/{z}/{x}/{y}.jpeg',{maxZoom:17,attribution:'© swisstopo'});
const couleur = L.tileLayer('https://wmts.geo.admin.ch/1.0.0/ch.swisstopo.pixelkarte-farbe/default/current/3857/{z}/{x}/{y}.jpeg',{maxZoom:17,attribution:'© swisstopo'});
const map = L.map('map',{layers:[gris],preferCanvas:true});
L.control.layers({'Swisstopo gris':gris,'Swisstopo couleur':couleur},null,{collapsed:true}).addTo(map);
L.control.scale({imperial:false}).addTo(map);

const info = document.getElementById('info');
const sel = document.getElementById('selScenario');
const tblBody = document.getElementById('tblBody');
const layerEdges = L.layerGroup().addTo(map);
const layerArrows = L.layerGroup().addTo(map);
const layerNodes = L.layerGroup().addTo(map);

let currentId = APP.default_id;

APP.summary.forEach(s => {
  const opt = document.createElement('option');
  opt.value = s.id; opt.textContent = `[${s.group}] ${s.label}`;
  sel.appendChild(opt);
});

if (APP.robustness && APP.robustness.length > 0) {
  document.getElementById('robSection').style.display = 'block';
  const robBody = document.getElementById('robBody');
  APP.robustness.forEach(r => {
    const tr = document.createElement('tr');
    tr.innerHTML = `<td>${r.label}</td><td>${r.n_nodes_scc1}</td><td>${r.n_pistes_req}</td><td>${r.km_req} km</td><td>${r.T_req}</td><td><b>${r.T_star}</b></td><td>${r.delta_fmt}</td><td>${r.ratio}×</td><td>${r.total_lifts_taken}</td>`;
    robBody.appendChild(tr);
  });
}

function arrowAtMidpoint(pts, color) {
  const mid = Math.floor((pts.length - 1) / 2);
  const a = pts[mid], b = pts[mid + 1];
  const lat = (a[0] + b[0]) / 2, lon = (a[1] + b[1]) / 2;
  const dy = (b[0] - a[0]), dx = (b[1] - a[1]) * Math.cos(lat * Math.PI / 180);
  const angle = Math.atan2(dx, dy) * 180 / Math.PI;
  const svg = `<svg width="14" height="14" viewBox="-7 -7 14 14" style="transform:rotate(${angle.toFixed(1)}deg)"><polygon points="0,-6 4.5,5 0,2.5 -4.5,5" fill="${color}" stroke="#fff" stroke-width="0.9"/></svg>`;
  return L.marker([lat, lon], {icon: L.divIcon({className:'arrow-icon',html:svg,iconSize:[14,14],iconAnchor:[7,7]}), interactive:false});
}

function renderTable() {
  tblBody.innerHTML = '';
  APP.summary.forEach(s => {
    const tr = document.createElement('tr');
    tr.className = 'sc-row' + (s.id === currentId ? ' active' : '');
    tr.innerHTML = `<td><span class="badge b-${s.group}">${s.group}</span></td><td>${s.label}</td><td>${s.n_pistes_req}</td><td>${s.km_req} km</td><td>${s.T_req}</td><td>${s.T_extra}</td><td><b>${s.T_star}</b></td><td>${s.delta}</td><td>${s.ratio}×</td><td>${s.total_lifts_taken}</td>`;
    tr.addEventListener('click', () => { currentId = s.id; sel.value = s.id; render(); });
    tblBody.appendChild(tr);
  });
}

function render() {
  const DATA = APP.scenarios[currentId];
  document.getElementById('title').textContent = `Parcours optimal – ${DATA.label}`;
  document.getElementById('kpis').innerHTML = `
    <div class="kpi"><div class="lbl">Temps total optimal T*</div><div class="val">${DATA.T_star}</div></div>
    <div class="kpi"><div class="lbl">Pistes obligatoires</div><div class="val">${DATA.T_req} (${DATA.n_pistes_req} pistes)</div></div>
    <div class="kpi"><div class="lbl">Surcoût remontées/transit</div><div class="val">${DATA.T_extra} (${DATA.ratio}×)</div></div>
    <div class="kpi"><div class="lbl">Distance skiée (3D)</div><div class="val">${DATA.km_total_ski} km (req: ${DATA.km_req})</div></div>
    <div class="kpi"><div class="lbl">Remontées empruntées</div><div class="val">${DATA.total_lifts_taken} trajets</div></div>
    <div class="kpi"><div class="lbl">Secteurs</div><div class="val">Bruson: ${DATA.has_bruson?'Oui':'Non'} · Savo: ${DATA.has_savoleyres?'Oui':'Non'}</div></div>
  `;
  renderTable();

  layerEdges.clearLayers(); layerArrows.clearLayers(); layerNodes.clearLayers();
  const showNodes = document.getElementById('chkNodes').checked;
  const showArrows = document.getElementById('chkArrows').checked;
  const showUnused = document.getElementById('chkUnused').checked;

  DATA.edges.forEach(e => {
    if (e.passages === 0 && !showUnused) return;
    const color = hcol(e.passages);
    const weight = e.passages === 0 ? 2 : Math.min(3 + e.passages * 1.4, 10);
    const dash = e.kind === 'piste' ? null : '6 6';
    const line = L.polyline(e.p, {color, weight, dashArray: dash, opacity: e.passages ? 0.92 : 0.45}).addTo(layerEdges);

    const dropTxt = (e.elev_drop_m !== null && e.elev_drop_m !== undefined) ? ` · Δz ${e.elev_drop_m} m` : '';
    const tip = (e.kind === 'lift' && (e.has_down || e.passages_down > 0))
      ? `<b>${e.name}</b> (${e.cat})<br>Montée : <b>${e.passages_up} ×</b> · Descente : <b>${e.passages_down} ×</b><br>Total : <b>${e.passages} ×</b> · ${e.length_m} m · ${e.weight} min`
      : `<b>${e.name}</b> (${e.cat})<br>Passages dans T* : <b>${e.passages} ×</b> · ${e.length_3d_m} m${dropTxt} · ${e.weight} min`;
    line.bindTooltip(tip, {sticky:true});
    line.on('mouseover', () => info.textContent = `${e.name} (${e.cat}) : ${e.passages} passage(s) · ${e.length_3d_m} m${dropTxt} · ${e.weight} min`);
    if (showArrows && e.passages > 0) arrowAtMidpoint(e.p, color).addTo(layerArrows);
  });

  if (showNodes) {
    DATA.nodes.forEach(n => {
      const isStart = n.id === DATA.start_node;
      const m = L.circleMarker([n.lat, n.lon], {
        radius: isStart ? 8 : (n.is_hub ? 5 : 3.5),
        color: '#0e1b2c',
        weight: isStart ? 2.5 : 1.3,
        fillColor: isStart ? '#ff7a1a' : '#ffffff',
        fillOpacity: 1
      }).addTo(layerNodes);
      m.bindTooltip(`<b>Nœud ${n.id} : ${n.label}</b>`);
    });
  }
}

sel.addEventListener('change', () => { currentId = sel.value; render(); });
['chkNodes','chkArrows','chkUnused'].forEach(id => document.getElementById(id).addEventListener('change', render));
render();

const baseNodes = APP.scenarios[APP.default_id].nodes;
const bounds = L.latLngBounds(baseNodes.map(n => [n.lat, n.lon]));
map.fitBounds(bounds, {padding: [20, 20]});
map.setMinZoom(map.getZoom());
const zone = bounds.pad(0.08);
map.setMaxBounds(zone);
map.options.maxBoundsViscosity = 1;
gris.options.bounds = zone;
couleur.options.bounds = zone;
</script>
</body>
</html>"""
    out_path.write_text(html_tpl.replace("__PAYLOAD__", payload), encoding="utf-8")