import time
import pandas as pd
import requests
import streamlit as st
import streamlit.components.v1 as components

st.set_page_config(page_title="Atıf Analizi", layout="wide")
st.title("OpenAlex Akademisyen Atıf İnceleyici")
st.caption("kuantum kulr — Akademik eser ve atıf dağılımı incelemesi")

HEADERS = {"User-Agent": "mailto:ornek@eposta.com"}
S2_BASE = "https://api.semanticscholar.org/graph/v1"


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


def _get_json(
    url: str,
    params: dict,
    timeout: int = 15,
    raise_on_error: bool = False,
    headers: dict | None = None,
    retries: int = 2,
) -> dict:
    last_exc = None
    req_headers = headers if headers is not None else HEADERS
    for attempt in range(retries):
        try:
            r = requests.get(url, params=params, headers=req_headers, timeout=timeout)
            if r.status_code == 429:
                last_exc = requests.HTTPError(f"429 Too Many Requests: {url}", response=r)
                _wait_429(r, attempt)
                continue
            r.raise_for_status()
            return r.json()
        except Exception as exc:
            last_exc = exc
            time.sleep(0.6 * (attempt + 1))
    if raise_on_error and last_exc is not None:
        raise last_exc
    return {}


@st.cache_data(ttl=7200, show_spinner=False)
def search_authors(query: str):
    data = _get_json(
        "https://api.openalex.org/authors",
        params={"search": query.strip(), "per-page": 5},
        timeout=12,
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
            timeout=18,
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
            timeout=18,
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


@st.cache_data(ttl=7200, show_spinner=False)
def s2_search_authors(query: str):
    data = _get_json(
        f"{S2_BASE}/author/search",
        params={"query": query.strip(), "limit": 5, "fields": "authorId,name,paperCount,citationCount"},
        timeout=12,
        raise_on_error=True,
        headers={"User-Agent": HEADERS["User-Agent"]},
        retries=1,
    )
    return data.get("data", [])


@st.cache_data(ttl=7200, show_spinner=False)
def s2_build_report(author_id: str, author_name: str, max_works: int, max_citations_per_paper: int = 50):
    papers_resp = _get_json(
        f"{S2_BASE}/author/{author_id}/papers",
        params={
            "limit": min(100, max_works),
            "fields": "paperId,title,year,citationCount,authors",
        },
        timeout=15,
        raise_on_error=True,
        headers={"User-Agent": HEADERS["User-Agent"]},
        retries=1,
    )
    papers = papers_resp.get("data", [])[:max_works]
    if not papers:
        return None

    coauthor_ids = set()
    for p in papers:
        for a in p.get("authors") or []:
            aid = a.get("authorId")
            if aid and aid != author_id:
                coauthor_ids.add(aid)

    rows = []
    citing_paper_ids = set()

    for p in papers[: min(25, len(papers))]:
        pid = p.get("paperId")
        if not pid or (p.get("citationCount") or 0) == 0:
            continue
        cit_resp = _get_json(
            f"{S2_BASE}/paper/{pid}/citations",
            params={"limit": max_citations_per_paper, "fields": "paperId,title,year,authors"},
            timeout=15,
            raise_on_error=False,
            headers={"User-Agent": HEADERS["User-Agent"]},
            retries=1,
        )
        for item in cit_resp.get("data") or []:
            citing = item.get("citingPaper") or {}
            cid = citing.get("paperId")
            if cid:
                citing_paper_ids.add(cid)
            title = citing.get("title") or ""
            year = citing.get("year") or ""
            for a in citing.get("authors") or []:
                name = a.get("name")
                aid = a.get("authorId")
                if name:
                    rows.append({
                        "Atıf Veren Yazar": name,
                        "Öz-Atıf mı?": "Evet" if aid == author_id else "Hayır",
                        "Eski Ortak Yazar mı?": "Evet" if aid in coauthor_ids else "Hayır",
                        "Yıl": year,
                        "Atıf Veren Makale": title,
                    })
        time.sleep(0.35)

    if not rows:
        return None

    return {
        "source": "Semantic Scholar (Yedek)",
        "author_id": author_id,
        "author_name": author_name,
        "work_count": len(papers),
        "citing_work_count": len(citing_paper_ids),
        "rows": rows,
    }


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
max_works = st.slider("İncelenecek maksimum eser (1000'e kadar)", 10, 1000, 200, step=10)
chunk_size = st.selectbox("Grup başına eser ID sayısı", [20, 40, 50], index=1)
max_pages_per_chunk = st.slider("Grup başına sayfa limiti (x200 atıf veren makale)", 1, 5, 1)
enable_s2_fallback = st.checkbox(
    "OpenAlex yanıt vermezse Semantic Scholar yedeğini dene",
    value=True,
)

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

col_run, col_clear = st.columns([2, 1])
run_scan = col_run.button("Analizi Başlat / Yenile", type="primary")
if col_clear.button("Önceki Raporu Temizle"):
    st.session_state.pop("last_report", None)
    st.session_state.pop("authors_cache", None)
    st.session_state.pop("s2_authors_cache", None)

active_source = "openalex"
authors = []

if run_scan and author_query.strip():
    try:
        authors = search_authors(author_query)
        st.session_state["authors_cache"] = authors
        st.session_state["active_source"] = "openalex"
    except Exception:
        st.warning("OpenAlex şu an yanıt vermiyor; lütfen biraz sonra tekrar deneyin.")
        if enable_s2_fallback:
            try:
                with st.spinner("Semantic Scholar yedek profil araması yapılıyor..."):
                    s2_authors = s2_search_authors(author_query)
                st.session_state["s2_authors_cache"] = s2_authors
                st.session_state["active_source"] = "s2"
            except Exception:
                st.info("Semantic Scholar yedeği de şu an yanıt vermedi.")
        authors = st.session_state.get("authors_cache", [])
else:
    authors = st.session_state.get("authors_cache", [])
    active_source = st.session_state.get("active_source", "openalex")

s2_authors = st.session_state.get("s2_authors_cache", [])

if active_source == "openalex" and authors:
    options = {
        f"{a['display_name']} ({a.get('works_count', 0)} eser)": a["id"].split("/")[-1]
        for a in authors
    }
    selected_label = st.selectbox("Profil seçin (OpenAlex)", list(options.keys()))
    author_id = options[selected_label]

    if run_scan:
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
                    "source": "OpenAlex",
                    "author_id": author_id,
                    "work_count": len(work_ids),
                    "citing_work_count": len(citing_work_ids),
                    "rows": rows,
                }

