import math
from collections import Counter, defaultdict

import networkx as nx
import numpy as np
from scipy.optimize import linear_sum_assignment

MEDRAN_COORD = (46.0935, 7.2337)
LEX_EPS = 1e-4  # Poids secondaire du temps (min) pour l'objectif lexicographique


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
    objective = cfg.get("objective", "time")  # "time" | "min_lifts" | "min_lifts_lex"

    # 1. Filtrage dynamique du graphe selon le scénario
    G_raw = nx.MultiDiGraph()
    for nid, nd in node_by_id.items():
        G_raw.add_node(nid, **nd)

    default_wait = data.get("params", {}).get("wait_lift_min", 3.0)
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
            ride = e.get("ride_min", max(0.0, e["weight"] - default_wait))
            e_copy["ride_min_eff"] = ride
            e_copy["weight"] = round(ride + wait_min, 2)
        elif e["kind"] == "piste":
            e_copy["weight"] = round(e["weight"] / speed_factor, 2)
            if min_named is not None and min_unnamed is not None and "piste_total_len_m" in e:
                is_u = e.get("is_unnamed", False)
                e_copy["required"] = (
                    (e["piste_total_len_m"] >= min_unnamed)
                    if is_u
                    else (e["piste_total_len_m"] >= min_named)
                )

        is_lift = 1.0 if e["kind"] in ("lift", "lift_down") else 0.0
        if objective == "min_lifts":
            e_copy["opt_weight"] = is_lift
        elif objective == "min_lifts_lex":
            e_copy["opt_weight"] = is_lift + LEX_EPS * e_copy["weight"]
        else:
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

    # 4. Déséquilibres delta(v) = d-(v) - d+(v) sur R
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
    T_bridge_opt = 0.0
    bridges_added = []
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
        T_bridge_opt += best_cost
        time_uv_vu = sum(
            G_sp[a][b]["weight"]
            for p in (all_path[u][v], all_path[v][u])
            for a, b in zip(p[:-1], p[1:])
        )
        bridges_added.append({
            "u": u,
            "v": v,
            "u_label": node_by_id[u]["label"],
            "v_label": node_by_id[v]["label"],
            "time_min": round(time_uv_vu, 2),
        })
        for p in (all_path[u][v], all_path[v][u]):
            for a, b in zip(p[:-1], p[1:]):
                G_aug.add_edge(a, b, **G_sp[a][b]["data"], extra=True)

    if start_node not in G_aug:
        u_near = min(
            G_aug.nodes(),
            key=lambda x: all_dist[start_node].get(x, float("inf"))
            + all_dist[x].get(start_node, float("inf")),
        )
        T_bridge_opt += all_dist[start_node][u_near] + all_dist[u_near][start_node]
        for p in (all_path[start_node][u_near], all_path[u_near][start_node]):
            for a, b in zip(p[:-1], p[1:]):
                G_aug.add_edge(a, b, **G_sp[a][b]["data"], extra=True)

    # 7. Circuit eulérien orienté (Hierholzer)
    circuit = list(nx.eulerian_circuit(G_aug, source=start_node, keys=True))

    # Temps réels en minutes
    T_req = sum(d["weight"] for *_, d in req_edges)
    if objective in ("min_lifts", "min_lifts_lex"):
        T_extra = sum(d["weight"] for _, _, d in G_aug.edges(data=True) if d["extra"])
        T_bridge_min = sum(b["time_min"] for b in bridges_added)
    else:
        T_bridge_min = T_bridge_opt
        T_extra = match_cost + T_bridge_min
    T_star = T_req + T_extra

    # 8. Comptages exacts (remontées montantes vs descentes en cabine)
    edge_passages = Counter(d["eid"] for _, _, d in G_aug.edges(data=True))
    lift_counts = Counter()
    up_lift_counts = Counter()
    downhill_cabin_counts = Counter()
    downhill_meta = {}

    for u, v, d in G_aug.edges(data=True):
        if d["kind"] == "lift":
            lift_counts[d["name"]] += 1
            up_lift_counts[d["name"]] += 1
        elif d["kind"] == "lift_down":
            base_name = d["name"].removesuffix(" (descente)")
            lift_counts[base_name] += 1
            downhill_cabin_counts[base_name] += 1
            downhill_meta[base_name] = (
                node_by_id[u]["label"],
                node_by_id[v]["label"],
                d["weight"],
            )

    total_lifts_taken = sum(lift_counts.values())
    n_lifts_up = sum(up_lift_counts.values())
    n_lifts_down = sum(downhill_cabin_counts.values())

    downhill_cabins_used = [
        {
            "name": name,
            "passages": cnt,
            "from_label": downhill_meta[name][0],
            "to_label": downhill_meta[name][1],
            "weight_min": downhill_meta[name][2],
        }
        for name, cnt in downhill_cabin_counts.most_common()
    ]

    # 9. Comptage CORRIGÉ des pistes refaites en transit (par tronçon max, km et équivalent piste)
    piste_edge_by_eid = {}
    base_len_by_name = defaultdict(float)
    n_base_segs_by_name = Counter()
    for _, _, d in G.edges(data=True):
        if d["kind"] == "piste":
            piste_edge_by_eid[d["eid"]] = d
            base_len_by_name[d["name"]] += d.get("length_3d_m", d["length_m"])
            n_base_segs_by_name[d["name"]] += 1

    extra_by_eid = Counter(
        d["eid"] for _, _, d in G_aug.edges(data=True) if d["kind"] == "piste" and d["extra"]
    )
    max_extra_arc = Counter()
    max_total_arc = Counter()
    sum_extra_segs = Counter()
    extra_len_m = defaultdict(float)
    extra_time_min = defaultdict(float)

    for eid, cnt_extra in extra_by_eid.items():
        ed = piste_edge_by_eid[eid]
        nm = ed["name"]
        l3d = ed.get("length_3d_m", ed["length_m"])
        if cnt_extra > max_extra_arc[nm]:
            max_extra_arc[nm] = cnt_extra
        if edge_passages[eid] > max_total_arc[nm]:
            max_total_arc[nm] = edge_passages[eid]
        sum_extra_segs[nm] += cnt_extra
        extra_len_m[nm] += cnt_extra * l3d
        extra_time_min[nm] += cnt_extra * ed["weight"]

    ranked_extra_names = sorted(
        max_extra_arc.keys(),
        key=lambda nm: (max_extra_arc[nm], extra_time_min[nm]),
        reverse=True,
    )
    # Rétrocompatible avec export_html.py : (nom, vrai max de passages en transit sur un arc)
    top_extra_pistes = [(nm, max_extra_arc[nm]) for nm in ranked_extra_names[:8]]
    top_extra_pistes_detail = [
        {
            "name": nm,
            "max_extra_arc": max_extra_arc[nm],
            "max_total_arc": max_total_arc[nm],
            "equiv_full_runs": round(extra_len_m[nm] / base_len_by_name[nm], 1)
            if base_len_by_name[nm] > 0
            else 0.0,
            "extra_km": round(extra_len_m[nm] / 1000.0, 2),
            "extra_min": round(extra_time_min[nm], 1),
            "n_base_segs": n_base_segs_by_name[nm],
            "old_segment_sum": sum_extra_segs[nm],
        }
        for nm in ranked_extra_names[:8]
    ]

    # 10. Bornes inférieures : borne de degrés (Proposition 1) + borne certifiée par ponts (isthmes)
    if objective == "time":
        lb_deg = T_req + match_cost
        sol_obj = T_star
        obj_unit = "min"
    else:
        req_lifts = sum(1 for *_, d in req_edges if d["kind"] in ("lift", "lift_down"))
        match_lifts = (
            int(round(match_cost))
            if objective == "min_lifts"
            else int(math.floor(match_cost + 1e-7))
        )
        lb_deg = float(req_lifts + match_lifts)
        sol_obj = float(total_lifts_taken)
        obj_unit = "rem"

    U_undir = nx.Graph()
    U_undir.add_nodes_from(G.nodes())
    for u, v in G.edges():
        if u != v:
            U_undir.add_edge(u, v)

    must_visit = {start_node}
    req_undir_pairs = set()
    for u, v, _, _ in req_edges:
        must_visit.add(u)
        must_visit.add(v)
        req_undir_pairs.add((min(u, v), max(u, v)))

    forced_cut_bonus = 0.0
    forced_bridges = []
    for bu, bv in list(nx.bridges(U_undir)):
        if (min(bu, bv), max(bu, bv)) in req_undir_pairs:
            continue
        U_undir.remove_edge(bu, bv)
        comp_bu = nx.node_connected_component(U_undir, bu)
        U_undir.add_edge(bu, bv)
        if (comp_bu & must_visit) and (must_visit - comp_bu):
            if G_sp.has_edge(bu, bv) and G_sp.has_edge(bv, bu):
                if objective == "time":
                    c_uv = G_sp[bu][bv]["weight"]
                    c_vu = G_sp[bv][bu]["weight"]
                else:
                    c_uv = 1.0 if G_sp[bu][bv]["data"]["kind"] in ("lift", "lift_down") else 0.0
                    c_vu = 1.0 if G_sp[bv][bu]["data"]["kind"] in ("lift", "lift_down") else 0.0
                forced_cut_bonus += c_uv + c_vu
                forced_bridges.append({
                    "u": bu,
                    "v": bv,
                    "u_label": node_by_id[bu]["label"],
                    "v_label": node_by_id[bv]["label"],
                    "arc_uv": G_sp[bu][bv]["data"]["name"],
                    "arc_vu": G_sp[bv][bu]["data"]["name"],
                    "bonus": round(c_uv + c_vu, 2),
                    "unit": obj_unit,
                })

    lb_cert = lb_deg + forced_cut_bonus
    gap_deg_pct = round(max(0.0, (sol_obj - lb_deg) / lb_deg * 100.0), 2) if lb_deg > 0 else 0.0
    gap_cert_pct = round(max(0.0, (sol_obj - lb_cert) / lb_cert * 100.0), 2) if lb_cert > 0 else 0.0

    # 11. Répartition exacte du budget temps (%)
    t_piste_req, t_piste_rep, t_lift_ride, t_lift_wait, t_opt_link = 0.0, 0.0, 0.0, 0.0, 0.0
    for _, _, d in G_aug.edges(data=True):
        w = d["weight"]
        if d["kind"] == "piste":
            if not d["extra"]:
                t_piste_req += w
            elif d.get("required", False):
                t_piste_rep += w
            else:
                t_opt_link += w
        elif d["kind"] in ("lift", "lift_down"):
            t_lift_wait += wait_min
            t_lift_ride += max(0.0, w - wait_min)
        else:
            t_opt_link += w

    time_breakdown = {
        "pistes_req_pct": round(t_piste_req / T_star * 100.0, 1) if T_star else 0.0,
        "pistes_transit_pct": round(t_piste_rep / T_star * 100.0, 1) if T_star else 0.0,
        "remontees_trajet_pct": round(t_lift_ride / T_star * 100.0, 1) if T_star else 0.0,
        "remontees_attente_pct": round(t_lift_wait / T_star * 100.0, 1) if T_star else 0.0,
        "navette_et_opt_pct": round(t_opt_link / T_star * 100.0, 1) if T_star else 0.0,
    }

    # 12. Diagnostic du chemin Carrefour -> Les Esserts lorsque la navette est coupée
    savoleyres_alt_path = []
    link_edges_raw = [e for e in data["edges"] if e.get("kind") == "link"]
    if not use_savoleyres and link_edges_raw:
        u_lk, v_lk = link_edges_raw[0]["u"], link_edges_raw[0]["v"]
        if u_lk in all_path and v_lk in all_path[u_lk]:
            p_nodes = all_path[u_lk][v_lk]
            for a, b in zip(p_nodes[:-1], p_nodes[1:]):
                ed = G_sp[a][b]["data"]
                savoleyres_alt_path.append({
                    "u": a,
                    "v": b,
                    "u_label": node_by_id[a]["label"],
                    "v_label": node_by_id[b]["label"],
                    "kind": ed["kind"],
                    "name": ed["name"],
                    "weight": round(G_sp[a][b]["weight"], 2),
                })

    visited_names = {d["name"] for _, _, d in G_aug.edges(data=True)}
    has_bruson = any(k in visited_names for k in ("Pasay", "Grand-Tsai", "Moay"))
    has_savoleyres = any(k in visited_names for k in ("TMX Savoleyres", "Tzoumaz", "Taillay"))

    unique_pistes = {d.get("piste_id", d["name"]) for *_, d in req_edges}
    km_req = round(sum(d.get("length_3d_m", d["length_m"]) for *_, d in req_edges) / 1000.0, 1)
    km_total_ski = round(
        sum(
            d.get("length_3d_m", d["length_m"])
            for _, _, d in G_aug.edges(data=True)
            if d["kind"] == "piste"
        )
        / 1000.0,
        1,
    )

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
        "n_lifts_up": n_lifts_up,
        "n_lifts_down": n_lifts_down,
        "n_distinct_lifts": len(lift_counts),
        "comps_before": comps_before,
        "T_bridge_min": round(T_bridge_min, 1),
        "T_req_min": round(T_req, 1),
        "T_extra_min": round(T_extra, 1),
        "T_star_min": round(T_star, 1),
        "T_req_fmt": fmt(T_req),
        "T_extra_fmt": fmt(T_extra),
        "T_star_fmt": fmt(T_star),
        "ratio": round(T_star / T_req, 2),
        "n_steps": len(circuit),
        "lb_deg": round(lb_deg, 2),
        "gap_deg_pct": gap_deg_pct,
        "lb_cert": round(lb_cert, 2),
        "gap_cert_pct": gap_cert_pct,
        "forced_bridges": forced_bridges,
        "bridges_added": bridges_added,
        "downhill_cabins_used": downhill_cabins_used,
        "time_breakdown": time_breakdown,
        "savoleyres_alt_path": savoleyres_alt_path,
        "has_bruson": has_bruson,
        "has_savoleyres": has_savoleyres,
        "top_lifts": lift_counts.most_common(8),
        "top_extra_pistes": top_extra_pistes,
        "top_extra_pistes_detail": top_extra_pistes_detail,
        "edge_passages": {str(k): v for k, v in edge_passages.items()},
    }