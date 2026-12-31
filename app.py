import re
import time
import unicodedata
import pandas as pd
import requests
import streamlit as st
import streamlit.components.v1 as components

st.set_page_config(page_title="Atıf Analizi", layout="wide")
st.title("OpenAlex Akademisyen Atıf İnceleyici")
st.caption("Akademik eser ve atıf dağılımı incelemesi")

S2_BASE = "https://api.semanticscholar.org/graph/v1"


def get_secret(key: str, default: str = "") -> str:
    try:
        val = st.secrets.get(key, default)
        return str(val).strip() if val is not None else default
    except Exception:
        return default


OPENALEX_MAILTO = get_secret("OPENALEX_MAILTO", "research@example.org")
OPENALEX_API_KEY = get_secret("OPENALEX_API_KEY", "")
S2_API_KEY = get_secret("S2_API_KEY", "")


def inject_analytics():
    analytics_html = get_secret("ANALYTICS_HTML", "")
    if analytics_html:
        components.html(analytics_html, height=0, width=0)


inject_analytics()


def normalize_text(text: str) -> str:
    if not text:
        return ""
    s = str(text).lower()
    s = (
        s.replace("ı", "i")
        .replace("İ", "i")
        .replace("ğ", "g")
        .replace("ü", "u")
        .replace("ş", "s")
        .replace("ö", "o")
        .replace("ç", "c")
    )
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"\b(universitesi|universitesi|university|univ|uni)\b", " ", s)
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def affiliation_matches(aff_text: str, query: str) -> bool:
    q_norm = normalize_text(query)
    if not q_norm:
        return True
    a_norm = normalize_text(aff_text)
    if not a_norm:
        return False
    if q_norm in a_norm:
        return True
    tokens = [t for t in q_norm.split() if len(t) >= 3]
    if not tokens:
        return False
    return all(t in a_norm for t in tokens)


def _wait_429(response, attempt: int):
    retry_after = response.headers.get("Retry-After") if response is not None else None
    if retry_after and retry_after.isdigit():
        time.sleep(min(int(retry_after), 5))
    else:
        time.sleep(min(1.5 * (attempt + 1), 5))


def _get_json(
    url: str,
    params: dict | None = None,
    timeout: int = 12,
    raise_on_error: bool = False,
    headers: dict | None = None,
    retries: int = 2,
) -> dict:
    last_exc = None
    req_headers = dict(headers) if headers is not None else {"User-Agent": f"mailto:{OPENALEX_MAILTO}"}
    req_params = dict(params) if params is not None else {}

    for attempt in range(retries):
        try:
            r = requests.get(url, params=req_params, headers=req_headers, timeout=timeout)
            if r.status_code == 429:
                last_exc = requests.HTTPError(f"429 Too Many Requests: {url}", response=r)
                _wait_429(r, attempt)
                continue
            if r.status_code in (500, 502, 503, 504):
                last_exc = requests.HTTPError(f"{r.status_code} Server Error: {url}", response=r)
                time.sleep(min(1.2 * (attempt + 1), 4))
                continue
            r.raise_for_status()
            payload = r.json()
            return payload if isinstance(payload, dict) else {}
        except Exception as exc:
            last_exc = exc
            time.sleep(0.5 * (attempt + 1))

    if raise_on_error and last_exc is not None:
        raise last_exc
    return {}


def extract_openalex_institutions(auth_obj: dict) -> str:
    names = []
    for inst in auth_obj.get("institutions") or []:
        name = (inst or {}).get("display_name")
        if name and name not in names:
            names.append(name)
    if names:
        return "; ".join(names)
    for aff in auth_obj.get("affiliations") or []:
        inst = (aff or {}).get("institution") or {}
        name = inst.get("display_name")
        if name and name not in names:
            names.append(name)
    return "; ".join(names)


def extract_openalex_author_affiliation(author_obj: dict) -> str:
    names = []
    for aff in author_obj.get("affiliations") or []:
        inst = (aff or {}).get("institution") or {}
        name = inst.get("display_name")
        if name and name not in names:
            names.append(name)
    if names:
        return "; ".join(names)
    last_inst = author_obj.get("last_known_institutions") or []
    for inst in last_inst:
        name = (inst or {}).get("display_name")
        if name and name not in names:
            names.append(name)
    return "; ".join(names)


