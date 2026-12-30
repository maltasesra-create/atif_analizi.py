import csv
import io
import time
import urllib.parse

import pandas as pd
import requests
import streamlit as st
import streamlit.components.v1 as components

st.set_page_config(page_title="Atıf Analizi", layout="wide")

HEADERS = {"User-Agent": "mailto:research-check@example.org"}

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
    try:
        analytics_html = st.secrets.get("ANALYTICS_HTML", "") if hasattr(st, "secrets") else ""
    except Exception:
        analytics_html = ""
    if analytics_html and str(analytics_html).strip():
        components.html(str(analytics_html), height=0, width=0)


inject_analytics()


def short_id(openalex_id: str) -> str:
    return (openalex_id or "").rstrip("/").split("/")[-1]


def safe_get_json(url: str, params: dict | None = None, timeout: int = 25) -> dict:
    for attempt in range(2):
        try:
            r = requests.get(url, params=params, headers=HEADERS, timeout=timeout)
            if r.status_code == 429 and attempt == 0:
                time.sleep(2)
                continue
            r.raise_for_status()
            return r.json()
        except Exception:
            if attempt == 0:
                time.sleep(0.5)
                continue
            return {}
    return {}


@st.cache_data(ttl=3600, show_spinner=False)
def search_authors(query: str, affiliation: str = "") -> list[dict]:
    combined = " ".join(p.strip() for p in [query, affiliation] if p and p.strip())
    if not combined:
        return []
    data = safe_get_json(
        "https://api.openalex.org/authors",
        params={"search": combined, "per-page": 8},
        timeout=20,
    )
    results = data.get("results", [])
    if not results and affiliation.strip():
        fallback = safe_get_json(
            "https://api.openalex.org/authors",
            params={"search": query.strip(), "per-page": 8},
            timeout=20,
        )
        results = fallback.get("results", [])
    return results


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_author_works(author_id: str, max_works: int) -> list[dict]:
    works = []
    cursor = "*"
    while len(works) < max_works and cursor:
        page_size = min(200, max_works - len(works))
        data = safe_get_json(
            "https://api.openalex.org/works",
            params={
                "filter": f"author.id:{author_id}",
                "sort": "cited_by_count:desc",
                "per-page": page_size,
                "cursor": cursor,
                "select": "id,title,publication_year,cited_by_count,authorships,referenced_works",
            },
            timeout=30,
        )
        batch = data.get("results", [])
        if not batch:
            break
        works.extend(batch)
        cursor = (data.get("meta") or {}).get("next_cursor")
        time.sleep(0.1)
    return works[:max_works]


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_citing_chunk(chunk_ids: tuple, max_pages_per_chunk: int) -> list[dict]:
    results = []
    cursor = "*"
    pages = 0
    chunk_filter = "|".join(chunk_ids)

    while cursor and pages < max_pages_per_chunk:
        data = safe_get_json(
            "https://api.openalex.org/works",
            params={
                "filter": f"cites:{chunk_filter}",
                "per-page": 200,
                "cursor": cursor,
                "select": "id,title,publication_year,authorships,referenced_works",
            },
            timeout=30,
        )
        batch = data.get("results", [])
        if not batch:
            break
        results.extend(batch)
        cursor = (data.get("meta") or {}).get("next_cursor")
        pages += 1
        time.sleep(0.15)
    return results


@st.cache_data(ttl=3600, show_spinner=False)
def search_work_by_title(title: str) -> dict | None:
    q = urllib.parse.quote(title)
    data = safe_get_json(
        f"https://api.openalex.org/works?search={q}&per-page=1",
        timeout=20,
    )
    results = data.get("results", [])
    return results[0] if results else None


def extract_author_names(work: dict) -> list[str]:
    return [
        a["author"]["display_name"]
        for a in work.get("authorships", [])
        if (a.get("author") or {}).get("display_name")
    ]


