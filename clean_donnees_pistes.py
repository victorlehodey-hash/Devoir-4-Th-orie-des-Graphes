import json
import math
import re
from collections import Counter
from pathlib import Path

import networkx as nx
import numpy as np
from scipy.optimize import linear_sum_assignment

# ============================================================
# 1. PARAMÈTRES DU MODÈLE
# ============================================================
HTML_PATH = Path("plan_des_pistes_4vallees_clean.html")

CLUSTER_RADIUS_M = 150      # Rayon de fusion des gares / cols (couvre Jumbo <-> Gentianes)
INCLUDE_FREERIDE = True    # False = pistes balisées uniquement ; True = inclut freeride
MIN_REQ_NAMED_M = 120       # Piste nommée < 120 m -> jonction optionnelle
MIN_REQ_UNNAMED_M = 300     # Piste "Sans nom" < 300 m -> jonction optionnelle
ALLOW_DOWNHILL_CABIN = True # Descente autorisée en télécabine / téléphérique
WAIT_LIFT_MIN = 3.0         # Attente moyenne par remontée (min)

# Arcs OSM connus comme inversés (à remettre dans le sens de la descente)
REVERSED_OSM_IDS = {314117011}  # Raccord Tortin -> départ Tortin-Siviez

SPEED_KMH = {
    "blue": 25.0,
    "novice": 20.0,
    "red": 22.0,
    "black": 16.0,
    "freeride": 14.0,
    "unknown": 20.0,
}

LIFT_SPEED_MS = {
    "Téléphérique": 8.0,
    "Télécabine": 5.5,
    "Télésiège": 4.5,
    "Téléski": 3.0,
}


def haversine_m(p1, p2):
    R = 6371000.0
    lat1, lon1 = math.radians(p1[0]), math.radians(p1[1])
    lat2, lon2 = math.radians(p2[0]), math.radians(p2[1])
    a = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * R * math.asin(math.sqrt(a))


