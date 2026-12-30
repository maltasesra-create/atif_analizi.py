import time
import urllib.parse
import urllib.request
import json
from collections import Counter

TITLES = [
    "Low-Carbon Economic Growth and Bio-Renewable Energy Efficiency in Top High-Income European Union (EU) Countries: Role of Bank-Based Financial Development",
    "The Nexus Between Green Finance, Green Energy, Green Technology, and Fintech: A Pathway to Sustainable Development",
    "The Anticancer Effect of Curcumin and Piperine Combination in Non-Small Cell Lung Cancer Cells",
    "Impar ganglion block for patients with persistent posttraumatic coccydynia",
    "Can the Systemic Immune-Inflammation Index Predict the Risk of Postoperative Atrial Fibrillation in Patients with Low Ejection Fraction Undergoing Coronary Artery Bypass Grafting?",
    "Yapay Zekâ Sohbet Robotunun Yenilik Hizmet Kalitesinin Ölçülmesi: E-Ticaret, Sağlık ve Gastronomi Platformlarının Kıyaslanması",
    "Comparison of computed tomography texture analysis findings of ground glass opacities detected in coronavirus disease 2019 and other viral pneumonias",
    "The Effect of Electromagnetic Field Exposure on Fetal Development",
    "Evaluation of UCA1/miR-138/CDK6 Network in the Patients with Laryngeal Squamous Cell Carcinoma",
    "The Use of Propofol to Induce Anesthesia can Mitigate the Oxidative Stress Created by Laparoscopic Cholecystectomy, but not Thiopental",
    "Factors Related to Middle-Long-Term Mortality in Acute Kidney Injury",
    "Apigenin-7-Glucoside Attenuates Hydrogen Peroxide-Induced Oxidative Stress and Neuronal Death in SH-SY5Y Cells Via Activation of Antioxidant Enzymes System and Inhibition of Caspases Genes Expression",
    "Preliminary design and analysis of an afterburner module",
    "The Role of Online Communication Platforms in Maintaining Social Connectedness When Face-to-face Communication is Restricted",
    "Is Acteoside Effects on Colon Cancer Stem Cells Via Inflamation or Apoptosis?",
]

HEADERS = {"User-Agent": "mailto:research-check@example.org"}

def fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))

def search_work(title: str):
    q = urllib.parse.quote(title)
    url = f"https://api.openalex.org/works?search={q}&per-page=1"
    data = fetch_json(url)
    results = data.get("results", [])
    return results[0] if results else None

def get_work_by_id(openalex_id: str):
    short_id = openalex_id.rstrip("/").split("/")[-1]
    url = f"https://api.openalex.org/works/{short_id}"
    return fetch_json(url)

works_by_id = {}
title_to_id = {}

for t in TITLES:
    w = search_work(t)
    if w:
        wid = w["id"]
        works_by_id[wid] = w
        title_to_id[t] = wid
    time.sleep(0.15)

# İsteğe bağlı: kaynakça içindeki eserleri de çekip (ilk N adet) yazarlarını görmek isterseniz
ref_cache = {}
pair_counts = Counter()
self_citations = Counter()

for src_id, src_work in works_by_id.items():
    src_authors = [
        a["author"]["display_name"]
        for a in src_work.get("authorships", [])
        if a.get("author")
    ]
    ref_ids = src_work.get("referenced_works", [])

    # 1) Doğrudan bu listedeki makalelere verilen atıflar
    for dst_id in ref_ids:
        if dst_id in works_by_id:
            dst_authors = [
                a["author"]["display_name"]
                for a in works_by_id[dst_id].get("authorships", [])
                if a.get("author")
            ]
            for sa in src_authors:
                for da in dst_authors:
                    if sa == da:
                        self_citations[sa] += 1
                    else:
                        pair_counts[(sa, da)] += 1

print("=== LİSTE İÇİ YAZAR -> YAZAR ATIFLARI ===")
for (src_a, dst_a), cnt in pair_counts.most_common():
    print(f"{src_a}  --->  {dst_a}  ({cnt})")

print("\n=== ÖZ-ATIF (AYNI YAZAR) SAYILARI ===")
for author, cnt in self_citations.most_common():
    print(f"{author}: {cnt}")
