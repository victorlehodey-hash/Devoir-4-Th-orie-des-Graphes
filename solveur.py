import json
import math
from collections import Counter
from pathlib import Path

import networkx as nx
import numpy as np
from scipy.optimize import linear_sum_assignment

try:
    import creer_noeuds
except ImportError:
    creer_noeuds = None

GRAPH_JSON_IN = Path("graphe_4vallees.json")
SOLUTION_JSON_OUT = Path("parcours_optimal_4vallees.json")
HTML_SOL_OUT = Path("parcours_optimal_4vallees.html")

MEDRAN_COORD = (46.0935, 7.2337)
RUN_ROBUSTNESS_TESTS = True  # Mettre False pour sauter les tests topologiques

# ============================================================
# 1. SCÉNARIOS INTERACTIFS (MÉTIER + PROFIL SKIEUR + SEUILS)
# ============================================================
BASE_PARAMS = {
    "include_freeride": True,
    "allow_downhill_cabin": True,
    "use_savoleyres_link": True,
    "wait_lift_min": 3.0,
    "speed_factor": 1.0,
    "min_req_named_m": 120,
    "min_req_unnamed_m": 300,
}

SCENARIOS_CONFIG = [
    # --- Scénarios « métier » ---
    {
        **BASE_PARAMS,
        "id": "complet_3m",
        "group": "Métier",
        "label": "Référence (Complet, attente 3 min, skieur standard)",
    },
    {
        **BASE_PARAMS,
        "id": "sans_freeride_3m",
        "group": "Métier",
        "label": "Pistes damées seules (sans Freeride)",
        "include_freeride": False,
    },
    {
        **BASE_PARAMS,
        "id": "sans_descente_cabine",
        "group": "Métier",
        "label": "Sans descente en cabine (impact Bruson)",
        "allow_downhill_cabin": False,
    },
    {
        **BASE_PARAMS,
        "id": "sans_navette_savoleyres",
        "group": "Métier",
        "label": "Sans navette Carrefour → Esserts (5 min)",
        "use_savoleyres_link": False,
    },
    {
        **BASE_PARAMS,
        "id": "attente_0m",
        "group": "Métier",
        "label": "Sans attente aux remontées (0 min)",
        "wait_lift_min": 0.0,
    },
    {
        **BASE_PARAMS,
        "id": "attente_5m",
        "group": "Métier",
        "label": "Forte affluence (attente 5 min)",
        "wait_lift_min": 5.0,
    },
    # --- Profils de skieur ---
    {
        **BASE_PARAMS,
        "id": "skieur_loisir",
        "group": "Skieur",
        "label": "Profil Skieur Loisir (vitesse ×0.75)",
        "speed_factor": 0.75,
    },
    {
        **BASE_PARAMS,
        "id": "skieur_expert",
        "group": "Skieur",
        "label": "Profil Skieur Expert (vitesse ×1.40)",
        "speed_factor": 1.40,
    },
    # --- Seuils d'obligation ---
    {
        **BASE_PARAMS,
        "id": "seuil_strict_0m",
        "group": "Seuil",
        "label": "Seuil strict : toutes pistes obligatoires (0 m / 0 m)",
        "min_req_named_m": 0,
        "min_req_unnamed_m": 0,
    },
    {
        **BASE_PARAMS,
        "id": "seuil_large_250m",
        "group": "Seuil",
        "label": "Seuil large : pistes longues seules (250 m / 500 m)",
        "min_req_named_m": 250,
        "min_req_unnamed_m": 500,
    },
]

# ============================================================
# 2. TESTS DE ROBUSTESSE TOPOLOGIQUE & 2D/3D (POUR LE RAPPORT)
# ============================================================
ROBUSTNESS_CONFIGS = [
    {
        "id": "ref_135_45_3d",
        "label": "Référence (Hub 135 m, Jonction 45 m, 3D swisstopo)",
        "hub_radius_m": 135,
        "junction_radius_m": 45,
        "hub_pass_through_m": 30.0,
        "use_swisstopo_altitude": True,
    },
    {
        "id": "hub_100m",
        "label": "Rayon hubs réduit (Hub 100 m, Jonction 45 m, 3D)",
        "hub_radius_m": 100,
        "junction_radius_m": 45,
        "hub_pass_through_m": 30.0,
        "use_swisstopo_altitude": True,
    },
    {
        "id": "hub_160m",
        "label": "Rayon hubs élargi (Hub 160 m, Jonction 45 m, 3D)",
        "hub_radius_m": 160,
        "junction_radius_m": 45,
        "hub_pass_through_m": 30.0,
        "use_swisstopo_altitude": True,
    },
    {
        "id": "junc_30m",
        "label": "Rayon jonctions réduit (Hub 135 m, Jonction 30 m, 3D)",
        "hub_radius_m": 135,
        "junction_radius_m": 30,
        "hub_pass_through_m": 30.0,
        "use_swisstopo_altitude": True,
    },
    {
        "id": "modele_2d",
        "label": "Modèle 2D pur (sans altitudes swisstopo ni pente)",
        "hub_radius_m": 135,
        "junction_radius_m": 45,
        "hub_pass_through_m": 30.0,
        "use_swisstopo_altitude": False,
    },
]


