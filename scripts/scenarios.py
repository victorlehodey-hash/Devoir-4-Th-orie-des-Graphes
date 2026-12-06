import json
from pathlib import Path

from export_html import export_html_solution
from solveur import fmt_delta, solve_scenario

try:
    import creer_noeuds as creer_noeuds
except ImportError:
    creer_noeuds = None

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
HTML_DIR = ROOT_DIR / "html"

GRAPH_JSON_IN = DATA_DIR / "graphe_4vallees.json"
SOLUTION_JSON_OUT = DATA_DIR / "parcours_optimal_4vallees.json"
HTML_SOL_OUT = HTML_DIR / "parcours_optimal_4vallees.html"

RUN_ROBUSTNESS_TESTS = True
INCLUDE_EXTRA_SCENARIOS = True  # Ajoute l'objectif lexicographique + pistes nommées seules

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
    "objective": "time",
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
    # --- Variante d'objectif (Tableau 1) ---
    {
        **BASE_PARAMS,
        "id": "min_remontees",
        "group": "Métier",
        "label": "Nombre minimal de remontées (poids 1 rem. / 0 piste)",
        "objective": "min_lifts",
    },
]

if INCLUDE_EXTRA_SCENARIOS:
    SCENARIOS_CONFIG.extend([
        {
            **BASE_PARAMS,
            "id": "min_remontees_lex",
            "group": "Métier",
            "label": "Objectif lexicographique (min. remontées, puis temps)",
            "objective": "min_lifts_lex",
        },
        {
            **BASE_PARAMS,
            "id": "pistes_nommees_seules",
            "group": "Seuil",
            "label": "Pistes nommées uniquement (sans pistes sans nom OSM)",
            "min_req_named_m": 120,
            "min_req_unnamed_m": 10**9,
        },
    ])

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


def run_robustness_suite(ref_T_star_min):
    if not RUN_ROBUSTNESS_TESTS or creer_noeuds is None:
        return []

    rows = []
    print("\n=== 2. TESTS DE ROBUSTESSE TOPOLOGIQUE & 2D/3D ===")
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
            "delta_fmt": "Référence"
            if rcfg["id"] == "ref_135_45_3d"
            else f"{fmt_delta(diff)} ({pct:+.1f}%)",
        }
        rows.append(row)
        print(
            f"  - {rcfg['id']:16s} | SCC1: {row['n_nodes_scc1']:3d} nœuds | "
            f"{row['n_pistes_req']:3d} pistes ({row['km_req']:5.1f} km) | "
            f"T* = {row['T_star']:7s} | {row['delta_fmt']}"
        )
    return rows


