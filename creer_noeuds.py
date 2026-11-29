import json
import math
import re
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import networkx as nx

# ============================================================
# PARAMÈTRES PAR DÉFAUT DE CONSTRUCTION DU GRAPHE
# ============================================================
HTML_IN = Path("plan_des_pistes_4vallees_clean_2.html")
if not HTML_IN.exists():
    HTML_IN = Path("plan_des_pistes_4vallees_clean.html")

GRAPH_JSON_OUT = Path("graphe_4vallees.json")
HTML_GRAPH_OUT = Path("plan_4vallees_graphe.html")
ALT_CACHE_FILE = Path("altitudes_cache.json")

HUB_RADIUS_M = 135          # Fusion des gares de remontées
JUNCTION_RADIUS_M = 45      # Fusion des jonctions de pistes seules
HUB_PASS_THROUGH_M = 30.0   # Seuil de découpage d'une piste passant près d'un hub
WARN_SNAP_M = 70            # Seuil d'alerte console pour les longs raccords

MIN_REQ_NAMED_M = 120       # Longueur totale piste nommée < 120 m -> optionnelle
MIN_REQ_UNNAMED_M = 300     # Longueur totale piste sans nom < 300 m -> optionnelle
WAIT_LIFT_MIN = 3.0         # Temps d'attente de base (modulable dans solveur.py)

USE_SWISSTOPO_ALTITUDE = True   # True : interroge swissALTI3D (avec cache local)
SWISSTOPO_WORKERS = 8           # Requêtes parallèles vers api3.geo.admin.ch
AUTO_REVERSE_THRESHOLD_M = 5.0  # Retourne une piste OSM si z_début < z_fin - 5 m

REVERSED_OSM_IDS = {314117011}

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

PISTE_ALIASES = {
    "Chassoure-Tortin": "Chassoure - Tortin",
    "Châssoure - Tortin": "Chassoure - Tortin",
    "Chassoure - Tortin (sometimes, rarely groomed, only this upper part)": "Chassoure - Tortin",
    "Leytegeon": "L'Eteygeon",
    "Gentianes-Tortin": "Gentianes - Tortin",
    "Plan du Fou - Fontaines": "Plan du Fou - Fontaines - Prarion",
    "Fontaines - Prarion": "Plan du Fou - Fontaines - Prarion",
}

LIFT_ALIASES = {
    "Chaux-Express": "Chaux Express",
}

HUB_NAMES = {
    "Haut Châble - Verbier": "Médran (Verbier)",
    "Bas Chaux Express": "Les Ruinettes",
    "Bas Chaux-Express": "Les Ruinettes",
    "Haut Alpage": "Tracouet",
    "Bas Combatseline": "Siviez",
    "Haut Nord": "Savoleyres",
    "Haut Tortin": "Tortin",
    "Haut Bambino 1": "Thyon 2000",
    "Bas Cheminée": "Thyon - Les Collons",
}


# ============================================================
# GÉOMÉTRIE & ALTITUDES SWISSTOPO
# ============================================================
def haversine_m(p1, p2):
    R = 6371000.0
    lat1, lon1 = math.radians(p1[0]), math.radians(p1[1])
    lat2, lon2 = math.radians(p2[0]), math.radians(p2[1])
    a = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * R * math.asin(math.sqrt(min(1.0, a)))


