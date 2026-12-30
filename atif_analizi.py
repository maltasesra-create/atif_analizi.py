from collections import Counter
import csv
import io
import json
import time
import urllib.error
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
    "citation_scope",
    "citing_work_title",
    "citing_authors",
    "citing_work_id",
    "citing_year",
    "cited_work_title",
    "cited_authors",
    "cited_work_id",
    "cited_year",
]


def inject_analytics() -> None:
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
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt == 0:
                time.sleep(2)
                continue
            return {}
        except Exception:
            return {}
    return {}


def short_openalex_id(wid: str) -> str:
    return (wid or "").rstrip("/").split("/")[-1]


def search_work(title: str):
    q = urllib.parse.quote(title)
    url = f"https://api.openalex.org/works?search={q}&per-page=1"
    data = fetch_json(url)
    results = data.get("results", [])
    return results[0] if results else None


def extract_authors(work: dict) -> list[str]:
    return [
        a["author"]["display_name"]
        for a in work.get("authorships", [])
        if a.get("author") and a.get("author").get("display_name")
    ]


def fetch_citing_works(openalex_id: str, max_results: int = 50) -> list[dict]:
    sid = short_openalex_id(openalex_id)
    if not sid:
        return []
    url = (
        f"https://api.openalex.org/works"
        f"?filter=cites:{urllib.parse.quote(sid)}"
        f"&per-page={min(50, max_results)}&page=1"
    )
    data = fetch_json(url)
    return data.get("results", [])[:max_results]