def render_red_bar_chart(top15_df: pd.DataFrame) -> None:
    try:
        import altair as alt

        chart = (
            alt.Chart(top15_df)
            .mark_bar()
            .encode(
                y=alt.Y(
                    "Yazar:N",
                    sort="-x",
                    title="Yazar",
                    axis=alt.Axis(labelLimit=260),
                ),
                x=alt.X("Atıf Sayısı:Q", title="Atıf Sayısı"),
                color=alt.Color(
                    "Tür:N",
                    scale=alt.Scale(
                        domain=["Dış Yazar", "Eski Ortak Yazar"],
                        range=["#dc2626", "#7f1d1d"],
                    ),
                    title="Kategori",
                ),
                tooltip=["Yazar", "Atıf Sayısı", "Tür"],
            )
            .properties(height=520)
        )
        st.altair_chart(chart, use_container_width=True)
    except Exception:
        series = top15_df.set_index("Yazar")["Atıf Sayısı"]
        st.bar_chart(series, color="#dc2626")


def normalize_uploaded_csv(uploaded_file, author_query: str) -> pd.DataFrame:
    ext_df = pd.read_csv(uploaded_file)
    if ext_df.empty:
        return pd.DataFrame()

    col_map = {c.lower().strip(): c for c in ext_df.columns}
    author_col = (
        col_map.get("atıf veren yazar")
        or col_map.get("author")
        or col_map.get("authors")
        or ext_df.columns[0]
    )
    title_col = (
        col_map.get("atıf veren makale")
        or col_map.get("title")
        or col_map.get("article")
    )
    year_col = col_map.get("yıl") or col_map.get("year")

    author_norm = author_query.strip().lower()
    rows_out = []
    for _, r in ext_df.iterrows():
        raw_name = str(r.get(author_col) or "").strip()
        if not raw_name:
            continue
        is_self = bool(author_norm and author_norm in raw_name.lower())
        rows_out.append({
            "Atıf Veren Yazar": raw_name,
            "İsim Eşleşmesi Öz-Atıf": "Evet" if is_self else "Hayır",
            "Yıl": r.get(year_col) if year_col else "",
            "Atıf Veren Makale": str(r.get(title_col) or "") if title_col else "",
        })
    return pd.DataFrame(rows_out).drop_duplicates()


def build_edge_csv_bytes(edge_rows: list[dict]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_FIELDNAMES)
    writer.writeheader()
    writer.writerows(edge_rows)
    return buf.getvalue().encode("utf-8-sig")


def format_institution(author_obj: dict) -> str:
    affs = author_obj.get("affiliations") or []
    if affs:
        inst = (affs[0].get("institution") or {}).get("display_name")
        if inst:
            return inst
    last_inst = (author_obj.get("last_known_institutions") or [])
    if last_inst:
        return last_inst[0].get("display_name") or ""
    return ""


st.title("OpenAlex Akademisyen Atıf İnceleyici")
st.caption("kuantum kulr atıf analizi — Profil doğrulama, yazar×makale tablosu ve satır bazlı CSV")

col_q1, col_q2 = st.columns([2, 1])
with col_q1:
    author_query = st.text_input("Akademisyen adı yazın", value="Esra Maltas Cagil")
with col_q2:
    affiliation_query = st.text_input("Kurum / Affiliation (opsiyonel)", value="")

max_works = st.slider("İncelenecek maksimum eser (1000'e kadar)", 10, 1000, 1000, step=10)
chunk_size = st.selectbox("Grup başına eser ID sayısı", [20, 40, 50], index=1)
max_pages_per_chunk = st.slider("Grup başına sayfa limiti (x200 atıf veren makale)", 1, 5, 2)
include_titles_scope = st.checkbox("Sabit TITLES listesi için ek satır bazlı eşleşme CSV üret", value=False)

with st.expander("Google Scholar Karşılaştırma ve Ayrı CSV Kontrolü (İsteğe Bağlı)"):
    scholar_total = st.number_input(
        "Google Scholar toplam atıf sayısı (yalnızca kıyas için)",
        min_value=0,
        step=1,
        value=0,
    )
    uploaded_csv = st.file_uploader(
        "Ek atıf listesi CSV yükle (ana tabloya karışmaz)",
        type=["csv"],
    )

