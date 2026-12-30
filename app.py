import time
import pandas as pd
import requests
import streamlit as st
import streamlit.components.v1 as components

st.set_page_config(page_title="Atıf Analizi", layout="wide")
st.title("OpenAlex Akademisyen Atıf İnceleyici")
st.caption("Akademik eser ve atıf dağılımı incelemesi")

HEADERS = {"User-Agent": "mailto:ornek@eposta.com"}


def inject_analytics():
    try:
        analytics_html = st.secrets.get("ANALYTICS_HTML", "")
    except Exception:
        analytics_html = ""
    if analytics_html and str(analytics_html).strip():
        components.html(str(analytics_html), height=0, width=0)


inject_analytics()


def _wait_429(response, attempt: int):
    retry_after = response.headers.get("Retry-After")
    if retry_after and retry_after.isdigit():
        time.sleep(min(int(retry_after), 6))
    else:
        time.sleep(2 * (attempt + 1))


def _get_json(url: str, params: dict, timeout: int = 30, raise_on_error: bool = False) -> dict:
    last_exc = None
    for attempt in range(3):
        try:
            r = requests.get(url, params=params, headers=HEADERS, timeout=timeout)
            if r.status_code == 429:
                last_exc = requests.HTTPError(f"429 Too Many Requests: {url}", response=r)
                _wait_429(r, attempt)
                continue
            r.raise_for_status()
            return r.json()
        except Exception as exc:
            last_exc = exc
            time.sleep(0.7 * (attempt + 1))
    if raise_on_error and last_exc is not None:
        raise last_exc
    return {}


@st.cache_data(ttl=7200, show_spinner=False)
def search_authors(query: str):
    data = _get_json(
        "https://api.openalex.org/authors",
        params={"search": query.strip(), "per-page": 5},
        timeout=20,
        raise_on_error=True,
    )
    return data.get("results", [])


@st.cache_data(ttl=7200, show_spinner=False)
def fetch_author_works(author_id: str, max_works: int):
    works = []
    cursor = "*"
    while len(works) < max_works and cursor:
        page_size = min(200, max_works - len(works))
        data = _get_json(
            "https://api.openalex.org/works",
            params={
                "filter": f"author.id:{author_id}",
                "sort": "cited_by_count:desc",
                "per-page": page_size,
                "cursor": cursor,
                "select": "id,title,publication_year,cited_by_count,authorships",
            },
            timeout=30,
            raise_on_error=True,
        )
        batch = data.get("results", [])
        if not batch:
            break
        works.extend(batch)
        cursor = (data.get("meta") or {}).get("next_cursor")
        time.sleep(0.2)
    return works[:max_works]


@st.cache_data(ttl=7200, show_spinner=False)
def fetch_citing_chunk(chunk_ids: tuple, max_pages_per_chunk: int):
    results = []
    cursor = "*"
    pages = 0
    chunk_filter = "|".join(chunk_ids)

    while cursor and pages < max_pages_per_chunk:
        data = _get_json(
            "https://api.openalex.org/works",
            params={
                "filter": f"cites:{chunk_filter}",
                "per-page": 200,
                "cursor": cursor,
                "select": "id,title,publication_year,authorships",
            },
            timeout=30,
            raise_on_error=False,
        )
        batch = data.get("results", [])
        if not batch:
            break
        results.extend(batch)
        cursor = (data.get("meta") or {}).get("next_cursor")
        pages += 1
        time.sleep(0.35)
    return results


def render_red_bar_chart(top15_df: pd.DataFrame):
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


def normalize_uploaded_csv(uploaded_file, author_query: str):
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


author_query = st.text_input("Akademisyen adı yazın", value="Esra Maltas Cagil")
max_works = st.slider("İncelenecek maksimum eser (1000'e kadar)", 10, 1000, 1000, step=10)
chunk_size = st.selectbox("Grup başına eser ID sayısı", [20, 40, 50], index=1)
max_pages_per_chunk = st.slider("Grup başına sayfa limiti (x200 atıf veren makale)", 1, 5, 2)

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