def fmt(m):
    total = int(round(m))
    return f"{total // 60} h {total % 60:02d}"


def fmt_delta(diff_min):
    sign = "+" if diff_min >= 0 else "-"
    total = int(round(abs(diff_min)))
    return f"{sign}{total // 60} h {total % 60:02d}"


def haversine_m(p1, p2):
    R = 6371000.0
    lat1, lon1 = math.radians(p1[0]), math.radians(p1[1])
    lat2, lon2 = math.radians(p2[0]), math.radians(p2[1])
    a = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * R * math.asin(math.sqrt(min(1.0, a)))


def solve_scenario(data, cfg):
    node_by_id = {n["id"]: n for n in data["nodes"]}
    include_freeride = cfg["include_freeride"]
    allow_downhill = cfg["allow_downhill_cabin"]
    use_savoleyres = cfg["use_savoleyres_link"]
    wait_min = cfg["wait_lift_min"]
    speed_factor = cfg.get("speed_factor", 1.0)
    min_named = cfg.get("min_req_named_m")
    min_unnamed = cfg.get("min_req_unnamed_m")

    G_raw = nx.MultiDiGraph()
    for nid, nd in node_by_id.items():
        G_raw.add_node(nid, **nd)

    for e in data["edges"]:
        if e["u"] not in node_by_id or e["v"] not in node_by_id:
            continue
        if e["kind"] == "piste" and e["cat"] == "freeride" and not include_freeride:
            continue
        if e["kind"] == "lift_down" and not allow_downhill:
            continue
        if e["kind"] == "link" and not use_savoleyres:
            continue

        e_copy = dict(e)
        if e["kind"] in ("lift", "lift_down"):
            ride = e.get("ride_min", max(0.0, e["weight"] - data["params"].get("wait_lift_min", 3.0)))
            e_copy["weight"] = round(ride + wait_min, 2)
        elif e["kind"] == "piste":
            e_copy["weight"] = round(e["weight"] / speed_factor, 2)
            if min_named is not None and min_unnamed is not None and "piste_total_len_m" in e:
                is_u = e.get("is_unnamed", False)
                e_copy["required"] = (
                    (e["piste_total_len_m"] >= min_unnamed) if is_u else (e["piste_total_len_m"] >= min_named)
                )
        G_raw.add_edge(e["u"], e["v"], key=e["eid"], **e_copy)

    sccs = sorted(nx.strongly_connected_components(G_raw), key=len, reverse=True)
    if not sccs:
        raise ValueError("Graphe vide après filtrage.")
    main_scc = sccs[0]
    G = G_raw.subgraph(main_scc).copy()

    start_node = data.get("start_node")
    if start_node not in main_scc:
        start_node = min(
            main_scc,
            key=lambda i: haversine_m((node_by_id[i]["lat"], node_by_id[i]["lon"]), MEDRAN_COORD),
        )

    req_edges = [(u, v, k, d) for u, v, k, d in G.edges(keys=True, data=True) if d["required"]]
    if not req_edges:
        raise ValueError(f"Aucune piste obligatoire dans SCC 1 pour '{cfg['id']}'.")

    G_sp = nx.DiGraph()
    for u, v, k, d in G.edges(keys=True, data=True):
        if not G_sp.has_edge(u, v) or d["weight"] < G_sp[u][v]["weight"]:
            G_sp.add_edge(u, v, weight=d["weight"], data=d)

    all_dist, all_path = {}, {}
    for u in G.nodes():
        all_dist[u], all_path[u] = nx.single_source_dijkstra(G_sp, u, weight="weight")

    in_deg, out_deg = Counter(), Counter()
    for u, v, k, d in req_edges:
        out_deg[u] += 1
        in_deg[v] += 1

    excess, deficit = [], []
    for v in G.nodes():
        delta = in_deg[v] - out_deg[v]
        if delta > 0:
            excess.extend([v] * delta)
        elif delta < 0:
            deficit.extend([v] * (-delta))

    G_aug = nx.MultiDiGraph()
    for u, v, k, d in req_edges:
        G_aug.add_edge(u, v, **d, extra=False)

    match_cost = 0.0
    if excess:
        cost_matrix = np.array(
            [[all_dist[u].get(v, float("inf")) for v in deficit] for u in excess],
            dtype=float,
        )
        row_ind, col_ind = linear_sum_assignment(cost_matrix)
        if not np.isfinite(cost_matrix[row_ind, col_ind]).all():
            raise RuntimeError(f"Appariement impossible pour '{cfg['id']}'.")
        match_cost = float(cost_matrix[row_ind, col_ind].sum())
        for r_i, c_i in zip(row_ind, col_ind):
            u, v = excess[r_i], deficit[c_i]
            p = all_path[u][v]
            for a, b in zip(p[:-1], p[1:]):
                G_aug.add_edge(a, b, **G_sp[a][b]["data"], extra=True)

    comps_before = nx.number_weakly_connected_components(G_aug)
    T_bridge = 0.0
    while nx.number_weakly_connected_components(G_aug) > 1:
        wccs = list(nx.weakly_connected_components(G_aug))
        best_cost, best_pair = float("inf"), None
        for i in range(len(wccs)):
            for j in range(i + 1, len(wccs)):
                for u in wccs[i]:
                    du = all_dist[u]
                    for v in wccs[j]:
                        c = du.get(v, float("inf")) + all_dist[v].get(u, float("inf"))
                        if c < best_cost:
                            best_cost, best_pair = c, (u, v)
        u, v = best_pair
        T_bridge += best_cost
        for p in (all_path[u][v], all_path[v][u]):
            for a, b in zip(p[:-1], p[1:]):
                G_aug.add_edge(a, b, **G_sp[a][b]["data"], extra=True)

    if start_node not in G_aug:
        u_near = min(
            G_aug.nodes(),
            key=lambda x: all_dist[start_node].get(x, float("inf")) + all_dist[x].get(start_node, float("inf")),
        )
        T_bridge += all_dist[start_node][u_near] + all_dist[u_near][start_node]
        for p in (all_path[start_node][u_near], all_path[u_near][start_node]):
            for a, b in zip(p[:-1], p[1:]):
                G_aug.add_edge(a, b, **G_sp[a][b]["data"], extra=True)

    circuit = list(nx.eulerian_circuit(G_aug, source=start_node, keys=True))

    T_req = sum(d["weight"] for *_, d in req_edges)
    T_extra = match_cost + T_bridge
    T_star = T_req + T_extra

    edge_passages = Counter(d["eid"] for _, _, d in G_aug.edges(data=True))
    lift_counts = Counter(
        d["name"].removesuffix(" (descente)")
        for _, _, d in G_aug.edges(data=True)
        if d["kind"] in ("lift", "lift_down")
    )
    extra_pistes = Counter(
        d["name"] for _, _, d in G_aug.edges(data=True) if d["kind"] == "piste" and d["extra"]
    )
    visited_names = {d["name"] for _, _, d in G_aug.edges(data=True)}
    has_bruson = any(k in visited_names for k in ("Pasay", "Grand-Tsai", "Moay"))
    has_savoleyres = any(k in visited_names for k in ("TMX Savoleyres", "Tzoumaz", "Taillay"))

    unique_pistes = {d.get("piste_id", d["name"]) for *_, d in req_edges}
    km_req = round(sum(d.get("length_3d_m", d["length_m"]) for *_, d in req_edges) / 1000.0, 1)
    km_total_ski = round(
        sum(d.get("length_3d_m", d["length_m"]) for _, _, d in G_aug.edges(data=True) if d["kind"] == "piste") / 1000.0,
        1,
    )
    total_lifts_taken = sum(lift_counts.values())

    return {
        "id": cfg["id"],
        "group": cfg.get("group", "Métier"),
        "label": cfg["label"],
        "params": cfg,
        "start_node": start_node,
        "start_label": node_by_id[start_node]["label"],
        "scc1_nodes": sorted(main_scc),
        "n_nodes_active": G_aug.number_of_nodes(),
        "n_nodes_scc1": G.number_of_nodes(),
        "n_pistes_req": len(unique_pistes),
        "km_req": km_req,
        "km_total_ski": km_total_ski,
        "total_lifts_taken": total_lifts_taken,
        "comps_before": comps_before,
        "T_bridge_min": round(T_bridge, 1),
        "T_req_min": round(T_req, 1),
        "T_extra_min": round(T_extra, 1),
        "T_star_min": round(T_star, 1),
        "T_req_fmt": fmt(T_req),
        "T_extra_fmt": fmt(T_extra),
        "T_star_fmt": fmt(T_star),
        "ratio": round(T_star / T_req, 2),
        "n_steps": len(circuit),
        "has_bruson": has_bruson,
        "has_savoleyres": has_savoleyres,
        "top_lifts": lift_counts.most_common(8),
        "top_extra_pistes": extra_pistes.most_common(8),
        "edge_passages": {str(k): v for k, v in edge_passages.items()},
    }


