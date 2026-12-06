import json
from collections import Counter
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"

g = json.loads((DATA_DIR / "graphe_4vallees.json").read_text(encoding="utf-8"))
s = json.loads((DATA_DIR / "parcours_optimal_4vallees.json").read_text(encoding="utf-8"))
ref = s["scenarios"][0]
scc1 = set(ref["scc1_nodes"])

kinds = Counter(e["kind"] for e in g["edges"])
edges_scc1 = [e for e in g["edges"] if e["u"] in scc1 and e["v"] in scc1]

req_scc1 = []
for e in edges_scc1:
    if e["kind"] == "piste":
        tot = e.get("piste_total_len_m", e["length_m"])
        req = (tot >= 300) if e.get("is_unnamed", False) else (tot >= 120)
        if req:
            req_scc1.append(e)

in_d, out_d = Counter(), Counter()
for e in req_scc1:
    out_d[e["u"]] += 1
    in_d[e["v"]] += 1

deltas = [in_d[v] - out_d[v] for v in scc1]
print(f"Graphe complet : |V|={len(g['nodes'])}, hubs={sum(n['is_hub'] for n in g['nodes'])}, |A|={len(g['edges'])} ({dict(kinds)})")
print(f"CFC principale : |V_SCC1|={len(scc1)}, |A_SCC1|={len(edges_scc1)}, |R|={len(req_scc1)}")
print(f"Déséquilibres  : flux={sum(max(d,0) for d in deltas)}, excès={sum(d>0 for d in deltas)}, déficit={sum(d<0 for d in deltas)}")
print(f"Composantes avant pontage : {ref['comps_before']} | Pontage : {ref['T_bridge_min']} min")
print("Top 8 remontées :", ref["top_lifts"])
ep = ref["edge_passages"]
print("Navettes utilisées :", [(e["name"], ep.get(str(e["eid"]), 0)) for e in edges_scc1 if e["kind"] == "link"])
print("L'Eteygeon dans SCC1 :", any("eteygeon" in e["name"].lower() for e in req_scc1))