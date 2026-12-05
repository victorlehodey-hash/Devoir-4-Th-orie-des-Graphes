import json
from collections import Counter
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D

from creer_noeuds import wgs84_to_lv95

BASE_DIR = Path(__file__).resolve().parent
GRAPH_JSON = BASE_DIR / "graphe_4vallees.json"
SOL_JSON = BASE_DIR / "parcours_optimal_4vallees.json"
OUT_DIR = BASE_DIR / "figures"

# Palette séquentielle bleue identique à l'HTML et au rapport
BLUE_HEAT = ["#e5e7eb", "#84b9f3", "#338ced", "#1b64be", "#0e3d7e"]
WIDTHS = [0.55, 0.85, 1.25, 1.65, 2.15]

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


def project_poly(pts):
    xs, ys = [], []
    for lat, lon in pts:
        e, n = wgs84_to_lv95(lat, lon)
        xs.append(e)
        ys.append(n)
    return xs, ys


def edge_midpoint_lv95(edge):
    pts = edge["p"]
    mid =pts[len(pts) // 2]
    return wgs84_to_lv95(mid[0], mid[1])


def generate_parcours_pdf(out_pdf=OUT_DIR / "parcours_passages.pdf"):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    gdata = json.loads(GRAPH_JSON.read_text(encoding="utf-8"))
    sdata = json.loads(SOL_JSON.read_text(encoding="utf-8"))
    ref = sdata["scenarios"][0]  # Scénario de référence complet_3m

    node_by_id = {n["id"]: n for n in gdata["nodes"]}
    scc1_set = set(ref["scc1_nodes"])
    passages = {int(k): v for k, v in ref["edge_passages"].items()}

    # Regrouper montée + descente par remontée comme dans export_html.py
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
    # Dessiner d'abord les arcs à 0 passage, puis par nombre croissant de passages
    draw_items.sort(key=lambda item: (item["cnt"], item["kind"] == "piste"))

    fig = plt.figure(figsize=(248.4 / 72.0, 237.6 / 72.0))
    ax = fig.add_axes([0.01, 0.01, 0.98, 0.98])
    ax.set_aspect("equal")
    ax.axis("off")

    for it in draw_items:
        c_idx = min(it["cnt"], 4)
        xs, ys = project_poly(it["p"])
        ls = "-" if it["kind"] == "piste" else (0, (3.2, 1.6))
        ax.plot(
            xs, ys,
            color=BLUE_HEAT[c_idx],
            linewidth=WIDTHS[c_idx],
            linestyle=ls,
            solid_capstyle="round",
            zorder=1 + c_idx,
        )

    # Hubs principaux (cercles blancs) + étoile sur Médran
    start_nd = node_by_id[ref["start_node"]]
    sx, sy = wgs84_to_lv95(start_nd["lat"], start_nd["lon"])
    ax.scatter([sx], [sy], marker="*", s=65, facecolor="#f59e0b", edgecolor="#111827", linewidths=0.8, zorder=10)

    # Labels géographiques
    for lbl, lat, lon, (dx, dy), ha in SECTOR_LABELS:
        lx, ly = wgs84_to_lv95(lat, lon)
        ax.annotate(
            lbl, xy=(lx, ly), xytext=(dx, dy), textcoords="offset points",
            fontsize=5.5, color="#111827", ha=ha, va="center",
            bbox=dict(boxstyle="round,pad=0.12", fc="white", ec="none", alpha=0.72),
            zorder=9,
        )

    # Annotations dynamiques issues des vrais résultats du solveur
    bbox_kw = dict(boxstyle="round,pad=0.24", fc="white", ec="#9aa3ad", lw=0.5)
    arrow_kw = dict(arrowstyle="-", color="#111827", lw=0.6)

    # 1) Remontée la plus sollicitée (ex. Pasay)
    if lifts_grouped:
        top_lift = max(lifts_grouped.values(), key=lambda x: x["up"])
        tx, ty = edge_midpoint_lv95(top_lift)
        ax.annotate(
            f"{top_lift['name']} (remontée) : {top_lift['up']} montées",
            xy=(tx, ty), xytext=(tx + 1200, ty - 900),
            fontsize=5.1, color="#111827", bbox=bbox_kw, arrowprops=arrow_kw, zorder=11,
        )

    # 2) Deux corridors de pistes les plus répétés en transit (depuis top_extra_pistes_detail)
    details = ref.get("top_extra_pistes_detail", [])
    piste_edges_scc1 = [
        e for e in gdata["edges"]
        if e["kind"] == "piste" and e["u"] in scc1_set and e["v"] in scc1_set
    ]
    offsets = [(1600, -1400), (-7500, -2100)]
    picked = []
    for d in details:
        if not d["name"].startswith("Piste Sans Nom") and len(picked) < 2:
            # Choisir un corridor dans Verbier puis un dans Printse/Thyon pour éviter le chevauchement
            cand_edges = [e for e in piste_edges_scc1 if e["name"] == d["name"]]
            if not cand_edges:
                continue
            best_seg = max(cand_edges, key=lambda e: passages.get(e["eid"], 0))
            mx, my = edge_midpoint_lv95(best_seg)
            if picked and abs(mx - picked[0][1]) < 3500 and abs(my - picked[0][2]) < 3500:
                continue
            picked.append((d, mx, my))

    for idx, (d, mx, my) in enumerate(picked):
        ox, oy = offsets[idx]
        ax.annotate(
            f"{d['name']} : max +{d['max_extra_arc']} en transit ({d['extra_km']} km)",
            xy=(mx, my), xytext=(mx + ox, my + oy),
            fontsize=5.1, color="#111827", bbox=bbox_kw, arrowprops=arrow_kw, zorder=11,
        )

    # Barre d'échelle exacte de 2 km (2000 m en LV95)
    xlim, ylim = ax.get_xlim(), ax.get_ylim()
    x_bar_end = xlim[1] - 400
    x_bar_start = x_bar_end - 2000
    y_bar = ylim[0] + 600
    ax.plot([x_bar_start, x_bar_end], [y_bar, y_bar], color="#111827", lw=1.6, zorder=10)
    ax.text((x_bar_start + x_bar_end) / 2, y_bar + 350, "2 km", fontsize=5.5, ha="center", color="#111827")

    # Légende identique à Figure 1b
    legend_handles = [
        Line2D([0], [0], color=BLUE_HEAT[1], lw=WIDTHS[1], label="1 passage"),
        Line2D([0], [0], color=BLUE_HEAT[2], lw=WIDTHS[2], label="2 passages"),
        Line2D([0], [0], color=BLUE_HEAT[3], lw=WIDTHS[3], label="3 passages"),
        Line2D([0], [0], color=BLUE_HEAT[4], lw=WIDTHS[4], label="4 passages et +"),
        Line2D([0], [0], color="#4b5563", lw=1.2, ls="-", label="Piste (trait plein)"),
        Line2D([0], [0], color="#4b5563", lw=1.2, ls=(0, (3.2, 1.6)), label="Remontée (tirets)"),
        Line2D([0], [0], color=BLUE_HEAT[0], lw=1.0, label="Arc non emprunté"),
    ]
    ax.legend(
        handles=legend_handles, loc="upper left", fontsize=5.2,
        frameon=True, facecolor="white", edgecolor="#d1d5db", framealpha=0.92,
        handlelength=2.2, borderpad=0.45, labelspacing=0.32,
    )

    fig.savefig(out_pdf, format="pdf")
    plt.close(fig)
    print(f"Figure vectorielle sauvegardée : {out_pdf}")


if __name__ == "__main__":
    generate_parcours_pdf()