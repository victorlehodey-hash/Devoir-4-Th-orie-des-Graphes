import io
import json
import math
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
import numpy as np
from PIL import Image

# ============================================================
# CHEMINS & PARAMÈTRES VISUELS
# ============================================================
ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
OUT_DIR = ROOT_DIR / "figures"

GRAPH_JSON = DATA_DIR / "graphe_4vallees.json"
SOL_JSON = DATA_DIR / "parcours_optimal_4vallees.json"

# Fond de carte Swisstopo (téléchargé 1 seule fois et mis en cache dans data/)
USE_BASEMAP = True
BASEMAP_STYLE = "gris"     # "gris" (pixelkarte-grau) ou "couleur" (pixelkarte-farbe)
BASEMAP_ZOOM = 13          # 13 = ~1500x1800 px (rapide & net), 14 = ultra-HD
BASEMAP_ALPHA = 0.42       # Opacité du fond (0.35–0.50 = relief lisible sans gêner le graphe)

FIG_W_PT, FIG_H_PT = 248.4, 237.6  # Taille exacte de la Figure 1 du rapport

PISTE_COLS = {
    "blue": "#1f5fd6",
    "novice": "#22c55e",
    "red": "#dc2626",
    "black": "#111827",
    "freeride": "#d97706",
    "unknown": "#64748b",
}

# Palette séquentielle bleue identique à parcours_optimal_4vallees.html
BLUE_HEAT = ["#e5e7eb", "#84b9f3", "#338ced", "#1b64be", "#0e3d7e"]
HEAT_WIDTHS = [0.55, 0.90, 1.30, 1.70, 2.20]

SECTOR_LABELS = [
    ("Médran (départ)", 46.0935, 7.2337, (-6, 3), "right"),
    ("Le Châble", 46.0785, 7.2145, (4, -2), "left"),
    ("Bruson", 46.0620, 7.2035, (4, 1), "left"),
    ("Les Ruinettes", 46.0970, 7.2590, (0, -7), "center"),
    ("Mont-Fort", 46.0803, 7.3132, (4, -1), "left"),
    ("Tortin", 46.1155, 7.3035, (4, -1), "left"),
    ("Siviez", 46.1355, 7.3130, (4, -1), "left"),
    ("Savoleyres", 46.1225, 7.2345, (4, -1), "left"),
    ("La Tzoumaz", 46.1455, 7.2340, (4, 2), "left"),
    ("Thyon", 46.1805, 7.3690, (-3, 4), "right"),
    ("Veysonnaz", 46.1955, 7.3450, (4, 2), "left"),
]


# ============================================================
# PROJECTION WEB MERCATOR (EPSG:3857) & FOND SWISSTOPO EN CACHE
# ============================================================
_R_MERC = 6378137.0
_ORIGIN_MERC = 20037508.342789244


def latlon_to_3857(lat, lon):
    x = _R_MERC * math.radians(lon)
    y = _R_MERC * math.log(math.tan(math.pi / 4.0 + math.radians(lat) / 2.0))
    return x, y


def merc3857_to_latlon(x, y):
    lon = math.degrees(x / _R_MERC)
    lat = math.degrees(2.0 * math.atan(math.exp(y / _R_MERC)) - math.pi / 2.0)
    return lat, lon


def _latlon_to_tile(lat, lon, z):
    n = 2 ** z
    xt = int((lon + 180.0) / 360.0 * n)
    lat_r = math.radians(lat)
    yt = int((1.0 - math.asinh(math.tan(lat_r)) / math.pi) / 2.0 * n)
    return xt, yt


def _tile_bounds_3857(xt, yt, z):
    span = (2.0 * _ORIGIN_MERC) / (2 ** z)
    xmin = -_ORIGIN_MERC + xt * span
    xmax = xmin + span
    ymax = _ORIGIN_MERC - yt * span
    ymin = ymax - span
    return xmin, xmax, ymin, ymax


def project_poly_3857(pts):
    xs, ys = [], []
    for lat, lon in pts:
        x, y = latlon_to_3857(lat, lon)
        xs.append(x)
        ys.append(y)
    return xs, ys


