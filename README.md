# Devoir-4-Theorie-des-Graphes


## ## Ordre d'exécution (depuis la racine du projet)
1. `python scripts/creer_noeuds.py` → télécharge OSM (1 fois dans `data/`) + altitudes swisstopo, génère `data/graphe_4vallees.json` et `html/plan_4vallees_graphe.html`.
2. `python scripts/scenarios.py` → résout les scénarios et tests de robustesse via `solveur.py`, génère `data/parcours_optimal_4vallees.json` et `html/parcours_optimal_4vallees.html`.
3. `python scripts/generer_figures.py` → génère `figures/parcours_passages.pdf`.