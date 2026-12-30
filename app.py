from collections import Counter
import csv
import io
import json
import time
import urllib.parse
import urllib.request

try:
    import streamlit as st
    import streamlit.components.v1 as components
except ImportError:
    st = None
    components = None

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

CSV_FIELDNAMES = [
    "citation_type",
    "source_author",
    "target_author",
    "source_work_id",
    "source_work_title",
    "target_work_id",
    "target_work_title",
    "publication_year",
]


def inject_analytics() -> None:
    """Streamlit Secrets içindeki ANALYTICS_HTML bloğunu sayfaya enjekte eder."""
    if st is None or components is None:
        return
    try:
        analytics_html = st.secrets.get("ANALYTICS_HTML", "")
    except Exception:
        analytics_html = ""
    if analytics_html:
        components.html(analytics_html, height=0, width=0)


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


def run_citation_analysis(titles: list[str]):
    works_by_id = {}
    title_to_id = {}

    for t in titles:
        w = search_work(t)
        if w:
            wid = w["id"]
            works_by_id[wid] = w
            title_to_id[t] = wid
        time.sleep(0.15)

    pair_counts = Counter()
    self_citations = Counter()
    citation_records = []

    for src_id, src_work in works_by_id.items():
        src_authors = [
            a["author"]["display_name"]
            for a in src_work.get("authorships", [])
            if a.get("author")
        ]
        src_title = src_work.get("title") or ""
        src_year = src_work.get("publication_year") or ""
        ref_ids = src_work.get("referenced_works", [])

        # 1) Doğrudan bu listedeki makalelere verilen atıflar
        for dst_id in ref_ids:
            if dst_id in works_by_id:
                dst_work = works_by_id[dst_id]
                dst_title = dst_work.get("title") or ""
                dst_authors = [
                    a["author"]["display_name"]
                    for a in dst_work.get("authorships", [])
                    if a.get("author")
                ]
                for sa in src_authors:
                    for da in dst_authors:
                        if sa == da:
                            ctype = "self_citation"
                            self_citations[sa] += 1
                        else:
                            ctype = "cross_citation"
                            pair_counts[(sa, da)] += 1

                        citation_records.append(
                            {
                                "citation_type": ctype,
                                "source_author": sa,
                                "target_author": da,
                                "source_work_id": src_id,
                                "source_work_title": src_title,
                                "target_work_id": dst_id,
                                "target_work_title": dst_title,
                                "publication_year": src_year,
                            }
                        )

    return works_by_id, title_to_id, pair_counts, self_citations, citation_records


def records_to_csv_bytes(records: list[dict]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_FIELDNAMES)
    writer.writeheader()
    writer.writerows(records)
    return buf.getvalue().encode("utf-8-sig")


def main() -> None:
    inject_analytics()

    if st is not None and getattr(st, "runtime", None) and st.runtime.exists():
        st.title("kuantum kulr Atıf Analizi")
        if st.button("OpenAlex Atıf Analizini Çalıştır"):
            works_by_id, title_to_id, pair_counts, self_citations, citation_records = (
                run_citation_analysis(TITLES)
            )
            st.session_state["kuantum_kulr_analysis"] = {
                "matched_count": len(works_by_id),
                "unmatched_titles": [t for t in TITLES if t not in title_to_id],
                "pair_counts": pair_counts,
                "self_citations": self_citations,
                "citation_records": citation_records,
            }

        result = st.session_state.get("kuantum_kulr_analysis")
        if result:
            pair_counts = result["pair_counts"]
            self_citations = result["self_citations"]
            citation_records = result["citation_records"]

            st.subheader("Liste İçi Yazar -> Yazar Atıfları")
            st.table(
                [
                    {"Kaynak Yazar": src_a, "Hedef Yazar": dst_a, "Atıf": cnt}
                    for (src_a, dst_a), cnt in pair_counts.most_common()
                ]
            )
            st.subheader("Öz-Atıf (Aynı Yazar) Sayıları")
            st.table(
                [
                    {"Yazar": author, "Öz-Atıf": cnt}
                    for author, cnt in self_citations.most_common()
                ]
            )

            st.subheader("Atıf Yapılan / Yapılan Makale Başlıkları (CSV)")
            if citation_records:
                st.dataframe(citation_records, use_container_width=True)
                st.download_button(
                    label="Atıf ve Makale Başlıklarını CSV İndir",
                    data=records_to_csv_bytes(citation_records),
                    file_name="kuantum_kulr_atif_makale_basliklari.csv",
                    mime="text/csv",
                )
            else:
                st.info("Liste içi atıf eşleşmesi bulunamadı.")

            if result["unmatched_titles"]:
                with st.expander("Eşleşmeyen Başlıklar"):
                    for title in result["unmatched_titles"]:
                        st.write(f"- {title}")
        return

    _, _, pair_counts, self_citations, citation_records = run_citation_analysis(TITLES)

    print("=== LİSTE İÇİ YAZAR -> YAZAR ATIFLARI ===")
    for (src_a, dst_a), cnt in pair_counts.most_common():
        print(f"{src_a}  --->  {dst_a}  ({cnt})")

    print("\n=== ÖZ-ATIF (AYNI YAZAR) SAYILARI ===")
    for author, cnt in self_citations.most_common():
        print(f"{author}: {cnt}")

    with open("kuantum_kulr_atif_makale_basliklari.csv", "wb") as f:
        f.write(records_to_csv_bytes(citation_records))
    print("\nCSV kaydedildi: kuantum_kulr_atif_makale_basliklari.csv")


if __name__ == "__main__":
    main()