def work_matches_author_affiliation(work: dict, author_id: str, affiliation_query: str) -> bool:
    if not affiliation_query.strip():
        return True
    for auth in work.get("authorships") or []:
        a_info = auth.get("author") or {}
        aid = (a_info.get("id") or "").split("/")[-1]
        if aid == author_id:
            aff_str = extract_openalex_institutions(auth)
            if affiliation_matches(aff_str, affiliation_query):
                return True
    return False


@st.cache_data(ttl=7200, show_spinner=False)
def search_authors(query: str, mailto: str, api_key: str):
    params = {"search": query.strip(), "per-page": 15}
    if mailto:
        params["mailto"] = mailto
    if api_key:
        params["api_key"] = api_key
    data = _get_json(
        "https://api.openalex.org/authors",
        params=params,
        timeout=12,
        raise_on_error=True,
        headers={"User-Agent": f"mailto:{mailto or 'research@example.org'}"},
    )
    return data.get("results", [])


@st.cache_data(ttl=7200, show_spinner=False)
def fetch_author_works(author_id: str, max_works: int, mailto: str, api_key: str):
    works = []
    cursor = "*"
    while len(works) < max_works and cursor:
        page_size = min(200, max_works - len(works))
        params = {
            "filter": f"author.id:{author_id}",
            "sort": "cited_by_count:desc",
            "per-page": page_size,
            "cursor": cursor,
            "select": "id,title,publication_year,cited_by_count,authorships",
        }
        if mailto:
            params["mailto"] = mailto
        if api_key:
            params["api_key"] = api_key

        data = _get_json(
            "https://api.openalex.org/works",
            params=params,
            timeout=15,
            raise_on_error=True,
            headers={"User-Agent": f"mailto:{mailto or 'research@example.org'}"},
        )
        batch = data.get("results", [])
        if not batch:
            break
        works.extend(batch)
        cursor = (data.get("meta") or {}).get("next_cursor")
        time.sleep(0.1)
    return works[:max_works]


@st.cache_data(ttl=7200, show_spinner=False)
def fetch_citing_chunk(chunk_ids: tuple, max_pages_per_chunk: int, mailto: str, api_key: str):
    results = []
    cursor = "*"
    pages = 0
    chunk_filter = "|".join(chunk_ids)

    while cursor and pages < max_pages_per_chunk:
        params = {
            "filter": f"cites:{chunk_filter}",
            "per-page": 200,
            "cursor": cursor,
            "select": "id,title,publication_year,authorships",
        }
        if mailto:
            params["mailto"] = mailto
        if api_key:
            params["api_key"] = api_key

        data = _get_json(
            "https://api.openalex.org/works",
            params=params,
            timeout=15,
            raise_on_error=False,
            headers={"User-Agent": f"mailto:{mailto or 'research@example.org'}"},
        )
        batch = data.get("results", [])
        if not batch:
            break
        results.extend(batch)
        cursor = (data.get("meta") or {}).get("next_cursor")
        pages += 1
        time.sleep(0.15)
    return results


@st.cache_data(ttl=7200, show_spinner=False)
def s2_search_authors(query: str, api_key: str):
    headers = {"User-Agent": f"mailto:{OPENALEX_MAILTO}"}
    if api_key:
        headers["x-api-key"] = api_key
    data = _get_json(
        f"{S2_BASE}/author/search",
        params={
            "query": query.strip(),
            "limit": 15,
            "fields": "authorId,name,paperCount,citationCount,affiliations",
        },
        timeout=12,
        raise_on_error=True,
        headers=headers,
        retries=2 if api_key else 1,
    )
    return data.get("data", [])