def fetch_author_works(author_name: str, max_works: int = 1000) -> list[dict]:
    name = (author_name or "").strip()
    if not name:
        return []
    works = []
    per_page = 200
    max_pages = max(1, (max_works + per_page - 1) // per_page)
    for page in range(1, max_pages + 1):
        url = (
            "https://api.openalex.org/works"
            f"?search={urllib.parse.quote(name)}"
            f"&per-page={per_page}&page={page}"
        )
        data = fetch_json(url)
        results = data.get("results", [])
        if not results:
            break
        works.extend(results)
        if len(works) >= max_works or len(results) < per_page:
            break
        time.sleep(0.15)
    return works[:max_works]


def run_citation_analysis(
    titles: list[str],
    include_external: bool = True,
    external_limit: int = 50,
    seed_works: list[dict] | None = None,
):
    works_by_id = {}
    title_to_id = {}

    for w in seed_works or []:
        wid = w.get("id")
        if wid:
            works_by_id[wid] = w

    for t in titles:
        w = search_work(t)
        if w:
            wid = w["id"]
            works_by_id[wid] = w
            title_to_id[t] = wid
        time.sleep(0.15)

    pair_counts = Counter()
    self_citations = Counter()
    rows = []

    for src_id, src_work in works_by_id.items():
        src_authors = extract_authors(src_work)
        src_title = src_work.get("title") or ""
        src_year = src_work.get("publication_year") or ""
        src_authors_str = "; ".join(src_authors)

        for dst_id in src_work.get("referenced_works", []):
            if dst_id not in works_by_id:
                continue
            dst_work = works_by_id[dst_id]
            dst_authors = extract_authors(dst_work)
            dst_title = dst_work.get("title") or ""
            dst_year = dst_work.get("publication_year") or ""
            dst_authors_str = "; ".join(dst_authors)

            scope = "internal_self" if set(src_authors) & set(dst_authors) else "internal_cross"
            for sa in src_authors:
                for da in dst_authors:
                    if sa == da:
                        self_citations[sa] += 1
                    else:
                        pair_counts[(sa, da)] += 1

            rows.append(
                {
                    "citation_scope": scope,
                    "citing_work_title": src_title,
                    "citing_authors": src_authors_str,
                    "citing_work_id": short_openalex_id(src_id),
                    "citing_year": src_year,
                    "cited_work_title": dst_title,
                    "cited_authors": dst_authors_str,
                    "cited_work_id": short_openalex_id(dst_id),
                    "cited_year": dst_year,
                }
            )

    if include_external:
        for dst_id, dst_work in works_by_id.items():
            dst_authors = extract_authors(dst_work)
            dst_title = dst_work.get("title") or ""
            dst_year = dst_work.get("publication_year") or ""
            dst_authors_str = "; ".join(dst_authors)

            for cw in fetch_citing_works(dst_id, max_results=external_limit):
                cw_id = cw.get("id") or ""
                if cw_id in works_by_id:
                    continue
                rows.append(
                    {
                        "citation_scope": "external_citing",
                        "citing_work_title": cw.get("title") or "",
                        "citing_authors": "; ".join(extract_authors(cw)),
                        "citing_work_id": short_openalex_id(cw_id),
                        "citing_year": cw.get("publication_year") or "",
                        "cited_work_title": dst_title,
                        "cited_authors": dst_authors_str,
                        "cited_work_id": short_openalex_id(dst_id),
                        "cited_year": dst_year,
                    }
                )
            time.sleep(0.1)

    present_cited_ids = {r["cited_work_id"] for r in rows}
    for wid, w in works_by_id.items():
        if short_openalex_id(wid) not in present_cited_ids:
            rows.append(
                {
                    "citation_scope": "no_internal_match",
                    "citing_work_title": "",
                    "citing_authors": "",
                    "citing_work_id": "",
                    "citing_year": "",
                    "cited_work_title": w.get("title") or "",
                    "cited_authors": "; ".join(extract_authors(w)),
                    "cited_work_id": short_openalex_id(wid),
                    "cited_year": w.get("publication_year") or "",
                }
            )

    return works_by_id, title_to_id, pair_counts, self_citations, rows


def records_to_csv_bytes(records: list[dict]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_FIELDNAMES)
    writer.writeheader()
    writer.writerows(records)
    return buf.getvalue().encode("utf-8-sig")


def main() -> None:
    inject_analytics()

    if st is not None and getattr(st, "runtime", None) and st.runtime.exists():
        st.title("OpenAlex Akademisyen Atıf İnceleyici")
        st.caption("kuantum kulr Atıf Analizi — Liste içi ve dış atıf CSV çıktısı")

        author_name = st.text_input("Akademisyen adı yazın", value="Nuraniye eruygur")[cite: 3]
        max_works = st.slider(
            "İncelenecek maksimum eser (1000'e kadar)",
            min_value=10,
            max_value=1000,
            value=940,
            step=10,
        )[cite: 3]
        group_size = st.selectbox("Grup başına eser ID sayısı", [20, 40, 50, 100], index=1)[cite: 3]
        page_limit = st.slider(
            "Grup başına sayfa limiti (x200 atıf veren makale)",
            min_value=1,
            max_value=10,
            value=2,
        )[cite: 3]

        include_titles = st.checkbox("Sabit TITLES listesini de analize dahil et", value=True)
        include_external = st.checkbox(
            "Dışarıdan atıf yapan makaleleri de ayrı satır olarak ekle",
            value=True,
        )

        if st.button("OpenAlex Atıf Analizini Çalıştır", type="primary"):
            with st.spinner("OpenAlex verileri çekiliyor..."):
                seed_works = fetch_author_works(author_name, max_works=max_works)
                active_titles = TITLES if include_titles else []
                external_limit = min(200, group_size * page_limit)
                works_by_id, title_to_id, pair_counts, self_citations, rows = run_citation_analysis(
                    active_titles,
                    include_external=include_external,
                    external_limit=external_limit,
                    seed_works=seed_works,
                )
                st.session_state["citation_analysis_rows"] = {
                    "author_name": author_name,
                    "matched_count": len(works_by_id),
                    "unmatched_titles": [t for t in active_titles if t not in title_to_id],
                    "pair_counts": pair_counts,
                    "self_citations": self_citations,
                    "rows": rows,
                }

        data = st.session_state.get("citation_analysis_rows")
        if data:
            st.subheader("Liste İçi Yazar -> Yazar Atıfları")
            st.table(
                [
                    {"Kaynak Yazar": s, "Hedef Yazar": d, "Atıf": c}
                    for (s, d), c in data["pair_counts"].most_common()
                ]
            )
            st.subheader("Öz-Atıf (Aynı Yazar) Sayıları")
            st.table(
                [
                    {"Yazar": a, "Öz-Atıf": c}
                    for a, c in data["self_citations"].most_common()
                ]
            )
            st.subheader("Hangi Makale Hangisine Atıf Yapmış? (Satır Bazlı CSV)")
            st.dataframe(data["rows"], use_container_width=True)
            st.download_button(
                label="Atıf Eşleşmelerini CSV İndir",
                data=records_to_csv_bytes(data["rows"]),
                file_name="atif_eslesmeleri.csv",
                mime="text/csv",
            )
            if data["unmatched_titles"]:
                with st.expander("Eşleşmeyen Başlıklar"):
                    for t in data["unmatched_titles"]:
                        st.write(f"- {t}")
        return

    _, _, pair_counts, self_citations, rows = run_citation_analysis(TITLES, include_external=True)
    with open("atif_eslesmeleri.csv", "wb") as f:
        f.write(records_to_csv_bytes(rows))
    print(f"Toplam satır: {len(rows)} -> atif_eslesmeleri.csv")


if __name__ == "__main__":
    main()