def poly_len_m(pts):
    return sum(haversine_m(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


# ============================================================
# 2. CHARGEMENT + NUMÉROTATION DES PISTES / REMONTÉES SANS NOM
# ============================================================
html = HTML_PATH.read_text(encoding="utf-8")
RUNS = json.loads(re.search(r"const RUNS\s*=\s*(\[.*?\]);", html, re.S).group(1))
LIFTS = json.loads(re.search(r"const LIFTS\s*=\s*(\[.*?\]);", html, re.S).group(1))

# Retirer les tapis roulants débutants et (optionnel) freeride
LIFTS = [l for l in LIFTS if l["t"] != "Tapis roulant"]
if not INCLUDE_FREERIDE:
    RUNS = [r for r in RUNS if r["c"] != "freeride"]

# Numéroter chaque piste et remontée sans nom (identifiant stable et unique)
unnamed_run_idx = 0
for r in RUNS:
    if r.get("id") in REVERSED_OSM_IDS:
        r["p"] = list(reversed(r["p"]))
    raw_name = (r.get("n") or "").strip()
    if not raw_name or raw_name.lower() == "sans nom":
        unnamed_run_idx += 1
        r["n"] = f"Piste Sans Nom {unnamed_run_idx}"
        r["is_unnamed"] = True
    else:
        r["is_unnamed"] = False

unnamed_lift_idx = 0
for l in LIFTS:
    raw_name = (l.get("n") or "").strip()
    if not raw_name or raw_name.lower() == "sans nom":
        unnamed_lift_idx += 1
        l["n"] = f"Remontée Sans Nom {unnamed_lift_idx}"

# ============================================================
# 3. DÉCOUPAGE AUX BIFURCATIONS + CLUSTERING DES NŒUDS
# ============================================================
def pt_key(p):
    return (round(p[0], 5), round(p[1], 5))

endpoints = set()
for r in RUNS:
    endpoints.add(pt_key(r["p"][0]))
    endpoints.add(pt_key(r["p"][-1]))

split_runs = []
for r in RUNS:
    pts = r["p"]
    cuts = [0] + [i for i in range(1, len(pts) - 1) if pt_key(pts[i]) in endpoints] + [len(pts) - 1]
    for k in range(len(cuts) - 1):
        sub = pts[cuts[k] : cuts[k + 1] + 1]
        if len(sub) >= 2:
            split_runs.append({
                "n": r["n"],
                "c": r["c"],
                "l": round(poly_len_m(sub)),
                "p": sub,
                "is_unnamed": r["is_unnamed"],
            })

nodes = []  # [lat, lon, label]

def get_or_create_node(pt, forbid_id=None, label=None):
    best_id, best_d = None, CLUSTER_RADIUS_M
    for nid, (lat, lon, _) in enumerate(nodes):
        if nid == forbid_id:
            continue
        d = haversine_m(pt, (lat, lon))
        if d < best_d:
            best_d, best_id = d, nid
    if best_id is not None:
        if label and not nodes[best_id][2]:
            nodes[best_id][2] = label
        return best_id
    nodes.append([pt[0], pt[1], label or ""])
    return len(nodes) - 1

lift_edges = []
for l in LIFTS:
    u = get_or_create_node(l["p"][0], label=f"Bas {l['n']}")
    v = get_or_create_node(l["p"][-1], forbid_id=u, label=f"Haut {l['n']}")
    speed = LIFT_SPEED_MS.get(l["t"], 4.0)
    t_min = (l["l_m"] / speed) / 60.0 + WAIT_LIFT_MIN
    lift_edges.append((u, v, l, t_min, False))
    if ALLOW_DOWNHILL_CABIN and l["t"] in ("Télécabine", "Téléphérique"):
        lift_edges.append((v, u, l, t_min, True))

run_edges = []
for r in split_runs:
    u = get_or_create_node(r["p"][0])
    v = get_or_create_node(r["p"][-1])
    if u == v:
        continue
    required = (r["l"] >= MIN_REQ_UNNAMED_M) if r["is_unnamed"] else (r["l"] >= MIN_REQ_NAMED_M)
    t_min = (r["l"] / 1000.0) / SPEED_KMH.get(r["c"], 20.0) * 60.0
    run_edges.append((u, v, r, t_min, required))

# ============================================================
# 4. MULTIGRAPHE + DIAGNOSTIC DES COMPOSANTES FORTEMENT CONNEXES
# ============================================================
G_full = nx.MultiDiGraph()
for nid, (lat, lon, lbl) in enumerate(nodes):
    G_full.add_node(nid, lat=lat, lon=lon, label=lbl)

for u, v, l, t_min, is_down in lift_edges:
    G_full.add_edge(
        u, v,
        kind="lift_down" if is_down else "lift",
        name=l["n"] + (" (descente)" if is_down else ""),
        cat=l["t"],
        length_m=l["l_m"],
        weight=t_min,
        required=False,
    )

for u, v, r, t_min, req in run_edges:
    G_full.add_edge(
        u, v,
        kind="piste",
        name=r["n"],
        cat=r["c"],
        length_m=r["l"],
        weight=t_min,
        required=req,
    )

sccs = sorted(nx.strongly_connected_components(G_full), key=len, reverse=True)
print("=== TOP 5 COMPOSANTES FORTEMENT CONNEXES ===")
for idx, comp in enumerate(sccs[:5]):
    lifts_in_c = sorted({
        d["name"] for u, v, d in G_full.subgraph(comp).edges(data=True) if d["kind"] == "lift"
    })
    print(f"  SCC {idx+1} : {len(comp):3d} nœuds | {len(lifts_in_c):2d} remontées | ex: {lifts_in_c[:5]}")

main_scc = sccs[0]
G = G_full.subgraph(main_scc).copy()

excluded_runs = [
    (d["name"], d["cat"], d["length_m"])
    for u, v, d in G_full.edges(data=True)
    if d["kind"] == "piste" and (u not in main_scc or v not in main_scc)
]

start_node = min(G.nodes(), key=lambda i: haversine_m((G.nodes[i]["lat"], G.nodes[i]["lon"]), (46.0935, 7.2337)))

req_edges = [(u, v, k, d) for u, v, k, d in G.edges(keys=True, data=True) if d["required"]]
opt_pistes = [(u, v, k, d) for u, v, k, d in G.edges(keys=True, data=True) if d["kind"] == "piste" and not d["required"]]
lifts_in = [(u, v, k, d) for u, v, k, d in G.edges(keys=True, data=True) if d["kind"] == "lift"]

print(f"\n=== DIAGNOSTIC DU GRAPHE (COMPOSANTE PRINCIPALE) ===")
print(f"Nœuds (composante principale) : {G.number_of_nodes()} (sur {G_full.number_of_nodes()} au total)")
print(f"Pistes OBLIGATOIRES           : {len(req_edges)} ({sum(d['length_m'] for *_, d in req_edges)/1000:.1f} km)")
print(f"Jonctions OPTIONNELLES        : {len(opt_pistes)} ({sum(d['length_m'] for *_, d in opt_pistes)/1000:.1f} km)")
print(f"Remontées (montée)            : {len(lifts_in)}")
print(f"Pistes exclues (hors SCC 1)   : {len(excluded_runs)}")
if excluded_runs:
    print("  Exemples exclus :", excluded_runs[:8])

# ============================================================
# 5. RÉSOLUTION DRPP (DIJKSTRA + HONGROIS + CONNEXION + HIERHOLZER)
# ============================================================
G_sp = nx.DiGraph()
for u, v, k, d in G.edges(keys=True, data=True):
    if not G_sp.has_edge(u, v) or d["weight"] < G_sp[u][v]["weight"]:
        G_sp.add_edge(u, v, weight=d["weight"], orig_key=k, data=d)

# Plus courts chemins entre tous les nœuds de G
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

cost_matrix = np.array([[all_dist[u][v] for v in deficit] for u in excess])
row_ind, col_ind = linear_sum_assignment(cost_matrix)

G_aug = nx.MultiDiGraph()
for u, v, k, d in req_edges:
    G_aug.add_edge(u, v, **d, extra=False)

for r_i, c_i in zip(row_ind, col_ind):
    u, v = excess[r_i], deficit[c_i]
    p = all_path[u][v]
    for a, b in zip(p[:-1], p[1:]):
        G_aug.add_edge(a, b, **G_sp[a][b]["data"], extra=True)

# Si G_aug a plusieurs composantes, les relier par les allers-retours de coût minimal (MST)
comps_before = nx.number_weakly_connected_components(G_aug)
T_bridge = 0.0
while nx.number_weakly_connected_components(G_aug) > 1:
    wccs = list(nx.weakly_connected_components(G_aug))
    best_cost, best_pair = float("inf"), None
    for i in range(len(wccs)):
        for j in range(i + 1, len(wccs)):
            for u in wccs[i]:
                for v in wccs[j]:
                    c = all_dist[u][v] + all_dist[v][u]
                    if c < best_cost:
                        best_cost, best_pair = c, (u, v)
    u, v = best_pair
    T_bridge += best_cost
    for p in (all_path[u][v], all_path[v][u]):
        for a, b in zip(p[:-1], p[1:]):
            G_aug.add_edge(a, b, **G_sp[a][b]["data"], extra=True)

# S'assurer que le point de départ Médran est dans G_aug
if start_node not in G_aug:
    u_near = min(G_aug.nodes(), key=lambda x: all_dist[start_node][x] + all_dist[x][start_node])
    T_bridge += all_dist[start_node][u_near] + all_dist[u_near][start_node]
    for p in (all_path[start_node][u_near], all_path[u_near][start_node]):
        for a, b in zip(p[:-1], p[1:]):
            G_aug.add_edge(a, b, **G_sp[a][b]["data"], extra=True)

T_req = sum(d["weight"] for *_, d in req_edges)
T_extra = cost_matrix[row_ind, col_ind].sum() + T_bridge
T_star = T_req + T_extra

def fmt(m):
    return f"{int(m // 60)} h {int(round(m % 60)):02d}"

print(f"\n=== RÉSULTATS DE L'OPTIMISATION ===")
print(f"Composantes avant pontage      : {comps_before} (surcoût pontage : {fmt(T_bridge)})")
print(f"Temps pistes obligatoires seul : {fmt(T_req)}")
print(f"Surcoût (remontées + liaisons) : {fmt(T_extra)}")
print(f"Temps total optimal T*         : {fmt(T_star)}  (ratio T*/T_req = {T_star / T_req:.2f})")

lift_counts = Counter(
    d["name"] for _, _, d in G_aug.edges(data=True) if d["kind"] in ("lift", "lift_down")
)
extra_piste_counts = Counter(
    d["name"] for _, _, d in G_aug.edges(data=True) if d["kind"] == "piste" and d["extra"]
)

print("\nTop 10 remontées les plus empruntées :")
for name, cnt in lift_counts.most_common(10):
    print(f"  - {name:35s} : {cnt} ×")

print("\nTop 10 pistes/jonctions empruntées en transit (extra) :")
for name, cnt in extra_piste_counts.most_common(10):
    print(f"  - {name:35s} : +{cnt} passages")

circuit = list(nx.eulerian_circuit(G_aug, source=start_node, keys=True))
print(f"\nCircuit eulérien valide : {len(circuit)} étapes, départ/arrivée = Médran (nœud {start_node}, '{G.nodes[start_node]['label']}').")