def print_audit_diagnostics(results):
    by_id = {r["id"]: r for r in results}
    r0 = by_id["complet_3m"]

    print(f"\n=== 3. AUDIT DÉTAILLÉ DE LA RÉFÉRENCE : {r0['label']} ===")
    print(
        f"Départ / Arrivée : Nœud {r0['start_node']} ({r0['start_label']}) · "
        f"{r0['n_steps']} étapes · {r0['km_total_ski']} km skiés au total"
    )
    print(
        f"Remontées prises : {r0['total_lifts_taken']} au total "
        f"({r0['n_lifts_up']} montées + {r0['n_lifts_down']} descente(s) en cabine, "
        f"sur {r0['n_distinct_lifts']} installations distinctes)"
    )
    print(
        f"Écart à l'optimum : {r0['gap_deg_pct']:.2f}% (borne degrés = {r0['lb_deg']} min) "
        f"-> {r0['gap_cert_pct']:.2f}% (borne certifiée avec ponts = {r0['lb_cert']} min)"
    )
    if r0["forced_bridges"]:
        print("Ponts / isthmes obligatoires détectés (nx.bridges) :")
        for fb in r0["forced_bridges"]:
            print(
                f"  * {fb['u_label']} <-> {fb['v_label']} "
                f"via [{fb['arc_uv']} / {fb['arc_vu']}] : +{fb['bonus']} {fb['unit']}"
            )

    tb = r0["time_breakdown"]
    print(
        f"Budget temps : pistes obligatoires {tb['pistes_req_pct']}% · "
        f"pistes refaites {tb['pistes_transit_pct']}% · "
        f"remontées (trajet) {tb['remontees_trajet_pct']}% · "
        f"attente {tb['remontees_attente_pct']}% · "
        f"navette & pistes opt. {tb['navette_et_opt_pct']}%"
    )

    print("\n--- Descentes en cabine réellement utilisées (vérification Bruson) ---")
    for sid in ("complet_3m", "sans_freeride_3m"):
        if sid in by_id:
            cab = by_id[sid]["downhill_cabins_used"]
            desc = (
                ", ".join(
                    f"{c['name']} : {c['passages']}× ({c['from_label']} -> {c['to_label']}, {c['weight_min']} min)"
                    for c in cab
                )
                if cab
                else "Aucune"
            )
            print(f"  [{sid:18s}] {desc}")

    print("\n--- Top 8 pistes empruntées en transit (VRAI comptage vs ancien cumul de tronçons) ---")
    for d in r0["top_extra_pistes_detail"]:
        print(
            f"  - {d['name']:28s} : max +{d['max_extra_arc']} passage(s) en transit sur un tronçon "
            f"(total max {d['max_total_arc']}×) | ~{d['equiv_full_runs']} desc. équiv. "
            f"({d['extra_km']} km, {d['extra_min']} min) "
            f"[ancien cumul sur {d['n_base_segs']} tronçons = +{d['old_segment_sum']}]"
        )

    if "sans_navette_savoleyres" in by_id:
        alt = by_id["sans_navette_savoleyres"]["savoleyres_alt_path"]
        if alt:
            tot_alt = round(sum(step["weight"] for step in alt), 1)
            print(
                f"\n--- Chemin emprunté entre Carrefour et Les Esserts SANS la navette (coût = {tot_alt} min) ---"
            )
            for step in alt:
                print(
                    f"  -> [{step['kind']:9s}] {step['name']:28s} : "
                    f"{step['u_label']} -> {step['v_label']} ({step['weight']} min)"
                )


def main():
    data = json.loads(GRAPH_JSON_IN.read_text(encoding="utf-8"))
    results = []

    print("=== 1. COMPARAISON DES SCÉNARIOS (MÉTIER / SKIEUR / SEUILS) ===")
    ref_min = None
    for cfg in SCENARIOS_CONFIG:
        res = solve_scenario(data, cfg)
        if ref_min is None:
            ref_min = res["T_star_min"]
        delta_str = "   Réf. " if res["id"] == "complet_3m" else fmt_delta(res["T_star_min"] - ref_min)
        results.append(res)
        print(
            f"  [{res['group']:6s}] {res['id']:23s} | T* = {res['T_star_fmt']:7s} ({delta_str:8s}) "
            f"| ski {res['T_req_fmt']:7s} ({res['ratio']:.2f}x) "
            f"| {res['total_lifts_taken']:3d} rem. ({res['n_lifts_down']}↓) "
            f"| {res['n_pistes_req']:3d} pistes ({res['km_req']:5.1f} km) "
            f"| écart: {res['gap_deg_pct']:.1f}% (ponts: {res['gap_cert_pct']:.1f}%)"
        )

    robustness_rows = run_robustness_suite(results[0]["T_star_min"])
    print_audit_diagnostics(results)

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    HTML_DIR.mkdir(parents=True, exist_ok=True)

    SOLUTION_JSON_OUT.write_text(
        json.dumps({"scenarios": results, "robustness": robustness_rows}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    export_html_solution(data, results, robustness_rows, HTML_SOL_OUT)
    print(f"\nSolutions JSON sauvegardées : {SOLUTION_JSON_OUT}")
    print(f"Carte interactive générée   : {HTML_SOL_OUT}")


if __name__ == "__main__":
    main()