authors = []
if author_query.strip():
    try:
        authors = search_authors(author_query)
    except Exception:
        st.warning("Veri kaynağı şu an yanıt veremiyor; lütfen biraz sonra tekrar deneyin.")
        if "last_report" not in st.session_state:
            st.stop()

if authors:
    options = {
        f"{a['display_name']} ({a.get('works_count', 0)} eser)": a["id"].split("/")[-1]
        for a in authors
    }
    selected_label = st.selectbox("Profil seçin", list(options.keys()))
    author_id = options[selected_label]

    try:
        with st.spinner("Yazar eserleri çekiliyor..."):
            author_works = fetch_author_works(author_id, max_works)
    except Exception:
        st.warning("Eser listesi şu an alınamadı; lütfen daha sonra tekrar deneyin.")
        author_works = []

    work_ids = [w["id"].split("/")[-1] for w in author_works if w.get("id")]
    if work_ids:
        coauthors = set()
        for w in author_works:
            for auth in w.get("authorships", []):
                aid = ((auth.get("author") or {}).get("id") or "").split("/")[-1]
                if aid and aid != author_id:
                    coauthors.add(aid)

        chunks = [tuple(work_ids[i : i + chunk_size]) for i in range(0, len(work_ids), chunk_size)]
        progress = st.progress(0)
        status = st.empty()

        rows = []
        citing_work_ids = set()

        for idx, chunk in enumerate(chunks, start=1):
            status.text(f"Atıf grupları taranıyor: {idx} / {len(chunks)}")
            citing_works = fetch_citing_chunk(chunk, max_pages_per_chunk)

            for w in citing_works:
                wid = (w.get("id") or "").split("/")[-1]
                if wid:
                    citing_work_ids.add(wid)
                w_title = w.get("title") or ""
                year = w.get("publication_year") or ""
                for auth in w.get("authorships", []):
                    a_info = auth.get("author") or {}
                    name = a_info.get("display_name")
                    aid = (a_info.get("id") or "").split("/")[-1]
                    if name:
                        rows.append({
                            "Atıf Veren Yazar": name,
                            "Öz-Atıf mı?": "Evet" if aid == author_id else "Hayır",
                            "Eski Ortak Yazar mı?": "Evet" if aid in coauthors else "Hayır",
                            "Yıl": year,
                            "Atıf Veren Makale": w_title,
                        })
            progress.progress(idx / len(chunks))

        status.empty()
        if rows:
            st.session_state["last_report"] = {
                "author_id": author_id,
                "work_count": len(work_ids),
                "citing_work_count": len(citing_work_ids),
                "rows": rows,
            }

report = st.session_state.get("last_report")
if report and report.get("rows"):
    df = pd.DataFrame(report["rows"])
    st.subheader("Atıf Verenler (OpenAlex — İsim İsim)")
    st.dataframe(df, use_container_width=True)

    st.download_button(
        "OpenAlex CSV Olarak İndir",
        data=df.to_csv(index=False).encode("utf-8-sig"),
        file_name=f"{report['author_id']}_openalex_atif_verenler.csv",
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
            "İncelenen Eser": report["work_count"],
            "Atıf Veren Makale": report["citing_work_count"],
            "Dış Atıf Kaydı (Yazar×Makale)": len(external_df),
            "Eşsiz Dış Yazar": int(counts.shape[0]),
            "İlk 15 Dışı Satır Toplamı": other_total,
            "Eski Ortak Yazar Atıf Satırı": int((external_df["Eski Ortak Yazar mı?"] == "Evet").sum()),
        }
        if scholar_total > 0:
            summary_row["Google Scholar Toplam Atıf"] = int(scholar_total)
            summary_row["Scholar - Atıf Veren Makale Farkı"] = int(scholar_total) - report["citing_work_count"]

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

st.caption("Not: Uygulama ziyaretçi kimliği kaydetmez; analitik scripti yalnızca Streamlit Secrets üzerinden tanımlanırsa çalışır.")