def run_robustness_suite(ref_T_star_min):
    """Teste la sensibilité aux paramètres topologiques (rayons de fusion & 2D vs 3D)."""
    if not RUN_ROBUSTNESS_TESTS or creer_noeuds is None:
        return []

    rows = []
    print("\n=== TESTS DE ROBUSTESSE TOPOLOGIQUE & 2D/3D ===")
    for rcfg in ROBUSTNESS_CONFIGS:
        g_data = creer_noeuds.build_graph(
            hub_radius_m=rcfg["hub_radius_m"],
            junction_radius_m=rcfg["junction_radius_m"],
            hub_pass_through_m=rcfg["hub_pass_through_m"],
            use_swisstopo_altitude=rcfg["use_swisstopo_altitude"],
            save_files=False,
            verbose=False,
        )
        res = solve_scenario(g_data, SCENARIOS_CONFIG[0])
        diff = res["T_star_min"] - ref_T_star_min
        pct = (diff / ref_T_star_min * 100.0) if ref_T_star_min > 0 else 0.0
        row = {
            "id": rcfg["id"],
            "label": rcfg["label"],
            "n_nodes_scc1": res["n_nodes_scc1"],
            "n_pistes_req": res["n_pistes_req"],
            "km_req": res["km_req"],
            "T_req": res["T_req_fmt"],
            "T_star": res["T_star_fmt"],
            "ratio": res["ratio"],
            "total_lifts_taken": res["total_lifts_taken"],
            "delta_fmt": "Référence" if rcfg["id"] == "ref_135_45_3d" else f"{fmt_delta(diff)} ({pct:+.1f}%)",
        }
        rows.append(row)
        print(
            f"  - {rcfg['id']:16s} | SCC1: {row['n_nodes_scc1']:3d} nœuds | {row['n_pistes_req']:3d} pistes ({row['km_req']:5.1f} km) "
            f"| T* = {row['T_star']:7s} | {row['delta_fmt']}"
        )
    return rows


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
            "delta": "Référence" if sid == results[0]["id"] else f"{fmt_delta(diff)} ({pct:+.1f}%)",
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
    <span><i style="border-color:#cbd5e1"></i>0 passage</span>
    <span><i style="border-color:#1f5fd6"></i>1 passage</span>
    <span><i style="border-color:#f2b705"></i>2 passages</span>
    <span><i style="border-color:#ff7a1a"></i>3 passages</span>
    <span><i style="border-color:#c2185b"></i>4+ passages</span>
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