elif s2_authors:
    s2_options = {
        f"{a.get('name')} ({a.get('paperCount', 0)} eser, {a.get('citationCount', 0)} atıf)": a.get("authorId")
        for a in s2_authors
        if a.get("authorId")
    }
    if s2_options:
        selected_s2_label = st.selectbox("Profil seçin (Semantic Scholar Yedek)", list(s2_options.keys()))
        s2_author_id = s2_options[selected_s2_label]
        if run_scan:
            with st.spinner("Semantic Scholar üzerinden özet atıf raporu hazırlanıyor..."):
                s2_report = s2_build_report(s2_author_id, selected_s2_label, max_works)
            if s2_report:
                st.session_state["last_report"] = s2_report
            else:
                st.info("Semantic Scholar yedeğinden yeterli atıf satırı dönmedi.")

report = st.session_state.get("last_report")
if report and report.get("rows"):
    source_label = report.get("source", "OpenAlex")
    df = pd.DataFrame(report["rows"])
    st.subheader(f"Atıf Verenler ({source_label} — İsim İsim)")
    st.dataframe(df, use_container_width=True)

    safe_source = source_label.lower().split()[0]
    st.download_button(
        f"{source_label.split()[0]} CSV Olarak İndir",
        data=df.to_csv(index=False).encode("utf-8-sig"),
        file_name=f"{report['author_id']}_{safe_source}_atif_verenler.csv",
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

        st.subheader(f"En Çok Atıf Veren Yazarlar ({source_label}, Öz-Atıf Hariç)")
        st.caption("Mobil uyumlu yatay görünüm — tüm yazar adları kesilmeden listelenir.")
        render_red_bar_chart(top15_df)

        summary_row = {
            "Kaynak": source_label,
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
        "Not: Bu kayıtlar ana veriye karıştırılmaz; yazar ID'si içermediğinden "
        "öz-atıf ve eski ortak yazar kontrolü uygulanmaz."
    )
    if not extra_df.empty:
        st.dataframe(extra_df, use_container_width=True)
    else:
        st.info("Yüklenen CSV dosyasında okunabilir satır bulunamadı.")

st.caption("Not: Uygulama ziyaretçi kimliği kaydetmez; analitik scripti yalnızca Streamlit Secrets üzerinden tanımlanırsa çalışır.")