@st.cache_data(ttl=7200, show_spinner=False)
def s2_build_report(
    author_id: str,
    author_name: str,
    max_works: int,
    api_key: str,
    max_citations_per_paper: int = 25,
):
    headers = {"User-Agent": f"mailto:{OPENALEX_MAILTO}"}
    if api_key:
        headers["x-api-key"] = api_key

    papers_resp = _get_json(
        f"{S2_BASE}/author/{author_id}/papers",
        params={
            "limit": min(100, max_works),
            "fields": "paperId,title,year,citationCount,authors",
        },
        timeout=14,
        raise_on_error=True,
        headers=headers,
        retries=2 if api_key else 1,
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

    for p in papers[: min(15, len(papers))]:
        pid = p.get("paperId")
        if not pid or (p.get("citationCount") or 0) == 0:
            continue
        cit_resp = _get_json(
            f"{S2_BASE}/paper/{pid}/citations",
            params={"limit": max_citations_per_paper, "fields": "paperId,title,year,authors"},
            timeout=14,
            raise_on_error=False,
            headers=headers,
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
                    rows.append(
                        {
                            "Atıf Veren Yazar": name,
                            "Atıf Veren Kurum": "",
                            "Öz-Atıf mı?": "Evet" if aid == author_id else "Hayır",
                            "Eski Ortak Yazar mı?": "Evet" if aid in coauthor_ids else "Hayır",
                            "Yıl": year,
                            "Atıf Veren Makale": title,
                        }
                    )
        time.sleep(0.25 if api_key else 0.5)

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


def filter_and_rank_authors(
    authors: list,
    affiliation_query: str,
    strict_filter: bool,
    is_s2: bool = False,
) -> tuple[list, bool]:
    if not affiliation_query.strip():
        return authors, False

    def aff_text(a):
        if is_s2:
            return " ".join([str(x) for x in (a.get("affiliations") or [])])
        return extract_openalex_author_affiliation(a)

    matched = [a for a in authors if affiliation_matches(aff_text(a), affiliation_query)]
    fallback_used = False

    if strict_filter:
        if matched:
            authors_out = matched
        else:
            authors_out = authors
            fallback_used = True
    else:
        authors_out = authors

    def score(a):
        match = 0 if affiliation_matches(aff_text(a), affiliation_query) else 1
        count_val = a.get("paperCount" if is_s2 else "works_count") or 0
        return (match, -int(count_val))

    return sorted(authors_out, key=score), fallback_used


def show_df(df: pd.DataFrame):
    try:
        st.dataframe(df, width="stretch")
    except TypeError:
        st.dataframe(df, use_container_width=True)


def show_chart(chart_obj, fallback_series: pd.Series, color: str):
    try:
        st.altair_chart(chart_obj, width="stretch")
    except TypeError:
        st.altair_chart(chart_obj, use_container_width=True)
    except Exception:
        st.bar_chart(fallback_series, color=color)


def render_red_bar_chart(top15_df: pd.DataFrame):
    series = top15_df.set_index("Yazar")["Atıf Sayısı"]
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
        show_chart(chart, series, "#dc2626")
    except Exception:
        st.bar_chart(series, color="#dc2626")


def render_yearly_citations_chart(df: pd.DataFrame, source_label: str, mode: str = "Tekil Makale"):
    if "Yıl" not in df.columns or df.empty:
        return

    work_df = df.copy()
    work_df["Yıl_num"] = pd.to_numeric(work_df["Yıl"], errors="coerce")
    work_df = work_df.dropna(subset=["Yıl_num"])
    work_df["Yıl_num"] = work_df["Yıl_num"].astype(int)
    work_df = work_df[(work_df["Yıl_num"] >= 1900) & (work_df["Yıl_num"] <= 2100)]

    if work_df.empty:
        st.info("Yıllara göre grafik için geçerli yıl verisi bulunamadı.")
        return

    if mode == "Tekil Makale":
        base_df = work_df.drop_duplicates(subset=["Atıf Veren Makale", "Yıl_num"])
        metric_col = "Atıf Veren Makale Sayısı"
        yearly_df = (
            base_df.groupby("Yıl_num")
            .size()
            .reset_index(name=metric_col)
            .sort_values("Yıl_num")
        )
        caption = "Tekil atıf veren makale (başlık + yıl) bazında hesaplanır; boş/geçersiz yıllar hariçtir."
    else:
        metric_col = "Atıf Satırı Sayısı"
        yearly_df = (
            work_df.groupby("Yıl_num")
            .size()
            .reset_index(name=metric_col)
            .sort_values("Yıl_num")
        )
        caption = "Yazar × makale satırı bazında hesaplanır; boş/geçersiz yıllar hariçtir."

    st.subheader(f"Yıllara Göre Atıf İstatistiği ({source_label})")
    st.caption(caption)

    series = yearly_df.set_index("Yıl_num")[metric_col]
    try:
        import altair as alt

        chart = (
            alt.Chart(yearly_df)
            .mark_bar(color="#b91c1c")
            .encode(
                x=alt.X("Yıl_num:O", title="Yıl"),
                y=alt.Y(f"{metric_col}:Q", title=metric_col),
                tooltip=["Yıl_num", metric_col],
            )
            .properties(height=360)
        )
        show_chart(chart, series, "#b91c1c")
    except Exception:
        st.bar_chart(series, color="#b91c1c")


def normalize_uploaded_csv(uploaded_file, author_query: str):
    uploaded_file.seek(0)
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
    aff_col = (
        col_map.get("atıf veren kurum")
        or col_map.get("affiliation")
        or col_map.get("affiliations")
        or col_map.get("institution")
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
        rows_out.append(
            {
                "Atıf Veren Yazar": raw_name,
                "Atıf Veren Kurum": str(r.get(aff_col) or "") if aff_col else "",
                "İsim Eşleşmesi Öz-Atıf": "Evet" if is_self else "Hayır",
                "Yıl": r.get(year_col) if year_col else "",
                "Atıf Veren Makale": str(r.get(title_col) or "") if title_col else "",
            }
        )
    return pd.DataFrame(rows_out).drop_duplicates()


def clear_all_state():
    for k in ("last_report", "authors_cache", "s2_authors_cache", "last_query", "last_error", "active_source"):
        st.session_state.pop(k, None)


author_query = st.text_input("Akademisyen adı yazın", value="Esra Maltaş Çağıl")
affiliation_query = st.text_input(
    "Kurum / Affiliation referansı (isteğe bağlı)",
    value="Selçuk Üniversitesi",
)
strict_profile_aff = st.checkbox(
    "Sadece referans kurumla eşleşen profilleri göster",
    value=True,
)
filter_works_by_aff = st.checkbox(
    "Çok kurumlu profillerde yalnızca referans kurumun geçtiği eserleri tara",
    value=False,
)
max_works = st.slider("İncelenecek maksimum eser (1000'e kadar)", 10, 1000, 100, step=10)
chunk_size = st.selectbox("Grup başına eser ID sayısı", [20, 40, 50], index=2)
max_pages_per_chunk = st.slider("Grup başına sayfa limiti (x200 atıf veren makale)", 1, 5, 1)
yearly_mode = st.radio(
    "Yıllık atıf grafiği sayım birimi",
    ["Tekil Makale", "Satır (Yazar×Makale)"],
    horizontal=True,
)
enable_s2_fallback = st.checkbox(
    "OpenAlex yanıt vermezse Semantic Scholar yedeğini dene",
    value=True,
)
show_debug = st.checkbox("Hata detaylarını göster", value=True)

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
    clear_all_state()
    st.rerun()

query_clean = author_query.strip()
if st.session_state.get("last_query") and st.session_state["last_query"] != query_clean and run_scan:
    clear_all_state()

if run_scan and query_clean:
    st.session_state["last_query"] = query_clean
    st.session_state.pop("last_report", None)
    st.session_state.pop("last_error", None)

    try:
        authors = search_authors(query_clean, OPENALEX_MAILTO, OPENALEX_API_KEY)
        st.session_state["authors_cache"] = authors or []
        st.session_state.pop("s2_authors_cache", None)
        st.session_state["active_source"] = "openalex"
        if not authors:
            st.info("OpenAlex'te bu isimle eşleşen profil bulunamadı.")
    except Exception as exc:
        st.session_state["authors_cache"] = []
        st.session_state["last_error"] = f"OpenAlex arama hatası: {exc}"
        st.warning("OpenAlex şu an yanıt vermiyor; lütfen biraz sonra tekrar deneyin.")
        if show_debug:
            st.code(st.session_state["last_error"])

        if enable_s2_fallback:
            try:
                with st.spinner("Semantic Scholar yedek profil araması yapılıyor..."):
                    s2_authors = s2_search_authors(query_clean, S2_API_KEY)
                st.session_state["s2_authors_cache"] = s2_authors or []
                st.session_state["active_source"] = "s2"
                if not s2_authors:
                    st.info("Semantic Scholar yedeğinde de eşleşen profil bulunamadı.")
            except Exception as s2_exc:
                st.session_state["s2_authors_cache"] = []
                st.session_state["active_source"] = "none"
                s2_err = f"Semantic Scholar arama hatası: {s2_exc}"
                st.info("Semantic Scholar yedeği de şu an yanıt vermedi.")
                if show_debug:
                    st.code(s2_err)
        else:
            st.session_state["active_source"] = "none"

active_source = st.session_state.get("active_source", "openalex")
authors = st.session_state.get("authors_cache", [])
s2_authors = st.session_state.get("s2_authors_cache", [])

if active_source == "openalex" and authors:
    filtered_authors, fallback_used = filter_and_rank_authors(
        authors,
        affiliation_query,
        strict_filter=strict_profile_aff,
        is_s2=False,
    )
    if fallback_used:
        st.info("Referans kurumla doğrudan eşleşen profil bulunamadı; tüm aday profiller gösteriliyor.")

    options = {}
    for a in filtered_authors:
        raw_id = a.get("id") or ""
        if not raw_id:
            continue
        aff_label = extract_openalex_author_affiliation(a)
        aff_part = f" — {aff_label}" if aff_label else ""
        label = f"{a.get('display_name', 'Bilinmeyen')} ({a.get('works_count', 0)} eser){aff_part}"
        options[label] = raw_id.split("/")[-1]

    if options:
        selected_label = st.selectbox("Profil seçin (OpenAlex)", list(options.keys()))
        author_id = options[selected_label]

        if run_scan:
            try:
                with st.spinner("Yazar eserleri çekiliyor..."):
                    author_works = fetch_author_works(author_id, max_works, OPENALEX_MAILTO, OPENALEX_API_KEY)
            except Exception as exc:
                st.warning("Eser listesi şu an alınamadı; lütfen daha sonra tekrar deneyin.")
                if show_debug:
                    st.code(f"OpenAlex eser çekme hatası: {exc}")
                author_works = []

            total_fetched_works = len(author_works)
            if filter_works_by_aff and affiliation_query.strip() and author_works:
                matched_works = [
                    w for w in author_works if work_matches_author_affiliation(w, author_id, affiliation_query)
                ]
                if matched_works:
                    author_works = matched_works
                else:
                    st.warning(
                        "Çekilen eserlerde referans kurum eşleşmesi bulunamadı; tüm eserler taranıyor."
                    )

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
                    citing_works = fetch_citing_chunk(chunk, max_pages_per_chunk, OPENALEX_MAILTO, OPENALEX_API_KEY)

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
                            aff_str = extract_openalex_institutions(auth)
                            if name:
                                rows.append(
                                    {
                                        "Atıf Veren Yazar": name,
                                        "Atıf Veren Kurum": aff_str,
                                        "Öz-Atıf mı?": "Evet" if aid == author_id else "Hayır",
                                        "Eski Ortak Yazar mı?": "Evet" if aid in coauthors else "Hayır",
                                        "Yıl": year,
                                        "Atıf Veren Makale": w_title,
                                    }
                                )
                    progress.progress(idx / len(chunks))

                status.empty()
                if rows:
                    st.session_state["last_report"] = {
                        "source": "OpenAlex",
                        "author_id": author_id,
                        "affiliation_ref": affiliation_query.strip(),
                        "work_count": len(work_ids),
                        "total_fetched_works": total_fetched_works,
                        "citing_work_count": len(citing_work_ids),
                        "rows": rows,
                    }
                else:
                    st.info("Bu yazar için atıf satırı üretilemedi.")
            else:
                st.info("Bu profil için taranabilir eser bulunamadı.")
    else:
        st.info("Seçilebilir OpenAlex profili bulunamadı.")

elif active_source == "s2" and s2_authors:
    filtered_s2, fallback_used = filter_and_rank_authors(
        s2_authors,
        affiliation_query,
        strict_filter=strict_profile_aff,
        is_s2=True,
    )
    if fallback_used:
        st.info("Semantic Scholar'da referans kurumla eşleşen profil bulunamadı; tüm adaylar gösteriliyor.")

    s2_options = {}
    for a in filtered_s2:
        aid = a.get("authorId")
        if not aid:
            continue
        affs = a.get("affiliations") or []
        aff_str = ", ".join([str(x) for x in affs if x])
        aff_part = f" — {aff_str}" if aff_str else ""
        label = f"{a.get('name')} ({a.get('paperCount', 0)} eser, {a.get('citationCount', 0)} atıf){aff_part}"
        s2_options[label] = aid

    if s2_options:
        selected_s2_label = st.selectbox("Profil seçin (Semantic Scholar Yedek)", list(s2_options.keys()))
        s2_author_id = s2_options[selected_s2_label]
        run_s2_report = st.button("Semantic Scholar Raporunu Oluştur")
        if run_scan or run_s2_report:
            try:
                with st.spinner("Semantic Scholar üzerinden özet atıf raporu hazırlanıyor..."):
                    s2_report = s2_build_report(s2_author_id, selected_s2_label, max_works, S2_API_KEY)
                if s2_report:
                    s2_report["affiliation_ref"] = affiliation_query.strip()
                    st.session_state["last_report"] = s2_report
                else:
                    st.info("Semantic Scholar yedeğinden yeterli atıf satırı dönmedi.")
            except Exception as s2_rep_exc:
                st.warning("Semantic Scholar rapor çekimi başarısız oldu.")
                if show_debug:
                    st.code(f"Semantic Scholar rapor hatası: {s2_rep_exc}")

report = st.session_state.get("last_report")
if report and report.get("rows"):
    source_label = report.get("source", "OpenAlex")
    df = pd.DataFrame(report["rows"])
    if report.get("affiliation_ref"):
        st.caption(
            f"Referans kurum: {report['affiliation_ref']} | "
            f"Taranan eser: {report['work_count']} / {report.get('total_fetched_works', report['work_count'])}"
        )
    st.subheader(f"Atıf Verenler ({source_label} — İsim İsim)")
    show_df(df)

    safe_source = source_label.lower().split()[0]
    st.download_button(
        f"{source_label.split()[0]} CSV Olarak İndir",
        data=df.to_csv(index=False).encode("utf-8-sig"),
        file_name=f"{report['author_id']}_{safe_source}_atif_verenler.csv",
        mime="text/csv",
    )

    render_yearly_citations_chart(df, source_label, mode=yearly_mode)

    external_df = df[df["Öz-Atıf mı?"] == "Hayır"]
    if not external_df.empty:
        coauthor_map = (
            external_df.groupby("Atıf Veren Yazar")["Eski Ortak Yazar mı?"]
            .agg(lambda s: "Eski Ortak Yazar" if (s == "Evet").any() else "Dış Yazar")
        )
        counts = external_df["Atıf Veren Yazar"].value_counts()
        top15_df = pd.DataFrame(
            {
                "Yazar": counts.head(15).index,
                "Atıf Sayısı": counts.head(15).values.astype(int),
            }
        )
        top15_df["Tür"] = top15_df["Yazar"].map(coauthor_map).fillna("Dış Yazar")

        other_total = int(counts.iloc[15:].sum()) if len(counts) > 15 else 0

        st.subheader(f"En Çok Atıf Veren Yazarlar ({source_label}, Öz-Atıf Hariç)")
        st.caption("Mobil uyumlu yatay görünüm — tüm yazar adları kesilmeden listelenir.")
        render_red_bar_chart(top15_df)

        summary_row = {
            "Kaynak": source_label,
            "Referans Kurum": report.get("affiliation_ref", ""),
            "Taranan / Bulunan Eser": f"{report['work_count']} / {report.get('total_fetched_works', report['work_count'])}",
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
        show_df(summary_df)

if uploaded_csv is not None:
    extra_df = normalize_uploaded_csv(uploaded_csv, author_query)
    st.subheader("Ek CSV Karşılaştırma (Ham / Kontrol Amaçlı)")
    st.caption(
        "Not: Bu kayıtlar ana veriye karıştırılmaz; yazar ID'si içermediğinden "
        "öz-atıf ve eski ortak yazar kontrolü uygulanmaz."
    )
    if not extra_df.empty:
        show_df(extra_df)
    else:
        st.info("Yüklenen CSV dosyasında okunabilir satır bulunamadı.")

st.caption("Not: Uygulama ziyaretçi kimliği kaydetmez; analitik scripti yalnızca Streamlit Secrets üzerinden tanımlanırsa çalışır.")