def edge_midpoint_3857(edge):
    pts = edge["p"]
    mid = pts[len(pts) // 2]
    return latlon_to_3857(mid[0], mid[1])


def compute_shared_extent_3857(gdata, scc1_set):
    """Calcule une emprise commune (xlo, xhi, ylo, yhi) aux deux cartes au ratio exact de la figure."""
    xs, ys = [], []
    for n in gdata["nodes"]:
        if n["id"] in scc1_set or (46.04 <= n["lat"] <= 46.205 and 7.18 <= n["lon"] <= 7.405):
            x, y = latlon_to_3857(n["lat"], n["lon"])
            xs.append(x)
            ys.append(y)

    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    dx, dy = xmax - xmin, ymax - ymin
    xlo, xhi = xmin - 0.08 * dx, xmax + 0.08 * dx
    ylo, yhi = ymin - 0.09 * dy, ymax + 0.07 * dy

    target_ratio = FIG_W_PT / FIG_H_PT
    cur_w, cur_h = xhi - xlo, yhi - ylo
    if cur_w / cur_h < target_ratio:
        extra = (cur_h * target_ratio - cur_w) / 2.0
        xlo -= extra
        xhi += extra
    else:
        extra = (cur_w / target_ratio - cur_h) / 2.0
        ylo -= extra
        yhi += extra
    return xlo, xhi, ylo, yhi


def load_or_fetch_swisstopo_basemap(extent_3857, style=BASEMAP_STYLE, z=BASEMAP_ZOOM):
    """Télécharge et assemble 1 seule fois les tuiles WMTS swisstopo dans data/."""
    if not USE_BASEMAP:
        return None, None

    xlo, xhi, ylo, yhi = extent_3857
    lat_s, lon_w = merc3857_to_latlon(xlo, ylo)
    lat_n, lon_e = merc3857_to_latlon(xhi, yhi)

    tx0, ty0 = _latlon_to_tile(lat_n, lon_w, z)
    tx1, ty1 = _latlon_to_tile(lat_s, lon_e, z)

    cache_img = DATA_DIR / f"basemap_swisstopo_{style}_z{z}.png"
    cache_meta = DATA_DIR / f"basemap_swisstopo_{style}_z{z}.json"

    if cache_img.exists() and cache_meta.exists():
        meta = json.loads(cache_meta.read_text(encoding="utf-8"))
        if meta.get("tiles") == [tx0, tx1, ty0, ty1]:
            return np.asarray(Image.open(cache_img).convert("RGB")), tuple(meta["extent"])

    layer = (
        "ch.swisstopo.pixelkarte-farbe"
        if style == "couleur"
        else "ch.swisstopo.pixelkarte-grau"
    )
    coords = [(tx, ty) for tx in range(tx0, tx1 + 1) for ty in range(ty0, ty1 + 1)]
    print(f"Téléchargement unique du fond de carte swisstopo ({style}, z={z}, {len(coords)} tuiles)...")

    def _fetch_tile(tx_ty):
        tx, ty = tx_ty
        url = f"https://wmts.geo.admin.ch/1.0.0/{layer}/default/current/3857/{z}/{tx}/{ty}.jpeg"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "LINMA1691-4ValleesGraph/1.0"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                img = Image.open(io.BytesIO(resp.read())).convert("RGB")
                return tx, ty, img
        except Exception:
            return tx, ty, None

    nx_t = tx1 - tx0 + 1
    ny_t = ty1 - ty0 + 1
    canvas = Image.new("RGB", (nx_t * 256, ny_t * 256), (255, 255, 255))
    ok = 0
    with ThreadPoolExecutor(max_workers=8) as ex:
        for tx, ty, tile_img in ex.map(_fetch_tile, coords):
            if tile_img is not None:
                canvas.paste(tile_img, ((tx - tx0) * 256, (ty - ty0) * 256))
                ok += 1

    if ok == 0:
        print("  [Avertissement] Impossible de charger les tuiles swisstopo : export sur fond blanc.")
        return None, None

    xmin_t, _, _, ymax_t = _tile_bounds_3857(tx0, ty0, z)
    _, xmax_t, ymin_t, _ = _tile_bounds_3857(tx1, ty1, z)
    tile_extent = (xmin_t, xmax_t, ymin_t, ymax_t)

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    canvas.save(cache_img, format="PNG", optimize=True)
    cache_meta.write_text(
        json.dumps({"tiles": [tx0, tx1, ty0, ty1], "extent": list(tile_extent)}),
        encoding="utf-8",
    )
    print(f"  -> {ok}/{len(coords)} tuiles assemblées et mises en cache ({cache_img.name}).")
    return np.asarray(canvas), tile_extent


# ============================================================
# ÉLÉMENTS COMMUNS (FOND, LABELS, BARRE D'ÉCHELLE)
# ============================================================
def _init_map_axes(extent_3857, basemap_img, basemap_extent):
    fig = plt.figure(figsize=(FIG_W_PT / 72.0, FIG_H_PT / 72.0), dpi=300)
    ax = fig.add_axes([0.005, 0.005, 0.99, 0.99])
    ax.set_aspect("equal")
    ax.axis("off")

    xlo, xhi, ylo, yhi = extent_3857
    if basemap_img is not None and basemap_extent is not None:
        ax.imshow(
            basemap_img,
            extent=basemap_extent,
            origin="upper",
            alpha=BASEMAP_ALPHA,
            interpolation="bilinear",
            zorder=0,
        )
        ax.text(
            0.015, 0.012, "© swisstopo",
            transform=ax.transAxes, fontsize=4.2, color="#4b5563",
            ha="left", va="bottom",
            bbox=dict(boxstyle="round,pad=0.10", fc="white", ec="none", alpha=0.65),
            zorder=12,
        )

    ax.set_xlim(xlo, xhi)
    ax.set_ylim(ylo, yhi)
    return fig, ax


def _draw_common_overlays(ax, extent_3857, start_nd):
    xlo, xhi, ylo, yhi = extent_3857

    # Étoile dorée sur Médran (départ & arrivée)
    sx, sy = latlon_to_3857(start_nd["lat"], start_nd["lon"])
    ax.scatter(
        [sx], [sy], marker="*", s=68,
        facecolor="#f59e0b", edgecolor="#111827", linewidths=0.8, zorder=10,
    )

    # Noms des principaux secteurs
    for lbl, lat, lon, (dx, dy), ha in SECTOR_LABELS:
        lx, ly = latlon_to_3857(lat, lon)
        ax.annotate(
            lbl, xy=(lx, ly), xytext=(dx, dy), textcoords="offset points",
            fontsize=5.3, color="#111827", ha=ha, va="center",
            bbox=dict(boxstyle="round,pad=0.12", fc="white", ec="none", alpha=0.78),
            zorder=9,
        )

    # Barre d'échelle exacte de 2 km (corrigée du facteur cos(lat) de Web Mercator)
    lat_mid, _ = merc3857_to_latlon((xlo + xhi) / 2.0, (ylo + yhi) / 2.0)
    bar_len = 2000.0 / math.cos(math.radians(lat_mid))
    x_bar_end = xhi - 0.035 * (xhi - xlo)
    x_bar_start = x_bar_end - bar_len
    y_bar = ylo + 0.045 * (yhi - ylo)

    ax.plot([x_bar_start, x_bar_end], [y_bar, y_bar], color="#111827", lw=1.6, zorder=11)
    ax.text(
        (x_bar_start + x_bar_end) / 2.0,
        y_bar + 0.016 * (yhi - ylo),
        "2 km",
        fontsize=5.4, ha="center", va="bottom", color="#111827",
        bbox=dict(boxstyle="round,pad=0.10", fc="white", ec="none", alpha=0.75),
        zorder=11,
    )


# ============================================================
# FIGURE 1a : GRAPHE ORIENTÉ DU DOMAINE
# ============================================================
def generate_graphe_pdf(gdata, scc1_set, extent_3857, basemap_img, basemap_extent, out_pdf):
    node_by_id = {n["id"]: n for n in gdata["nodes"]}
    fig, ax = _init_map_axes(extent_3857, basemap_img, basemap_extent)

    # 1. Arcs hors CFC principale (gris pointillé fin)
    for e in gdata["edges"]:
        if e["kind"] == "lift_down":
            continue
        if (e["u"] not in scc1_set) or (e["v"] not in scc1_set):
            xs, ys = project_poly_3857(e["p"])
            ax.plot(xs, ys, color="#9ca3af", lw=0.75, ls=(0, (2.5, 2.0)), alpha=0.85, zorder=2)

    # 2. Pistes de la CFC (optionnelles puis obligatoires)
    for req_flag in (False, True):
        for e in gdata["edges"]:
            if e["kind"] != "piste" or e["required"] != req_flag:
                continue
            if e["u"] not in scc1_set or e["v"] not in scc1_set:
                continue
            xs, ys = project_poly_3857(e["p"])
            col = PISTE_COLS.get(e["cat"], "#64748b")
            lw = 1.15 if req_flag else 0.65
            alpha = 0.95 if req_flag else 0.72
            ax.plot(xs, ys, color=col, lw=lw, solid_capstyle="round", alpha=alpha, zorder=3 + int(req_flag))

    # 3. Remontées mécaniques et navettes dans la CFC
    for e in gdata["edges"]:
        if e["u"] not in scc1_set or e["v"] not in scc1_set:
            continue
        if e["kind"] == "lift":
            xs, ys = project_poly_3857(e["p"])
            ax.plot(xs, ys, color="#374151", lw=0.85, ls=(0, (3.2, 1.8)), zorder=5)
        elif e["kind"] == "link":
            xs, ys = project_poly_3857(e["p"])
            ax.plot(xs, ys, color="#7e22ce", lw=1.25, ls=(0, (2.0, 1.4)), zorder=6)

    # 4. Nœuds (jonctions et hubs)
    jx, jy, hx, hy = [], [], [], []
    for n in gdata["nodes"]:
        if n["id"] not in scc1_set:
            continue
        x, y = latlon_to_3857(n["lat"], n["lon"])
        if n["is_hub"]:
            hx.append(x)
            hy.append(y)
        else:
            jx.append(x)
            jy.append(y)

    ax.scatter(jx, jy, s=3.5, facecolor="#334155", edgecolor="none", zorder=7)
    ax.scatter(hx, hy, s=13, facecolor="white", edgecolor="#111827", linewidths=0.65, zorder=8)

    _draw_common_overlays(ax, extent_3857, node_by_id[gdata["start_node"]])

    legend_handles = [
        Line2D([0], [0], color=PISTE_COLS["blue"], lw=1.4, label="Piste bleue"),
        Line2D([0], [0], color=PISTE_COLS["red"], lw=1.4, label="Piste rouge"),
        Line2D([0], [0], color=PISTE_COLS["black"], lw=1.4, label="Piste noire"),
        Line2D([0], [0], color=PISTE_COLS["freeride"], lw=1.4, label="Itinéraire freeride"),
        Line2D([0], [0], color="#374151", lw=1.0, ls=(0, (3.2, 1.8)), label="Remontée"),
        Line2D([0], [0], color="#7e22ce", lw=1.3, ls=(0, (2.0, 1.4)), label="Navette / Skibus"),
        Line2D([0], [0], color="#9ca3af", lw=0.9, ls=(0, (2.5, 2.0)), label="Hors CFC principale"),
        Line2D([0], [0], marker="o", color="none", markerfacecolor="white",
               markeredgecolor="#111827", markeredgewidth=0.7, markersize=4.0, label="Gare (hub)"),
        Line2D([0], [0], marker="o", color="none", markerfacecolor="#334155",
               markeredgecolor="none", markersize=2.5, label="Jonction de pistes"),
    ]
    ax.legend(
        handles=legend_handles, loc="upper left", fontsize=4.8,
        frameon=True, facecolor="white", edgecolor="#d1d5db", framealpha=0.92,
        handlelength=2.1, borderpad=0.40, labelspacing=0.28,
    )

    fig.savefig(out_pdf, format="pdf", dpi=300)
    plt.close(fig)
    print(f"Figure 1a sauvegardée : {out_pdf}")


# ============================================================
# FIGURE 1b : CIRCUIT OPTIMAL DE RÉFÉRENCE (NOMBRE DE PASSAGES)
# ============================================================
def generate_parcours_pdf(gdata, ref, extent_3857, basemap_img, basemap_extent, out_pdf):
    node_by_id = {n["id"]: n for n in gdata["nodes"]}
    scc1_set = set(ref["scc1_nodes"])
    passages = {int(k): v for k, v in ref["edge_passages"].items()}

    draw_items = []
    lifts_grouped = {}
    for e in gdata["edges"]:
        if e["u"] not in scc1_set or e["v"] not in scc1_set:
            continue
        cnt = passages.get(e["eid"], 0)
        if e["kind"] in ("lift", "lift_down"):
            base = e["name"].removesuffix(" (descente)")
            key = (base, min(e["u"], e["v"]), max(e["u"], e["v"]))
            if key not in lifts_grouped:
                lifts_grouped[key] = {"name": base, "kind": "lift", "p": e["p"], "cnt": 0, "up": 0}
            lifts_grouped[key]["cnt"] += cnt
            if e["kind"] == "lift":
                lifts_grouped[key]["p"] = e["p"]
                lifts_grouped[key]["up"] += cnt
        else:
            draw_items.append({"name": e["name"], "kind": e["kind"], "p": e["p"], "cnt": cnt, "eid": e["eid"]})

    draw_items.extend(lifts_grouped.values())
    draw_items.sort(key=lambda item: (item["cnt"], item["kind"] == "piste"))

    fig, ax = _init_map_axes(extent_3857, basemap_img, basemap_extent)

    for it in draw_items:
        c_idx = min(it["cnt"], 4)
        xs, ys = project_poly_3857(it["p"])
        ls = "-" if it["kind"] == "piste" else (0, (3.2, 1.6))
        ax.plot(
            xs, ys,
            color=BLUE_HEAT[c_idx],
            linewidth=HEAT_WIDTHS[c_idx],
            linestyle=ls,
            solid_capstyle="round",
            zorder=2 + c_idx,
        )

    _draw_common_overlays(ax, extent_3857, node_by_id[ref["start_node"]])

    # Annotations cadrées en coordonnées d'axes (garantit zéro débordement ni chevauchement)
    bbox_kw = dict(boxstyle="round,pad=0.22", fc="white", ec="#9aa3ad", lw=0.5, alpha=0.94)
    arrow_kw = dict(arrowstyle="-", color="#111827", lw=0.6)

    # 1) Remontée la plus sollicitée (Pasay)
    if lifts_grouped:
        top_lift = max(lifts_grouped.values(), key=lambda x: x["up"])
        tx, ty = edge_midpoint_3857(top_lift)
        ax.annotate(
            f"{top_lift['name']} (remontée) : {top_lift['up']} montées",
            xy=(tx, ty), xycoords="data",
            xytext=(0.24, 0.055), textcoords="axes fraction",
            ha="left", va="center",
            fontsize=4.9, color="#111827", bbox=bbox_kw, arrowprops=arrow_kw, zorder=11,
        )

    # 2) Corridors de transit : La Chaux et Trabanta
    details_by_name = {d["name"]: d for d in ref.get("top_extra_pistes_detail", [])}
    piste_edges_scc1 = [
        e for e in gdata["edges"]
        if e["kind"] == "piste" and e["u"] in scc1_set and e["v"] in scc1_set
    ]
    corridor_specs = [
        ("La Chaux", (0.45, 0.175)),
        ("Trabanta", (0.44, 0.765)),
    ]
    for cname, (fx, fy) in corridor_specs:
        d = details_by_name.get(cname)
        cand_edges = [e for e in piste_edges_scc1 if e["name"] == cname]
        if not d or not cand_edges:
            continue
        best_seg = max(cand_edges, key=lambda e: passages.get(e["eid"], 0))
        mx, my = edge_midpoint_3857(best_seg)
        ax.annotate(
            f"{cname} : max +{d['max_extra_arc']} en transit ({d['extra_km']} km cum.)",
            xy=(mx, my), xycoords="data",
            xytext=(fx, fy), textcoords="axes fraction",
            ha="left", va="center",
            fontsize=4.8, color="#111827", bbox=bbox_kw, arrowprops=arrow_kw, zorder=11,
        )

    legend_handles = [
        Line2D([0], [0], color=BLUE_HEAT[1], lw=HEAT_WIDTHS[1], label="1 passage"),
        Line2D([0], [0], color=BLUE_HEAT[2], lw=HEAT_WIDTHS[2], label="2 passages"),
        Line2D([0], [0], color=BLUE_HEAT[3], lw=HEAT_WIDTHS[3], label="3 passages"),
        Line2D([0], [0], color=BLUE_HEAT[4], lw=HEAT_WIDTHS[4], label="4 passages et +"),
        Line2D([0], [0], color="#4b5563", lw=1.2, ls="-", label="Piste (trait plein)"),
        Line2D([0], [0], color="#4b5563", lw=1.2, ls=(0, (3.2, 1.6)), label="Remontée (tirets)"),
        Line2D([0], [0], color=BLUE_HEAT[0], lw=1.0, label="Arc non emprunté"),
    ]
    ax.legend(
        handles=legend_handles, loc="upper left", fontsize=4.9,
        frameon=True, facecolor="white", edgecolor="#d1d5db", framealpha=0.92,
        handlelength=2.1, borderpad=0.40, labelspacing=0.28,
    )

    fig.savefig(out_pdf, format="pdf", dpi=300)
    plt.close(fig)
    print(f"Figure 1b sauvegardée : {out_pdf}")


def generate_all_figures():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    gdata = json.loads(GRAPH_JSON.read_text(encoding="utf-8"))
    sdata = json.loads(SOL_JSON.read_text(encoding="utf-8"))
    ref = sdata["scenarios"][0]  # Scénario de référence complet_3m
    scc1_set = set(ref["scc1_nodes"])

    extent_3857 = compute_shared_extent_3857(gdata, scc1_set)
    basemap_img, basemap_extent = load_or_fetch_swisstopo_basemap(extent_3857)

    generate_graphe_pdf(
        gdata, scc1_set, extent_3857, basemap_img, basemap_extent,
        OUT_DIR / "graphe_domaine.pdf",
    )
    generate_parcours_pdf(
        gdata, ref, extent_3857, basemap_img, basemap_extent,
        OUT_DIR / "parcours_passages.pdf",
    )


if __name__ == "__main__":
    generate_all_figures()