if author_query.strip():
    authors = search_authors(author_query, affiliation_query)
    if not authors:
        st.warning("Yazar bulunamadı.")
        st.stop()

    option_to_id = {}
    labels = []
    for a in authors:
        aid = short_id(a.get("id", ""))
        inst = format_institution(a)
        inst_part = f" — {inst}" if inst else ""
        label = f"{a.get('display_name', '')}{inst_part} ({a.get('works_count', 0)} eser | {aid})"
        labels.append(label)
        option_to_id[label] = aid

    selected_label = st.selectbox("Profil seçin (aynı isimli kişileri ayırmak için)", labels)
    author_id = option_to_id[selected_label]

    with st.spinner("Yazar eserleri çekiliyor..."):
        author_works = fetch_author_works(author_id, max_works)

    works_by_id = {short_id(w.get("id", "")): w for w in author_works if w.get("id")}
    work_ids = list(works_by_id.keys())
    if not work_ids:
        st.info("Bu yazar için eser kaydı bulunamadı.")
        st.stop()

    coauthors = set()
    for w in author_works:
        for auth in w.get("authorships", []):
            aid = short_id((auth.get("author") or {}).get("id", ""))
            if aid and aid != author_id:
                coauthors.add(aid)

    chunks = [tuple(work_ids[i : i + chunk_size]) for i in range(0, len(work_ids), chunk_size)]
    progress = st.progress(0)
    status = st.empty()

    rows = []
    edge_rows = []
    citing_work_ids = set()
    seen_edges = set()

    for idx, chunk in enumerate(chunks, start=1):
        status.text(f"Atıf grupları taranıyor: {idx} / {len(chunks)}")
        citing_works = fetch_citing_chunk(chunk, max_pages_per_chunk)
        chunk_set = set(chunk)

        for w in citing_works:
            wid = short_id(w.get("id", ""))
            if wid:
                citing_work_ids.add(wid)
            w_title = w.get("title") or ""
            year = w.get("publication_year") or ""
            w_authors_list = extract_author_names(w)
            w_authors_str = "; ".join(w_authors_list)

            for auth in w.get("authorships", []):
                a_info = auth.get("author") or {}
                name = a_info.get("display_name")
                aid = short_id(a_info.get("id", ""))
                if name:
                    rows.append({
                        "Atıf Veren Yazar": name,
                        "Öz-Atıf mı?": "Evet" if aid == author_id else "Hayır",
                        "Eski Ortak Yazar mı?": "Evet" if aid in coauthors else "Hayır",
                        "Yıl": year,
                        "Atıf Veren Makale": w_title,
                    })

            referenced = {short_id(r) for r in w.get("referenced_works", [])}
            for dst_id in chunk_set & referenced:
                scope = "internal_citing" if wid in works_by_id else "external_citing"
                key = (scope, wid, dst_id)
                if key in seen_edges:
                    continue
                seen_edges.add(key)
                dst_work = works_by_id.get(dst_id, {})
                edge_rows.append({
                    "citation_scope": scope,
                    "citing_work_title": w_title,
                    "citing_authors": w_authors_str,
                    "citing_work_id": wid,
                    "citing_year": year,
                    "cited_work_title": dst_work.get("title") or "",
                    "cited_authors": "; ".join(extract_author_names(dst_work)),
                    "cited_work_id": dst_id,
                    "cited_year": dst_work.get("publication_year") or "",
                })
        progress.progress(idx / len(chunks))

    status.empty()

    if include_titles_scope:
        title_works = {}
        for t in TITLES:
            tw = search_work_by_title(t)
            if tw and tw.get("id"):
                title_works[short_id(tw["id"])] = tw
            time.sleep(0.1)
        for src_id, src_work in title_works.items():
            for ref_id in src_work.get("referenced_works", []):
                dst_id = short_id(ref_id)
                if dst_id not in title_works:
                    continue
                dst_work = title_works[dst_id]
                src_authors = extract_author_names(src_work)
                dst_authors = extract_author_names(dst_work)
                scope = "internal_self" if set(src_authors) & set(dst_authors) else "internal_cross"
                key = (scope, src_id, dst_id)
                if key in seen_edges:
                    continue
                seen_edges.add(key)
                edge_rows.append({
                    "citation_scope": scope,
                    "citing_work_title": src_work.get("title") or "",
                    "citing_authors": "; ".join(src_authors),
                    "citing_work_id": src_id,
                    "citing_year": src_work.get("publication_year") or "",
                    "cited_work_title": dst_work.get("title") or "",
                    "cited_authors": "; ".join(dst_authors),
                    "cited_work_id": dst_id,
                    "cited_year": dst_work.get("publication_year") or "",
                })

    if rows:
        df = pd.DataFrame(rows)
        st.subheader("Atıf Verenler (OpenAlex — İsim İsim)")
        st.dataframe(df, use_container_width=True)

        dl1, dl2 = st.columns(2)
        with dl1:
            st.download_button(
                "OpenAlex CSV Olarak İndir",
                data=df.to_csv(index=False).encode("utf-8-sig"),
                file_name=f"{author_id}_openalex_atif_verenler.csv",
                mime="text/csv",
            )
        with dl2:
            if edge_rows:
                st.download_button(
                    "Satır Bazlı Eşleşme CSV İndir",
                    data=build_edge_csv_bytes(edge_rows),
                    file_name=f"{author_id}_atif_eslesmeleri.csv",
                    mime="text/csv",
                )

        external_df = df[df["Öz-Atıf mı?"] == "Hayır"]
        if not external_df.empty:
            coauthor_map = (
                external_df.groupby("Atıf Veren Yazar")["Eski Ortak Yazar mı?"]
                .agg(lambda s: "Eski Ortak Yazar" if (s == "Evet").any() else "Dış Yazar")
            )
            counts = external_df["Atıf Veren Yazar"].value_counts()
            top15_df = pd.DataFrame({
                "Yazar": counts.head(15).index,
                "Atıf Sayısı": counts.head(15).values.astype(int),
            })
            top15_df["Tür"] = top15_df["Yazar"].map(coauthor_map).fillna("Dış Yazar")

            other_total = int(counts.iloc[15:].sum()) if len(counts) > 15 else 0

            st.subheader("En Çok Atıf Veren Yazarlar (OpenAlex, Öz-Atıf Hariç)")
            st.caption("Mobil uyumlu yatay görünüm — tüm yazar adları kesilmeden listelenir.")
            render_red_bar_chart(top15_df)

            summary_row = {
                "Kaynak": "OpenAlex",
                "Seçilen Profil ID": author_id,
                "İncelenen Eser": len(work_ids),
                "Atıf Veren Makale": len(citing_work_ids),
                "Dış Atıf Kaydı (Yazar×Makale)": len(external_df),
                "Eşsiz Dış Yazar": int(counts.shape[0]),
                "İlk 15 Dışı Satır Toplamı": other_total,
                "Eski Ortak Yazar Atıf Satırı": int((external_df["Eski Ortak Yazar mı?"] == "Evet").sum()),
            }
            if scholar_total > 0:
                summary_row["Google Scholar Toplam Atıf"] = int(scholar_total)
                summary_row["Scholar - Atıf Veren Makale Farkı"] = int(scholar_total) - len(citing_work_ids)

            summary_df = pd.DataFrame([summary_row])
            st.subheader("Özet Satırı")
            st.dataframe(summary_df, use_container_width=True)

        if uploaded_csv is not None:
            extra_df = normalize_uploaded_csv(uploaded_csv, author_query)
            st.subheader("Ek CSV Karşılaştırma (Ham / Kontrol Amaçlı)")
            st.caption(
                "Not: Bu kayıtlar ana OpenAlex verisine karıştırılmaz; yazar ID'si içermediğinden "
                "öz-atıf ve eski ortak yazar kontrolü uygulanmaz."
            )
            if not extra_df.empty:
                st.dataframe(extra_df, use_container_width=True)
            else:
                st.info("Yüklenen CSV dosyasında okunabilir satır bulunamadı.")
    else:
        st.info("Eser ID'leri üzerinden de atıf veren kayıt dönmedi.")

st.caption("Not: Uygulama ziyaretçi kimliği kaydetmez; analitik scripti yalnızca Streamlit Secrets üzerinden tanımlanırsa çalışır.")
