import json
import math
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import unicodedata

import networkx as nx

from export_html import export_html_graph
from osm_loader import OSM_CACHE_FILE, load_osm_4vallees

# ============================================================
# PARAMÈTRES PAR DÉFAUT DE CONSTRUCTION DU GRAPHE (100 % OSM)
# ============================================================
ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
HTML_DIR = ROOT_DIR / "html"

GRAPH_JSON_OUT = DATA_DIR / "graphe_4vallees.json"
HTML_GRAPH_OUT = HTML_DIR / "plan_4vallees_graphe.html"
ALT_CACHE_FILE = DATA_DIR / "altitudes_cache.json"

HUB_RADIUS_M = 135          # Fusion des gares de remontées
JUNCTION_RADIUS_M = 45      # Fusion des jonctions de pistes seules
HUB_PASS_THROUGH_M = 30.0   # Seuil de découpage d'une piste passant près d'un hub
WARN_SNAP_M = 70            # Seuil d'alerte console pour les longs raccords

MIN_REQ_NAMED_M = 120       # Longueur totale piste nommée < 120 m -> optionnelle
MIN_REQ_UNNAMED_M = 300     # Longueur totale piste sans nom < 300 m -> optionnelle
WAIT_LIFT_MIN = 3.0         # Temps d'attente de base (modulable dans scenarios.py)

USE_SWISSTOPO_ALTITUDE = True   # True : interroge swissALTI3D (avec cache local)
USE_REAL_LIFT_TIMES = True      # True : durées OSM/officielles & longueur câble 3D
SWISSTOPO_WORKERS = 8           # Requêtes parallèles vers api3.geo.admin.ch
AUTO_REVERSE_THRESHOLD_M = 5.0  # Retourne un tronçon OSM si pente inversée > 5 m

REVERSED_OSM_IDS = {314117011}

SPEED_KMH = {
    "blue": 28.0,
    "novice": 20.0,
    "red": 32.0,
    "black": 30.0,
    "freeride": 18.0,
    "unknown": 25.0,
}

# Vitesses forfaitaires historiques (utilisées uniquement si use_real_lift_times=False)
LEGACY_LIFT_SPEED_MS = {
    "Téléphérique": 8.0,
    "Télécabine": 5.5,
    "Télémixte": 5.5,
    "Télésiège": 4.5,
    "Téléski": 3.0,
}

# Durées réelles hors attente (en minutes) issues des fiches techniques officielles
VERIFIED_LIFT_RIDE_MIN = {
    ("Funispace", "Téléphérique"): 4.83,                   # Funitel 30p, 1561 m, 6 m/s (4:50)
    ("Tortin - Col des Gentianes", "Téléphérique"): 6.17,  # TPH 115p, 3328 m, 10 m/s (6:10)
    ("Jumbo", "Téléphérique"): 5.00,                       # TPH 150p, 2505 m, 10 m/s (5:00)
    ("Mont-Fort", "Téléphérique"): 4.20,                   # TPH 45p, 1425 m, 8 m/s (4,2 min)
    ("Mont-Gelé", "Téléphérique"): 1.67,                   # TPH 45p (2017), 871 m, 10 m/s (1:40)
    ("Châble - Verbier", "Télécabine"): 7.58,              # TC4 (2001), 2336 m, 5 m/s (7:35)
    ("Médran 4", "Télécabine"): 4.33,                      # Barnes Line TC10 (2021), 1431 m, 6 m/s (4:20)
    ("Médran 2", "Télécabine"): 5.80,                      # TC4 (2001), 1650 m, 5 m/s
    ("Les Esserts-Les Planards", "Télécabine"): 3.80,      # TC10 (2026), 1265 m, 6 m/s (3:48)
    ("TMX Savoleyres", "Télésiège"): 5.48,                 # Télémixte Planards-Savoleyres (2025), 1440 m (5:29)
    ("TMX Savoleyres", "Télémixte"): 5.48,
    ("Prarion-Plan-du-Fou", "Télécabine"): 5.00,           # TC8 (2019), 1610 m, 6 m/s (5:00)
    ("TSCD6/10 Prarion Telemixt", "Télésiège"): 4.33,      # Télémixte Prarion-Tracouet (2024), 1443 m (4:20)
    ("TSCD6/10 Prarion Telemixt", "Télémixte"): 4.33,
    ("Piste de l'Ours", "Télécabine"): 6.00,               # TC10 Mayens de l'Ours (2016), 1988 m, 6 m/s (6:00)
    ("Siviez", "Télécabine"): 5.67,                        # TC8 Novelly, 6 m/s (5:40)
    ("Pasay", "Télésiège"): 5.00,                          # TSD6 Moay Pasay (2022), 1485 m, 6 m/s (5:00)
    ("Lac des Vaux 1", "Télésiège"): 2.17,                 # TSD4 (1999), 599 m, 5 m/s (2:10)
    ("Les Masses", "Télésiège"): 4.33,                     # TSD4 (2013), 1190 m, 5 m/s (4:20)
    ("La Matze", "Télésiège"): 3.17,                       # Télémixte 6/10p (2023), 876 m, 5 m/s (3:10)
    ("La Matze", "Télémixte"): 3.17,
    ("Trabanta", "Télésiège"): 6.83,                       # TSD4, 4 m/s (6:50)
    ("Taillay", "Télésiège"): 6.50,                        # TSD4, 4 m/s (6:30)
    ("Tournelle", "Télésiège"): 7.50,                      # TSF2 pinces fixes (1997), 811 m, 2 m/s (7:30)
    ("Gentianes", "Téléski"): 3.83,                        # TK (2007), 2 m/s (3:50)
}

