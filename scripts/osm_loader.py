import json
import math
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
OSM_CACHE_FILE = DATA_DIR / "osm_4vallees_cache.json"

# Boîte englobante des 4 Vallées : (sud, ouest, nord, est)
BBOX_4VALLEES = (46.040, 7.175, 46.202, 7.400)

OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
]

DIFFICULTY_MAP = {
    "novice": "novice",
    "easy": "blue",
    "intermediate": "red",
    "advanced": "black",
    "freeride": "freeride",
    "extreme": "freeride",
}

AERIALWAY_MAP = {
    "cable_car": "Téléphérique",
    "funitel": "Téléphérique",
    "gondola": "Télécabine",
    "mixed_lift": "Télémixte",
    "chair_lift": "Télésiège",
    "drag_lift": "Téléski",
    "t-bar": "Téléski",
    "j-bar": "Téléski",
    "platter": "Téléski",
    "rope_tow": "Téléski",
}

EXCLUDED_AERIALWAY = {"magic_carpet", "goods", "zip_line", "station", "pylon", "canopy"}
EXCLUDED_LIFT_KEYWORDS = ("fionnay", "lourtier", "dixence", "lac des dix", "prafleuri","riddes","isérables")


def _haversine_m(p1, p2):
    R = 6371000.0
    lat1, lon1 = math.radians(p1[0]), math.radians(p1[1])
    lat2, lon2 = math.radians(p2[0]), math.radians(p2[1])
    a = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * R * math.asin(math.sqrt(min(1.0, a)))


