import math
from collections import Counter

import networkx as nx
import numpy as np
from scipy.optimize import linear_sum_assignment

MEDRAN_COORD = (46.0935, 7.2337)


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
    objective = cfg.get("objective", "time")

    # 1. Filtrage dynamique du graphe selon le scénario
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
        if objective == "min_lifts" :
            e_copy["opt_weight"] = 1.0 if e["kind"] in ("lift", "lift_down") else 0.0
        else : 
            e_copy["opt_weight"] = e_copy["weight"]
        G_raw.add_edge(e["u"], e["v"], key=e["eid"], **e_copy)

    # 2. Plus grande composante fortement connexe (SCC 1)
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

    # 3. Plus courts chemins orientés (Dijkstra)
    G_sp = nx.DiGraph()
    for u, v, k, d in G.edges(keys=True, data=True):
        if not G_sp.has_edge(u, v) or (d["opt_weight"], d["weight"]) < (
            G_sp[u][v]["opt_weight"],
            G_sp[u][v]["weight"],
        ):
            G_sp.add_edge(u, v, opt_weight=d["opt_weight"], weight=d["weight"], data=d)

    all_dist, all_path = {}, {}
    for u in G.nodes():
        all_dist[u], all_path[u] = nx.single_source_dijkstra(G_sp, u, weight="opt_weight")

    # 4. Déséquilibres delta(v) = d-(v) - d+(v)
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

    # 5. Appariement optimal (algorithme hongrois)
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

    # 6. Pontage minimal si plusieurs composantes faiblement connexes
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

    # 7. Circuit eulérien orienté (Hierholzer)
    circuit = list(nx.eulerian_circuit(G_aug, source=start_node, keys=True))

    T_req = sum(d["weight"] for *_, d in req_edges)
    if objective == "min_lifts":
        T_extra = sum(d["weight"] for _, _, d in G_aug.edges(data=True) if d["extra"])
    else:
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