def main():
    data = json.loads(GRAPH_JSON_IN.read_text(encoding="utf-8"))
    results = []

    print("=== 1. COMPARAISON DES SCÉNARIOS (MÉTIER / SKIEUR / SEUILS) ===")
    for cfg in SCENARIOS_CONFIG:
        res = solve_scenario(data, cfg)
        results.append(res)
        print(
            f"  [{res['group']:6s}] {res['id']:24s} | T* = {res['T_star_fmt']:7s} "
            f"(ski {res['T_req_fmt']:7s} + extra {res['T_extra_fmt']:7s}, {res['ratio']:.2f}x) "
            f"| {res['n_pistes_req']:3d} pistes ({res['km_req']:5.1f} km) | {res['total_lifts_taken']:3d} rem."
        )

    robustness_rows = run_robustness_suite(results[0]["T_star_min"])

    r0 = results[0]
    print(f"\n=== DÉTAIL RÉFÉRENCE : {r0['label']} ===")
    print(f"Départ / Arrivée : Nœud {r0['start_node']} ({r0['start_label']}) · {r0['n_steps']} étapes")
    print(f"Bruson : {'OUI' if r0['has_bruson'] else 'NON'} | Savoleyres : {'OUI' if r0['has_savoleyres'] else 'NON'}")
    print("\nTop 8 remontées les plus empruntées :")
    for name, cnt in r0["top_lifts"]:
        print(f"  - {name:35s} : {cnt} ×")
    print("\nTop 8 pistes/jonctions refaites en transit :")
    for name, cnt in r0["top_extra_pistes"]:
        print(f"  - {name:35s} : +{cnt} passages")

    SOLUTION_JSON_OUT.write_text(
        json.dumps({"scenarios": results, "robustness": robustness_rows}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    export_html_solution(data, results, robustness_rows, HTML_SOL_OUT)
    print(f"\nSolutions JSON sauvegardées : {SOLUTION_JSON_OUT}")
    print(f"Carte interactive générée   : {HTML_SOL_OUT}")


if __name__ == "__main__":
    main()