import json
from pathlib import Path

from export_html import export_html_solution
from solveur import fmt_delta, solve_scenario

try:
    import creer_noeuds
except ImportError:
    creer_noeuds = None

BASE_DIR = Path(__file__).resolve().parent
GRAPH_JSON_IN = BASE_DIR / "graphe_4vallees.json"
SOLUTION_JSON_OUT = BASE_DIR / "parcours_optimal_4vallees.json"
HTML_SOL_OUT = BASE_DIR / "parcours_optimal_4vallees.html"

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
    {
        **BASE_PARAMS,
        "id": "min_remontees",
        "group": "Métier",
        "label": "Nombre minimal de remontées (poids 1 rem. / 0 piste)",
        "objective": "min_lifts",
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