FIXED_GRIP_CHAIRLIFTS = {"Tournelle", "Les Etablons"}
SLOWER_5MS_GONDOLAS = {"Tracouet", "Châble - Verbier", "Médran 2"}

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
# GÉOMÉTRIE, DURÉES DES REMONTÉES & ALTITUDES SWISSTOPO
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


def compute_lift_ride_min(lf, use_real_lift_times=True):
    """Calcule la durée réelle de montée (hors file d'attente) et la longueur 3D du câble."""
    l2d = float(lf.get("l_m") or poly_len_2d(lf["p"]))
    rise = float(lf.get("r_m") or 0.0)
    l_cable = round(math.hypot(l2d, rise))

    if not use_real_lift_times:
        sp = LEGACY_LIFT_SPEED_MS.get(lf["t"], 4.0)
        return round((l2d / sp) / 60.0, 2), round(l2d), (round(rise, 1) if rise else None)

    name, ltype = lf["n"], lf["t"]
    # 1. Durée directe si publiée dans les tags OSM (aerialway:duration)
    if lf.get("duration_min") is not None:
        return round(float(lf["duration_min"]), 2), l_cable, (round(rise, 1) if rise else None)

    # 2. Fiches techniques vérifiées
    if name == "Chaux Express":
        ride = 3.02 if l2d < 835 else 3.65
        return ride, l_cable, (round(rise, 1) if rise else None)
    if (name, ltype) in VERIFIED_LIFT_RIDE_MIN:
        return VERIFIED_LIFT_RIDE_MIN[(name, ltype)], l_cable, (round(rise, 1) if rise else None)

    # 3. Loi mécanique sur longueur inclinée 3D + ralentissement en gare
    if ltype == "Télésiège":
        is_fixed = (lf.get("detachable") is False) or (name in FIXED_GRIP_CHAIRLIFTS)
        ride = (l_cable / 2.0) / 60.0 + 0.15 if is_fixed else (l_cable / 5.0) / 60.0 + 0.30
    elif ltype in ("Télécabine", "Télémixte"):
        v_ms = 5.0 if name in SLOWER_5MS_GONDOLAS else 6.0
        ride = (l_cable / v_ms) / 60.0 + 0.35
    elif ltype == "Téléphérique":
        ride = (l_cable / 9.0) / 60.0 + 0.60
    elif ltype == "Téléski":
        ride = (l_cable / 3.2) / 60.0 + 0.15
    else:
        ride = (l_cable / 4.5) / 60.0 + 0.25

    return round(ride, 2), l_cable, (round(rise, 1) if rise else None)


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
    ALT_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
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
            print(f"  -> {ok}/{len(to_fetch)} altitudes récupérées et mises en cache ({ALT_CACHE_FILE.name}).")
            if ok == 0 and first_err:
                print(f"  [Erreur swisstopo] {first_err}")
        if ok > 0:
            save_alt_cache(cache)
    elif verbose:
        print(f"Altitudes chargées depuis le cache local ({ALT_CACHE_FILE.name}).")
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
        n_pts = len(grp)
        lat = round(sum(s["lat"] for s in grp) / n_pts, 6)
        lon = round(sum(s["lon"] for s in grp) / n_pts, 6)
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