def poly_len_2d(pts):
    return sum(haversine_m(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


def pt_key(p):
    return (round(p[0], 5), round(p[1], 5))


def snap_polyline(pts, node_u, node_v):
    p = [list(pt) for pt in pts]
    pu = [node_u["lat"], node_u["lon"]]
    pv = [node_v["lat"], node_v["lon"]]
    if haversine_m(p[0], pu) > 1.0:
        p.insert(0, pu)
    else:
        p[0] = pu
    if haversine_m(p[-1], pv) > 1.0:
        p.append(pv)
    else:
        p[-1] = pv
    return p


def load_alt_cache():
    if ALT_CACHE_FILE.exists():
        try:
            return json.loads(ALT_CACHE_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def save_alt_cache(cache):
    ALT_CACHE_FILE.write_text(json.dumps(cache, separators=(",", ":")), encoding="utf-8")


def wgs84_to_lv95(lat, lon):
    phi = (lat * 3600.0 - 169028.66) / 10000.0
    lam = (lon * 3600.0 - 26782.5) / 10000.0
    e = (
        2600072.37
        + 211455.93 * lam
        - 10938.51 * lam * phi
        - 0.36 * lam * (phi ** 2)
        - 44.54 * (lam ** 3)
    )
    n = (
        1200147.07
        + 308807.95 * phi
        + 3745.25 * (lam ** 2)
        + 76.63 * (phi ** 2)
        - 194.56 * (lam ** 2) * phi
        + 119.79 * (phi ** 3)
    )
    return round(e, 2), round(n, 2)


def sample_indices(pts, step_m=120.0):
    if len(pts) <= 2:
        return list(range(len(pts)))
    idxs = [0]
    acc = 0.0
    for i in range(1, len(pts) - 1):
        acc += haversine_m(pts[i - 1], pts[i])
        if acc >= step_m:
            idxs.append(i)
            acc = 0.0
    idxs.append(len(pts) - 1)
    return idxs


def _fetch_one_alt(key_str):
    lat_s, lon_s = key_str.split(",")
    e, n = wgs84_to_lv95(float(lat_s), float(lon_s))
    url = (
        f"https://api3.geo.admin.ch/rest/services/height"
        f"?easting={e}&northing={n}&sr=2056"
    )
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "4ValleesGraph/1.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            h = data.get("height")
            return key_str, (float(h) if h is not None else None), None
    except Exception as exc:
        return key_str, None, str(exc)


def fetch_altitudes_for_polylines(polylines, use_swisstopo=True, verbose=True):
    """Retourne un cache vide si use_swisstopo=False (mode 2D pur)."""
    if not use_swisstopo:
        return {}

    cache = load_alt_cache()
    to_fetch = set()
    for pts in polylines:
        for i in sample_indices(pts):
            k = f"{pts[i][0]:.5f},{pts[i][1]:.5f}"
            if k not in cache:
                to_fetch.add(k)

    if to_fetch:
        if verbose:
            print(f"Récupération de {len(to_fetch)} altitudes sur swisstopo (swissALTI3D)...")
        ok, first_err = 0, None
        with ThreadPoolExecutor(max_workers=SWISSTOPO_WORKERS) as ex:
            for k, val, err in ex.map(_fetch_one_alt, to_fetch):
                if val is not None:
                    cache[k] = round(val, 1)
                    ok += 1
                elif first_err is None and err is not None:
                    first_err = err
        if verbose:
            print(f"  -> {ok}/{len(to_fetch)} altitudes récupérées et mises en cache ({ALT_CACHE_FILE}).")
            if ok == 0 and first_err:
                print(f"  [Erreur swisstopo] {first_err}")
        if ok > 0:
            save_alt_cache(cache)
    elif verbose:
        print(f"Altitudes chargées depuis le cache local ({ALT_CACHE_FILE}).")
    return cache


def compute_3d_metrics(pts, alt_cache):
    l2d = poly_len_2d(pts)
    if not alt_cache:
        return l2d, l2d, None, None, None

    idxs = sample_indices(pts)
    zs = []
    for i in idxs:
        k = f"{pts[i][0]:.5f},{pts[i][1]:.5f}"
        z = alt_cache.get(k)
        if z is not None:
            zs.append((i, z))

    if len(zs) < 2:
        return l2d, l2d, None, None, None

    z_start, z_end = zs[0][1], zs[-1][1]
    l3d = 0.0
    for (i1, z1), (i2, z2) in zip(zs[:-1], zs[1:]):
        ds = poly_len_2d(pts[i1 : i2 + 1])
        l3d += math.hypot(ds, z2 - z1)
    return l2d, l3d, z_start, z_end, round(z_start - z_end, 1)


def ski_time_min(l2d, l3d, elev_drop, cat):
    v_base = SPEED_KMH.get(cat, 20.0)
    factor = 1.0
    if elev_drop is not None and l2d > 10.0:
        slope = max(0.0, elev_drop / l2d)
        if slope < 0.08:
            factor = 0.75
        elif slope > 0.35:
            factor = 0.85
    v_eff = v_base * factor
    return round((l3d / 1000.0) / v_eff * 60.0, 2)


# ============================================================
# UNION-FIND POUR LES BARYCENTRES DE GARES
# ============================================================
class UnionFind:
    def __init__(self, n):
        self.parent = list(range(n))

    def find(self, x):
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def build_hubs_barycenters(lifts, hub_radius_m=HUB_RADIUS_M):
    stations = []
    for idx, lf in enumerate(lifts):
        stations.append({
            "lat": lf["p"][0][0], "lon": lf["p"][0][1],
            "label": f"Bas {lf['n']}", "lift_idx": idx, "end": "start", "cat": lf["t"],
        })
        stations.append({
            "lat": lf["p"][-1][0], "lon": lf["p"][-1][1],
            "label": f"Haut {lf['n']}", "lift_idx": idx, "end": "end", "cat": lf["t"],
        })

    uf = UnionFind(len(stations))
    for i in range(len(stations)):
        for j in range(i + 1, len(stations)):
            if stations[i]["lift_idx"] == stations[j]["lift_idx"]:
                continue
            d = haversine_m(
                (stations[i]["lat"], stations[i]["lon"]),
                (stations[j]["lat"], stations[j]["lon"]),
            )
            if d < hub_radius_m:
                uf.union(i, j)

    groups = defaultdict(list)
    for i in range(len(stations)):
        groups[uf.find(i)].append(stations[i])

    nodes = []
    station_to_node = {}
    label_counts = Counter()

    sorted_groups = sorted(
        groups.values(),
        key=lambda g: (sum(s["lat"] for s in g) / len(g), sum(s["lon"] for s in g) / len(g)),
    )

    for grp in sorted_groups:
        lat = round(sum(s["lat"] for s in grp) / len(grp), 6)
        lon = round(sum(s["lon"] for s in grp) / len(grp), 6)
        raw_labels = sorted({s["label"] for s in grp})
        chosen = next((HUB_NAMES[rl] for rl in raw_labels if rl in HUB_NAMES), raw_labels[0])

        nid = len(nodes)
        cats = sorted({s["cat"] for s in grp})
        nodes.append({
            "id": nid, "lat": lat, "lon": lon,
            "label": chosen, "is_hub": True, "hub_cats": cats,
        })
        label_counts[chosen] += 1
        for s in grp:
            station_to_node[(s["lift_idx"], s["end"])] = nid

    for nd in nodes:
        if label_counts[nd["label"]] > 1:
            nd["label"] = f"{nd['label']} ({'/'.join(nd['hub_cats'])})"
        nd.pop("hub_cats", None)

    return nodes, station_to_node


# ============================================================
# DÉCOUPAGE DES PISTES & CONTRACTION DES NŒUDS (1, 1)
# ============================================================
def split_runs_at_junctions_and_hubs(
    runs, hub_nodes, hub_radius_m=HUB_RADIUS_M, hub_pass_through_m=HUB_PASS_THROUGH_M, verbose=True
):
    endpoints = set()
    for r in runs:
        endpoints.add(pt_key(r["p"][0]))
        endpoints.add(pt_key(r["p"][-1]))

    split_runs = []
    hub_cuts_count = 0

    for r in runs:
        pts = r["p"]
        cuts = {0, len(pts) - 1}

        for i in range(1, len(pts) - 1):
            if pt_key(pts[i]) in endpoints:
                cuts.add(i)

        if hub_pass_through_m > 0:
            for hub in hub_nodes:
                hpt = (hub["lat"], hub["lon"])
                if haversine_m(pts[0], hpt) < hub_radius_m or haversine_m(pts[-1], hpt) < hub_radius_m:
                    continue
                best_i, best_d = None, hub_pass_through_m
                for i in range(1, len(pts) - 1):
                    d = haversine_m(pts[i], hpt)
                    if d <= best_d:
                        best_d, best_i = d, i
                if best_i is not None:
                    cuts.add(best_i)
                    hub_cuts_count += 1

        sorted_cuts = sorted(cuts)
        for a, b in zip(sorted_cuts[:-1], sorted_cuts[1:]):
            seg = pts[a : b + 1]
            if len(seg) < 2:
                continue
            split_runs.append({**r, "p": seg, "l": round(poly_len_2d(seg))})

    if verbose:
        print(
            f"Découpage pistes : {len(runs)} brutes -> {len(split_runs)} tronçons "
            f"(dont {hub_cuts_count} raccords hub <= {int(hub_pass_through_m)} m)"
        )
    return split_runs


def contract_split_pistes(nodes, edges, verbose=True):
    node_by_id = {n["id"]: n for n in nodes}
    contracted = 0

    while True:
        in_e = defaultdict(list)
        out_e = defaultdict(list)
        for idx, e in enumerate(edges):
            out_e[e["u"]].append(idx)
            in_e[e["v"]].append(idx)

        merged_once = False
        for nid, nd in list(node_by_id.items()):
            if nd["is_hub"]:
                continue
            if len(in_e[nid]) == 1 and len(out_e[nid]) == 1:
                i1, i2 = in_e[nid][0], out_e[nid][0]
                if i1 == i2:
                    continue
                e1, e2 = edges[i1], edges[i2]
                if (
                    e1["kind"] == "piste"
                    and e2["kind"] == "piste"
                    and e1["piste_id"] == e2["piste_id"]
                    and e1["u"] != e2["v"]
                ):
                    new_p = e1["p"] + e2["p"][1:]
                    l2d = round(e1["length_m"] + e2["length_m"])
                    l3d = round(e1["length_3d_m"] + e2["length_3d_m"])
                    drop = (
                        round(e1["elev_drop_m"] + e2["elev_drop_m"], 1)
                        if (e1["elev_drop_m"] is not None and e2["elev_drop_m"] is not None)
                        else None
                    )
                    merged = {
                        **e1,
                        "u": e1["u"],
                        "v": e2["v"],
                        "length_m": l2d,
                        "length_3d_m": l3d,
                        "elev_drop_m": drop,
                        "weight": round(e1["weight"] + e2["weight"], 2),
                        "required": e1["required"] or e2["required"],
                        "p": new_p,
                    }
                    hi, lo = max(i1, i2), min(i1, i2)
                    edges[lo] = merged
                    edges.pop(hi)
                    del node_by_id[nid]
                    contracted += 1
                    merged_once = True
                    break
        if not merged_once:
            break

    remaining_nodes = sorted(node_by_id.values(), key=lambda n: n["id"])
    old_to_new = {n["id"]: new_id for new_id, n in enumerate(remaining_nodes)}
    for n in remaining_nodes:
        n["id"] = old_to_new[n["id"]]
    for e in edges:
        e["u"] = old_to_new[e["u"]]
        e["v"] = old_to_new[e["v"]]

    if verbose:
        print(f"Contraction pistes hachées : {contracted} nœuds (1,1) fusionnés.")
    return remaining_nodes, edges


# ============================================================
# CONSTRUCTION PRINCIPALE (RÉUTILISABLE POUR TESTS DE ROBUSTESSE)
# ============================================================
def build_graph(
    hub_radius_m=HUB_RADIUS_M,
    junction_radius_m=JUNCTION_RADIUS_M,
    hub_pass_through_m=HUB_PASS_THROUGH_M,
    min_req_named_m=MIN_REQ_NAMED_M,
    min_req_unnamed_m=MIN_REQ_UNNAMED_M,
    use_swisstopo_altitude=USE_SWISSTOPO_ALTITUDE,
    save_files=True,
    verbose=True,
):
    if verbose:
        print(f"Lecture de la source : {HTML_IN}")
    html = HTML_IN.read_text(encoding="utf-8")
    RUNS = json.loads(re.search(r"const RUNS\s*=\s*(\[.*?\]);", html, re.S).group(1))
    LIFTS = json.loads(re.search(r"const LIFTS\s*=\s*(\[.*?\]);", html, re.S).group(1))

    LIFTS = [l for l in LIFTS if l["t"] != "Tapis roulant"]
    u_lift = 0
    for lf in LIFTS:
        raw = (lf.get("n") or "").strip()
        if not raw or raw.lower() == "sans nom":
            u_lift += 1
            lf["n"] = f"Remontée Sans Nom {u_lift}"
        else:
            lf["n"] = LIFT_ALIASES.get(raw, raw)

    u_run = 0
    for r in RUNS:
        if r.get("id") in REVERSED_OSM_IDS:
            r["p"] = list(reversed(r["p"]))
        raw = (r.get("n") or "").strip()
        if not raw or raw.lower() == "sans nom":
            u_run += 1
            r["n"] = f"Piste Sans Nom {u_run}"
            r["is_unnamed"] = True
        else:
            r["n"] = PISTE_ALIASES.get(raw, raw)
            r["is_unnamed"] = False
        r["piste_id"] = f"{r['n']}|{r['c']}"

    alt_cache = fetch_altitudes_for_polylines(
        [r["p"] for r in RUNS], use_swisstopo=use_swisstopo_altitude, verbose=verbose
    )
    auto_reversed = []
    if use_swisstopo_altitude:
        for r in RUNS:
            _, _, z_s, z_e, _ = compute_3d_metrics(r["p"], alt_cache)
            if z_s is not None and z_e is not None and (z_s < z_e - AUTO_REVERSE_THRESHOLD_M):
                r["p"] = list(reversed(r["p"]))
                auto_reversed.append((r["n"], r.get("id"), z_s, z_e))
        if verbose and auto_reversed:
            print(f"Détection altimétrique : {len(auto_reversed)} piste(s) OSM inversée(s) retournée(s) :")
            for nm, oid, zs, ze in auto_reversed[:15]:
                print(f"  - {nm} (OSM {oid}) : {zs} m -> {ze} m")

    total_len_by_piste = Counter()
    for r in RUNS:
        total_len_by_piste[r["piste_id"]] += poly_len_2d(r["p"])

    nodes, station_to_node = build_hubs_barycenters(LIFTS, hub_radius_m=hub_radius_m)
    split_runs = split_runs_at_junctions_and_hubs(
        RUNS, nodes, hub_radius_m=hub_radius_m, hub_pass_through_m=hub_pass_through_m, verbose=verbose
    )

    long_snaps = []

    def get_or_create_junction(pt):
        best_id, best_d = None, float("inf")
        for nd in nodes:
            d = haversine_m(pt, (nd["lat"], nd["lon"]))
            limit = hub_radius_m if nd["is_hub"] else junction_radius_m
            if d < limit and d < best_d:
                best_d, best_id = d, nd["id"]
        if best_id is not None:
            return best_id, best_d
        nid = len(nodes)
        nodes.append({
            "id": nid, "lat": round(pt[0], 6), "lon": round(pt[1], 6),
            "label": "", "is_hub": False,
        })
        return nid, 0.0

    edges = []

    for idx, lf in enumerate(LIFTS):
        u = station_to_node[(idx, "start")]
        v = station_to_node[(idx, "end")]
        if u == v:
            continue
        speed = LIFT_SPEED_MS.get(lf["t"], 4.0)
        ride_min = round((lf["l_m"] / speed) / 60.0, 2)
        t_min = round(ride_min + WAIT_LIFT_MIN, 2)
        p_up = snap_polyline(lf["p"], nodes[u], nodes[v])
        edges.append({
            "u": u, "v": v, "kind": "lift", "name": lf["n"], "cat": lf["t"],
            "piste_id": f"lift|{lf['n']}",
            "length_m": lf["l_m"], "length_3d_m": lf["l_m"], "elev_drop_m": None,
            "ride_min": ride_min, "weight": t_min, "required": False, "p": p_up,
        })
        if lf["t"] in ("Télécabine", "Téléphérique"):
            edges.append({
                "u": v, "v": u, "kind": "lift_down", "name": f"{lf['n']} (descente)", "cat": lf["t"],
                "piste_id": f"lift_down|{lf['n']}",
                "length_m": lf["l_m"], "length_3d_m": lf["l_m"], "elev_drop_m": None,
                "ride_min": ride_min, "weight": t_min, "required": False, "p": list(reversed(p_up)),
            })

    for r in split_runs:
        u, du = get_or_create_junction(r["p"][0])
        v, dv = get_or_create_junction(r["p"][-1])
        if u == v:
            continue
        if du >= WARN_SNAP_M:
            long_snaps.append((r["n"], "départ", round(du), u, nodes[u]["label"]))
        if dv >= WARN_SNAP_M:
            long_snaps.append((r["n"], "arrivée", round(dv), v, nodes[v]["label"]))

        l2d, l3d, _, _, drop = compute_3d_metrics(r["p"], alt_cache)
        tot_l = round(total_len_by_piste[r["piste_id"]])
        req = (tot_l >= min_req_unnamed_m) if r["is_unnamed"] else (tot_l >= min_req_named_m)
        t_min = ski_time_min(l2d, l3d, drop, r["c"])
        p_snap = snap_polyline(r["p"], nodes[u], nodes[v])

        edges.append({
            "u": u, "v": v, "kind": "piste", "name": r["n"], "cat": r["c"],
            "piste_id": r["piste_id"],
            "is_unnamed": r["is_unnamed"],
            "piste_total_len_m": tot_l,
            "length_m": round(l2d), "length_3d_m": round(l3d), "elev_drop_m": drop,
            "ride_min": t_min, "weight": t_min, "required": req, "p": p_snap,
        })

    nodes, edges = contract_split_pistes(nodes, edges, verbose=verbose)

    n_carrefour = min(nodes, key=lambda nd: haversine_m((nd["lat"], nd["lon"]), (46.10187, 7.242144)))["id"]
    n_esserts = min(nodes, key=lambda nd: haversine_m((nd["lat"], nd["lon"]), (46.103839, 7.239869)))["id"]
    if n_carrefour != n_esserts:
        p1 = [nodes[n_carrefour]["lat"], nodes[n_carrefour]["lon"]]
        p2 = [nodes[n_esserts]["lat"], nodes[n_esserts]["lon"]]
        dist = round(haversine_m(p1, p2))
        edges.append({
            "u": n_carrefour, "v": n_esserts, "kind": "link",
            "name": "Navette/Marche Carrefour -> Les Esserts", "cat": "navette",
            "piste_id": "link|savoleyres",
            "length_m": dist, "length_3d_m": dist, "elev_drop_m": 0.0,
            "ride_min": 5.0, "weight": 5.0, "required": False, "p": [p1, p2],
        })

    G_full = nx.MultiDiGraph()
    for nd in nodes:
        G_full.add_node(nd["id"], **nd)
    for idx, e in enumerate(edges):
        e["eid"] = idx
        G_full.add_edge(e["u"], e["v"], key=idx, **e)

    sccs = sorted(nx.strongly_connected_components(G_full), key=len, reverse=True)
    node_to_scc = {}
    for scc_idx, comp in enumerate(sccs, start=1):
        for nid in comp:
            node_to_scc[nid] = scc_idx

    for nd in nodes:
        nd["scc"] = node_to_scc[nd["id"]]
        nd["in_deg"] = G_full.in_degree(nd["id"])
        nd["out_deg"] = G_full.out_degree(nd["id"])
        if not nd["label"]:
            nd["label"] = f"Jonction {nd['id']}"

    main_scc = sccs[0]
    start_node = min(
        main_scc,
        key=lambda i: haversine_m((nodes[i]["lat"], nodes[i]["lon"]), (46.0935, 7.2337)),
    )

    pistes_scc1 = {
        e["piste_id"] for e in edges
        if e["kind"] == "piste" and e["required"] and e["u"] in main_scc and e["v"] in main_scc
    }

    data = {
        "params": {
            "source_html": str(HTML_IN),
            "hub_radius_m": hub_radius_m,
            "junction_radius_m": junction_radius_m,
            "hub_pass_through_m": hub_pass_through_m,
            "min_req_named_m": min_req_named_m,
            "min_req_unnamed_m": min_req_unnamed_m,
            "wait_lift_min": WAIT_LIFT_MIN,
            "use_swisstopo_altitude": use_swisstopo_altitude,
            "auto_reversed_count": len(auto_reversed),
            "unique_req_pistes_scc1": len(pistes_scc1),
        },
        "start_node": start_node,
        "nodes": nodes,
        "edges": edges,
    }

    if save_files:
        GRAPH_JSON_OUT.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        pistes_all = [e for e in edges if e["kind"] == "piste"]
        pistes_scc1_all = [e for e in pistes_all if e["u"] in main_scc and e["v"] in main_scc]
        pistes_scc1_req = [e for e in pistes_scc1_all if e["required"]]
        pistes_scc1_opt = [e for e in pistes_scc1_all if not e["required"]]
        pistes_hors_scc1 = [e for e in pistes_all if not (e["u"] in main_scc and e["v"] in main_scc)]

        km3d = lambda lst: sum(e.get("length_3d_m", e["length_m"]) for e in lst) / 1000.0
        km2d = lambda lst: sum(e["length_m"] for e in lst) / 1000.0

        print("\n=== LONGUEUR TOTALE DES PISTES ===")
        print(f"  Toutes pistes (graphe complet) : {km3d(pistes_all):.1f} km (3D) | {km2d(pistes_all):.1f} km (2D)")
        print(f"  - SCC 1 obligatoires           : {km3d(pistes_scc1_req):.1f} km (3D) | {km2d(pistes_scc1_req):.1f} km (2D)")
        print(f"  - SCC 1 optionnelles           : {km3d(pistes_scc1_opt):.1f} km (3D) | {km2d(pistes_scc1_opt):.1f} km (2D)")
        print(f"  - Hors SCC 1 (isolées/retours) : {km3d(pistes_hors_scc1):.1f} km (3D) | {km2d(pistes_hors_scc1):.1f} km (2D)")
        export_html_graph(data, HTML_GRAPH_OUT)

    if verbose:
        print("\n=== COMPOSANTES FORTEMENT CONNEXES ===")
        for idx, comp in enumerate(sccs[:6], start=1):
            lifts_c = sorted({e["name"] for e in edges if e["kind"] == "lift" and e["u"] in comp and e["v"] in comp})
            print(f"  SCC {idx} : {len(comp):3d} nœuds | {len(lifts_c):2d} remontées | ex: {lifts_c[:5]}")
        out_scc1 = [n for n in nodes if n["scc"] != 1]
        print(f"\nNœuds hors SCC 1 : {len(out_scc1)} | Pistes logiques obligatoires (SCC 1) : {len(pistes_scc1)}")
        print(f"Départ (Médran)  : Nœud {start_node} ({nodes[start_node]['label']})")
        print(f"\n=== RACCORDS > {WARN_SNAP_M} m : {len(long_snaps)} ===")
        for name, side, dist_m, nid, lbl in sorted(long_snaps, key=lambda x: -x[2])[:15]:
            print(f"  - {name:30s} ({side:7s}) -> Nœud {nid:3d} ({lbl}) : {dist_m} m")
        if save_files:
            print(f"\nGraphe JSON sauvegardé : {GRAPH_JSON_OUT}")
            print(f"Carte HTML générée     : {HTML_GRAPH_OUT}")

    return data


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
h2{margin:0 0 8px;font-size:24px}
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
const DATA = __PAYLOAD__;
const NODE_BY_ID = Object.fromEntries(DATA.nodes.map(n => [n.id, n]));
const COLS = {blue:'#1f5fd6', novice:'#22c55e', red:'#dc2626', black:'#111827', freeride:'#eab308', unknown:'#64748b'};

const gris = L.tileLayer('https://wmts.geo.admin.ch/1.0.0/ch.swisstopo.pixelkarte-grau/default/current/3857/{z}/{x}/{y}.jpeg',{maxZoom:17,attribution:'© swisstopo'});
const couleur = L.tileLayer('https://wmts.geo.admin.ch/1.0.0/ch.swisstopo.pixelkarte-farbe/default/current/3857/{z}/{x}/{y}.jpeg',{maxZoom:17,attribution:'© swisstopo'});
const map = L.map('map',{layers:[gris],preferCanvas:true});
L.control.layers({'Swisstopo gris':gris,'Swisstopo couleur':couleur},null,{collapsed:true}).addTo(map);
L.control.scale({imperial:false}).addTo(map);

const info = document.getElementById('info');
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

  DATA.edges.forEach(e => {
    if (e.kind === 'lift_down') return;
    const nu = NODE_BY_ID[e.u], nv = NODE_BY_ID[e.v];
    if (!nu || !nv) return;
    if (onlyScc1 && (nu.scc !== 1 || nv.scc !== 1)) return;
    if (e.kind === 'piste' && !e.required && !showOpt) return;

    const color = e.kind === 'piste' ? (COLS[e.cat] || '#64748b') : (e.kind === 'link' ? '#9333ea' : '#0f172a');
    const dash = e.kind === 'piste' ? (e.required ? null : '4 5') : '6 6';
    const weight = e.kind === 'piste' ? (e.required ? 3.2 : 2) : 2.5;
    const line = L.polyline(e.p, {color, weight, dashArray: dash, opacity: 0.9}).addTo(layerEdges);
    const dropTxt = (e.elev_drop_m !== null && e.elev_drop_m !== undefined) ? ` · Δz ${e.elev_drop_m} m` : '';
    line.bindTooltip(`<b>${e.name}</b> (${e.cat})<br>${e.length_3d_m} m (3D)${dropTxt} · ${e.weight} min · ${e.required ? 'Obligatoire' : 'Optionnel'}`, {sticky:true});
    line.on('mouseover', () => info.textContent = `${e.name} (${e.u} → ${e.v}) : ${e.length_3d_m} m${dropTxt} · ${e.weight} min`);
    if (showArrows) arrowAtMidpoint(e.p, color).addTo(layerArrows);
  });

  if (showNodes) {
    DATA.nodes.forEach(n => {
      if (onlyScc1 && n.scc !== 1) return;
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
  }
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


if __name__ == "__main__":
    build_graph()