def _poly_len_m(pts):
    return sum(_haversine_m(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


def _parse_osm_duration_min(val):
    """Parse le tag OSM `aerialway:duration` ou `duration` (ex: '5', '04:50', '00:06:10')."""
    if not val:
        return None
    s = str(val).strip().lower().replace(",", ".")
    try:
        if ":" in s:
            parts = [float(x) for x in s.split(":")]
            if len(parts) == 2:
                m, sec = parts
                mins = m + sec / 60.0
            elif len(parts) == 3:
                h, m, sec = parts
                mins = h * 60.0 + m + sec / 60.0
            else:
                return None
        else:
            s_num = s.replace("min", "").replace("m", "").strip()
            mins = float(s_num)
        return round(mins, 2) if 0.4 <= mins <= 25.0 else None
    except ValueError:
        return None


def _is_inactive(tags):
    for k in ("disused", "abandoned", "proposed", "construction", "razed", "demolished"):
        if tags.get(k) in ("yes", "true", "1"):
            return True
    if tags.get("lifecycle") in ("disused", "abandoned", "proposed", "construction"):
        return True
    if tags.get("access") == "no" and tags.get("piste:type") != "downhill":
        return True
    return False


def _merge_directed_chains(items, key_fn, forbidden_node_ids=None):
    """Fusionne bout à bout les ways OSM consécutifs de degré (1,1) partageant la même clé."""
    forbidden = forbidden_node_ids or set()
    by_key = defaultdict(list)
    for it in items:
        by_key[key_fn(it)].append(it)

    merged_all = []
    for _, grp in by_key.items():
        if len(grp) == 1:
            merged_all.append(grp[0])
            continue

        out_map = defaultdict(list)
        in_map = defaultdict(list)
        for idx, it in enumerate(grp):
            out_map[it["_nids"][0]].append(idx)
            in_map[it["_nids"][-1]].append(idx)

        used = set()
        for idx in range(len(grp)):
            if idx in used:
                continue
            start_nid = grp[idx]["_nids"][0]
            if (
                start_nid not in forbidden
                and len(in_map[start_nid]) == 1
                and len(out_map[start_nid]) == 1
                and in_map[start_nid][0] != idx
            ):
                continue

            chain = [idx]
            used.add(idx)
            cur = idx
            while True:
                end_nid = grp[cur]["_nids"][-1]
                if (
                    end_nid in forbidden
                    or len(in_map[end_nid]) != 1
                    or len(out_map[end_nid]) != 1
                ):
                    break
                nxt = out_map[end_nid][0]
                if nxt in used:
                    break
                chain.append(nxt)
                used.add(nxt)
                cur = nxt

            if len(chain) == 1:
                merged_all.append(grp[chain[0]])
            else:
                base = dict(grp[chain[0]])
                pts = list(base["p"])
                nids = list(base["_nids"])
                osm_ids = list(base.get("osm_ids", [base["id"]]))
                for ci in chain[1:]:
                    pts.extend(grp[ci]["p"][1:])
                    nids.extend(grp[ci]["_nids"][1:])
                    osm_ids.extend(grp[ci].get("osm_ids", [grp[ci]["id"]]))
                base["p"] = pts
                base["_nids"] = nids
                base["osm_ids"] = osm_ids
                merged_all.append(base)

        for idx in range(len(grp)):
            if idx not in used:
                merged_all.append(grp[idx])

    return merged_all


def fetch_overpass_raw(bbox=BBOX_4VALLEES, timeout_s=60):
    s, w, n, e = bbox
    query = f"""[out:json][timeout:{timeout_s}];
(
  way["piste:type"="downhill"]({s},{w},{n},{e});
  way["aerialway"~"^(cable_car|funitel|gondola|mixed_lift|chair_lift|drag_lift|t-bar|j-bar|platter|rope_tow)$"]({s},{w},{n},{e});
  node["aerialway"="station"]({s},{w},{n},{e});
);
out body;
>;
out skel qt;"""

    payload = urllib.parse.urlencode({"data": query}).encode("utf-8")
    last_err = None
    for url in OVERPASS_ENDPOINTS:
        try:
            req = urllib.request.Request(
                url,
                data=payload,
                headers={"User-Agent": "LINMA1691-4ValleesGraph/1.0"},
            )
            with urllib.request.urlopen(req, timeout=timeout_s + 15) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            last_err = f"{url}: {exc}"
    raise RuntimeError(f"Échec du téléchargement Overpass sur tous les miroirs ({last_err})")


def parse_overpass_response(raw_json):
    nodes = {}
    station_nids = set()
    ways = []

    for el in raw_json.get("elements", []):
        etype = el.get("type")
        if etype == "node":
            nodes[el["id"]] = [round(el["lat"], 6), round(el["lon"], 6)]
            if el.get("tags", {}).get("aerialway") == "station":
                station_nids.add(el["id"])
        elif etype == "way":
            ways.append(el)

    raw_runs = []
    raw_lifts = []
    piste_node_use = Counter()

    for way in ways:
        tags = way.get("tags", {})
        if _is_inactive(tags):
            continue
        nids = way.get("nodes", [])
        pts = [nodes[nid] for nid in nids if nid in nodes]
        if len(pts) < 2:
            continue

        # 1. Pistes de ski alpin (hors polygones fermés / snowparks)
        if tags.get("piste:type") == "downhill":
            if tags.get("area") == "yes" or nids[0] == nids[-1]:
                continue
            diff = (tags.get("piste:difficulty") or "").strip().lower()
            cat = DIFFICULTY_MAP.get(diff, "unknown")
            name = (tags.get("name") or tags.get("piste:name") or "").strip()
            raw_runs.append({
                "id": way["id"],
                "osm_ids": [way["id"]],
                "n": name or "Sans nom",
                "c": cat,
                "grooming": (tags.get("piste:grooming") or "").strip().lower() or None,
                "l": round(_poly_len_m(pts)),
                "p": pts,
                "_nids": nids,
            })
            for nid in nids:
                piste_node_use[nid] += 1

        # 2. Remontées mécaniques skiables actives (hors installations hors domaine)
        aw = (tags.get("aerialway") or "").strip().lower()
        if aw and aw not in EXCLUDED_AERIALWAY and aw in AERIALWAY_MAP:
            name = (tags.get("name") or "").strip()
            if tags.get("access") == "private" or tags.get("usage") == "industrial":
                continue
            if any(k in name.lower() for k in EXCLUDED_LIFT_KEYWORDS):
                continue
            ltype = AERIALWAY_MAP[aw]
            if "funispace" in name.lower():
                ltype = "Téléphérique"
            dur = _parse_osm_duration_min(tags.get("aerialway:duration") or tags.get("duration"))
            det_tag = (tags.get("aerialway:detachable") or "").strip().lower()
            detachable = True if det_tag == "yes" else (False if det_tag == "no" else None)
            raw_lifts.append({
                "id": way["id"],
                "osm_ids": [way["id"]],
                "n": name or "Sans nom",
                "t": ltype,
                "l_m": round(_poly_len_m(pts)),
                "r_m": None,
                "duration_min": dur,
                "detachable": detachable,
                "p": pts,
                "_nids": nids,
            })

    # Fusion bout à bout des micro-tronçons OSM (y compris pistes sans nom de même couleur)
    junction_nids = {nid for nid, cnt in piste_node_use.items() if cnt >= 2}
    multi_piste_nids = {nid for nid, cnt in piste_node_use.items() if cnt > 2}

    runs = _merge_directed_chains(
        raw_runs,
        key_fn=lambda r: (r["n"], r["c"]),
        forbidden_node_ids=multi_piste_nids | station_nids,
    )
    lifts = _merge_directed_chains(
        raw_lifts,
        key_fn=lambda lf: (lf["n"], lf["t"]) if lf["n"] != "Sans nom" else ("__unnamed__", lf["id"]),
        forbidden_node_ids=station_nids | junction_nids,
    )

    for item in runs:
        item["l"] = round(_poly_len_m(item["p"]))
        item.pop("_nids", None)
    for item in lifts:
        item["l_m"] = round(_poly_len_m(item["p"]))
        item.pop("_nids", None)

    return runs, lifts


def load_osm_4vallees(force_refresh=False, cache_path=OSM_CACHE_FILE, verbose=True):
    """Charge les pistes et remontées 100 % OSM depuis le cache local (télécharge 1 seule fois)."""
    cache_path = Path(cache_path)
    if cache_path.exists() and not force_refresh:
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
        if verbose:
            print(
                f"Données OSM chargées depuis le cache local ({cache_path.name}) : "
                f"{len(cached['runs'])} pistes, {len(cached['lifts'])} remontées."
            )
        return cached["runs"], cached["lifts"]

    if verbose:
        print("Téléchargement unique des 4 Vallées depuis OpenStreetMap (Overpass API)...")
    raw = fetch_overpass_raw()
    runs, lifts = parse_overpass_response(raw)
    payload = {
        "source": "OpenStreetMap (Overpass API)",
        "bbox": list(BBOX_4VALLEES),
        "runs": runs,
        "lifts": lifts,
    }
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    if verbose:
        print(
            f"  -> {len(runs)} tronçons de pistes et {len(lifts)} remontées enregistrés dans {cache_path.name}."
        )
    return runs, lifts


if __name__ == "__main__":
    load_osm_4vallees(force_refresh=True, verbose=True)