def simplify_parallel_and_contract(nodes, edges, verbose=True):
    """
    Nettoie jusqu'à point fixe les artefacts OSM sur les pistes :
      1) Supprime les arcs parallèles doublons (même (u, v) et même piste_id = nom|couleur,
         ou piste sans nom strictement parallèle à une piste de même couleur sur (u, v)).
         Les pistes distinctes (nom différent ou couleur différente) sont conservées.
      2) Contracte les nœuds non-hubs de degré (1, 1) intérieurs à une même piste.
    """
    node_by_id = {n["id"]: n for n in nodes}
    total_dedup = 0
    total_contract = 0

    def _pick_winner(idxs):
        # Priorité : piste damée ("classic") si renseigné, puis tracé le plus direct (court)
        return sorted(
            idxs,
            key=lambda i: (
                0 if edges[i].get("grooming") == "classic" else 1,
                edges[i].get("length_3d_m", edges[i]["length_m"]),
            ),
        )

    while True:
        changed = False

        # --- Étape 1 : Dédoublonnage des variantes parallèles sur le même (u, v) ---
        by_uv = defaultdict(list)
        for idx, e in enumerate(edges):
            if e["kind"] == "piste":
                by_uv[(e["u"], e["v"])].append(idx)

        to_remove = set()
        for (u, v), idxs in by_uv.items():
            if len(idxs) <= 1:
                continue

            # 1a) Même piste_id (même nom normalisé ET même couleur)
            by_pid = defaultdict(list)
            for idx in idxs:
                by_pid[edges[idx]["piste_id"]].append(idx)

            survivors = []
            for pid_idxs in by_pid.values():
                if len(pid_idxs) == 1:
                    survivors.append(pid_idxs[0])
                else:
                    ordered = _pick_winner(pid_idxs)
                    winner = ordered[0]
                    if any(edges[i]["required"] for i in ordered):
                        edges[winner]["required"] = True
                    survivors.append(winner)
                    to_remove.update(ordered[1:])

            # 1b) Variantes "Sans nom" strictement parallèles sur le même (u, v) et même couleur
            if len(survivors) > 1:
                by_cat = defaultdict(list)
                for idx in survivors:
                    by_cat[edges[idx]["cat"]].append(idx)
                for cat_idxs in by_cat.values():
                    if len(cat_idxs) <= 1:
                        continue
                    named = [i for i in cat_idxs if not edges[i].get("is_unnamed", False)]
                    unnamed = [i for i in cat_idxs if edges[i].get("is_unnamed", False)]
                    if named and unnamed:
                        to_remove.update(unnamed)
                    elif len(unnamed) > 1:
                        ordered = _pick_winner(unnamed)
                        winner = ordered[0]
                        if any(edges[i]["required"] for i in ordered):
                            edges[winner]["required"] = True
                        to_remove.update(ordered[1:])

        if to_remove:
            edges = [e for i, e in enumerate(edges) if i not in to_remove]
            total_dedup += len(to_remove)
            changed = True

        # --- Étape 2 : Contraction des nœuds (1, 1) non-hubs d'une même piste ---
        in_e = defaultdict(list)
        out_e = defaultdict(list)
        for idx, e in enumerate(edges):
            out_e[e["u"]].append(idx)
            in_e[e["v"]].append(idx)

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
                        "ride_min": round(e1["ride_min"] + e2["ride_min"], 2),
                        "weight": round(e1["weight"] + e2["weight"], 2),
                        "required": e1["required"] or e2["required"],
                        "p": new_p,
                    }
                    hi, lo = max(i1, i2), min(i1, i2)
                    edges[lo] = merged
                    edges.pop(hi)
                    del node_by_id[nid]
                    total_contract += 1
                    changed = True
                    break

        if not changed:
            break

    # Nettoyage des jonctions devenues isolées et réindexation contiguë 0..N-1
    used_nids = {e["u"] for e in edges} | {e["v"] for e in edges}
    remaining_nodes = sorted(
        [n for n in node_by_id.values() if n["id"] in used_nids or n["is_hub"]],
        key=lambda n: n["id"],
    )
    old_to_new = {n["id"]: new_id for new_id, n in enumerate(remaining_nodes)}
    for n in remaining_nodes:
        n["id"] = old_to_new[n["id"]]
    for e in edges:
        e["u"] = old_to_new[e["u"]]
        e["v"] = old_to_new[e["v"]]

    if verbose:
        print(
            f"Simplification topologique : {total_dedup} variante(s) parallèle(s) fusionnée(s), "
            f"{total_contract} nœuds (1,1) contractés."
        )
    return remaining_nodes, edges


def _norm_txt(s):
    return "".join(
        ch for ch in unicodedata.normalize("NFD", (s or "").lower())
        if unicodedata.category(ch) != "Mn"
    )


def _is_removed_run(r):
    nm = _norm_txt(r.get("n", ""))
    cat = r.get("c", "")
    # Ancien itinéraire du Créblet (n'existe plus)
    if "creblet" in nm:
        return True
    # Ancien(s) itinéraire(s) freeride du Plan du Fou (on garde la rouge et la noire damées)
    if cat == "freeride" and "plan du fou" in nm:
        return True
    return False

# ============================================================
# CONSTRUCTION PRINCIPALE (100 % OSM, RÉUTILISABLE POUR ROBUSTESSE)
# ============================================================
def build_graph(
    hub_radius_m=HUB_RADIUS_M,
    junction_radius_m=JUNCTION_RADIUS_M,
    hub_pass_through_m=HUB_PASS_THROUGH_M,
    min_req_named_m=MIN_REQ_NAMED_M,
    min_req_unnamed_m=MIN_REQ_UNNAMED_M,
    use_swisstopo_altitude=USE_SWISSTOPO_ALTITUDE,
    use_real_lift_times=USE_REAL_LIFT_TIMES,
    save_files=True,
    verbose=True,
):
    raw_runs, raw_lifts = load_osm_4vallees(verbose=verbose)
    RUNS = [
        dict(r, p=[list(pt) for pt in r["p"]])
        for r in raw_runs
        if not _is_removed_run(r)
    ]
    LIFTS = [dict(lf, p=[list(pt) for pt in lf["p"]]) for lf in raw_lifts if lf["t"] != "Tapis roulant"]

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
        run_ids = set(r.get("osm_ids") or [r.get("id")])
        if REVERSED_OSM_IDS.intersection(run_ids):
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

    # Altitudes swissALTI3D sur pistes ET extrémités des remontées
    polylines_for_alt = [r["p"] for r in RUNS] + [[lf["p"][0], lf["p"][-1]] for lf in LIFTS]
    alt_cache = fetch_altitudes_for_polylines(
        polylines_for_alt, use_swisstopo=use_swisstopo_altitude, verbose=verbose
    )

    auto_reversed = []
    auto_reversed_lifts = []
    if use_swisstopo_altitude:
        for r in RUNS:
            _, _, z_s, z_e, _ = compute_3d_metrics(r["p"], alt_cache)
            if z_s is not None and z_e is not None and (z_s < z_e - AUTO_REVERSE_THRESHOLD_M):
                r["p"] = list(reversed(r["p"]))
                auto_reversed.append((r["n"], r.get("id"), z_s, z_e))

        for lf in LIFTS:
            k_s = f"{lf['p'][0][0]:.5f},{lf['p'][0][1]:.5f}"
            k_e = f"{lf['p'][-1][0]:.5f},{lf['p'][-1][1]:.5f}"
            z_s, z_e = alt_cache.get(k_s), alt_cache.get(k_e)
            if z_s is not None and z_e is not None:
                if z_s > z_e + AUTO_REVERSE_THRESHOLD_M:
                    lf["p"] = list(reversed(lf["p"]))
                    z_s, z_e = z_e, z_s
                    auto_reversed_lifts.append((lf["n"], lf.get("id"), z_s, z_e))
                lf["r_m"] = round(max(0.0, z_e - z_s), 1)

        if verbose and auto_reversed:
            print(f"Détection altimétrique pistes : {len(auto_reversed)} piste(s) OSM inversée(s) retournée(s).")
        if verbose and auto_reversed_lifts:
            print(f"Détection altimétrique remontées : {len(auto_reversed_lifts)} remontée(s) OSM retournée(s).")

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
        ride_min, l_cable, rise_m = compute_lift_ride_min(
            lf, use_real_lift_times=use_real_lift_times
        )
        t_min = round(ride_min + WAIT_LIFT_MIN, 2)
        p_up = snap_polyline(lf["p"], nodes[u], nodes[v])
        edges.append({
            "u": u, "v": v, "kind": "lift", "name": lf["n"], "cat": lf["t"],
            "piste_id": f"lift|{lf['n']}",
            "length_m": lf["l_m"], "length_3d_m": l_cable, "elev_drop_m": rise_m,
            "ride_min": ride_min, "weight": t_min, "required": False, "p": p_up,
            
        })
        if lf["t"] in ("Télécabine", "Téléphérique", "Télémixte"):
            edges.append({
                "u": v, "v": u, "kind": "lift_down", "name": f"{lf['n']} (descente)", "cat": lf["t"],
                "piste_id": f"lift_down|{lf['n']}",
                "length_m": lf["l_m"], "length_3d_m": l_cable, "elev_drop_m": rise_m,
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
            "grooming": r.get("grooming"),
        })

    nodes, edges = simplify_parallel_and_contract(nodes, edges, verbose=verbose)
    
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

    # Liaison Skibus 12.374 + marche : fin de L'Eteygeon (Pralong) -> départ télésiège Les Masses (20 min)
    ETEYGEON_END = (46.12947, 7.38976)
    BAS_MASSES = (46.17769, 7.39471)

    n_eteygeon = min(nodes, key=lambda nd: haversine_m((nd["lat"], nd["lon"]), ETEYGEON_END))
    hub_nodes_only = [nd for nd in nodes if nd["is_hub"]]
    n_masses = min(hub_nodes_only, key=lambda nd: haversine_m((nd["lat"], nd["lon"]), BAS_MASSES))

    if (
        n_eteygeon["id"] != n_masses["id"]
        and haversine_m((n_eteygeon["lat"], n_eteygeon["lon"]), ETEYGEON_END) < 300.0
    ):
        p1 = [n_eteygeon["lat"], n_eteygeon["lon"]]
        p2 = [n_masses["lat"], n_masses["lon"]]
        dist = round(haversine_m(p1, p2))
        edges.append({
            "u": n_eteygeon["id"],
            "v": n_masses["id"],
            "kind": "link",
            "name": "Skibus 12.374 Fin L'Eteygeon -> Les Masses",
            "cat": "navette",
            "piste_id": "link|eteygeon_skibus",
            "length_m": dist,
            "length_3d_m": dist,
            "elev_drop_m": 0.0,
            "ride_min": 20.0,
            "weight": 20.0,
            "required": False,
            "p": [p1, p2],
        })

    # Liaison à pied : fin de l'Itinéraire Le Châble -> départ des télécabines du Châble (5 min)
    CHABLE_ITIN_END = (46.078413, 7.212887)
    BAS_CHABLE = (46.078615, 7.214593)

    hub_nodes_only = [nd for nd in nodes if nd["is_hub"]]
    n_bas_chable = min(
        hub_nodes_only,
        key=lambda nd: haversine_m((nd["lat"], nd["lon"]), BAS_CHABLE),
    )

    chable_itin_edges = [
        e for e in edges
        if e["kind"] == "piste"
        and "itineraire" in _norm_txt(e["name"])
        and "chable" in _norm_txt(e["name"])
    ]
    if chable_itin_edges:
        e_chable = min(
            chable_itin_edges,
            key=lambda e: haversine_m(
                (nodes[e["v"]]["lat"], nodes[e["v"]]["lon"]), CHABLE_ITIN_END
            ),
        )
        n_chable_end = nodes[e_chable["v"]]
    else:
        n_chable_end = min(
            nodes,
            key=lambda nd: haversine_m((nd["lat"], nd["lon"]), CHABLE_ITIN_END),
        )

    if (
        n_chable_end["id"] != n_bas_chable["id"]
        and haversine_m((n_chable_end["lat"], n_chable_end["lon"]), CHABLE_ITIN_END) < 300.0
    ):
        p1 = [n_chable_end["lat"], n_chable_end["lon"]]
        p2 = [n_bas_chable["lat"], n_bas_chable["lon"]]
        dist = round(haversine_m(p1, p2))
        edges.append({
            "u": n_chable_end["id"],
            "v": n_bas_chable["id"],
            "kind": "link",
            "name": "Marche Fin Itinéraire Le Châble -> Télécabines Le Châble",
            "cat": "navette",
            "piste_id": "link|chable_marche",
            "length_m": dist,
            "length_3d_m": dist,
            "elev_drop_m": 0.0,
            "ride_min": 5.0,
            "weight": 5.0,
            "required": False,
            "p": [p1, p2],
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
            "source_osm_cache": str(OSM_CACHE_FILE),
            "hub_radius_m": hub_radius_m,
            "junction_radius_m": junction_radius_m,
            "hub_pass_through_m": hub_pass_through_m,
            "min_req_named_m": min_req_named_m,
            "min_req_unnamed_m": min_req_unnamed_m,
            "wait_lift_min": WAIT_LIFT_MIN,
            "use_swisstopo_altitude": use_swisstopo_altitude,
            "use_real_lift_times": use_real_lift_times,
            "auto_reversed_count": len(auto_reversed),
            "auto_reversed_lifts_count": len(auto_reversed_lifts),
            "unique_req_pistes_scc1": len(pistes_scc1),
        },
        "start_node": start_node,
        "nodes": nodes,
        "edges": edges,
    }

    if save_files:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        HTML_DIR.mkdir(parents=True, exist_ok=True)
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
            print(f"\nGraphe JSON sauvegardé : {GRAPH_JSON_OUT.name}")
            print(f"Carte HTML générée     : {HTML_GRAPH_OUT.name}")

    return data


if __name__ == "__main__":
    build_graph()