from datetime import datetime
import json
import re
import time
import unicodedata
import pandas as pd
import requests
import streamlit as st
import streamlit.components.v1 as components

st.set_page_config(page_title="Atıf Analizi", layout="wide")
st.title("OpenAlex Akademisyen Atıf İnceleyici")
st.caption("Akademik eser, tür ayrımı, birebir eşleşme, ağ/bağımsızlık analizi ve çoklu kaynak kıyas paneli")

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
DEFAULT_ORCID = get_secret("DEFAULT_ORCID", "")
DEFAULT_ROR = get_secret("DEFAULT_ROR", "")
DEFAULT_AUTHOR = get_secret("DEFAULT_AUTHOR", "")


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


def normalize_orcid(val: str) -> str:
    if not val:
        return ""
    m = re.search(r"(\d{4}-\d{4}-\d{4}-[\dX]{4})", str(val).upper())
    return m.group(1) if m else ""


def extract_ror_id(text: str) -> str:
    if not text:
        return ""
    s = str(text).strip().lower()
    m = re.search(r"(?:https?://)?ror\.org/([a-z0-9]{9})", s)
    if m:
        return m.group(1)
    if re.fullmatch(r"[a-z0-9]{9}", s) and re.search(r"\d", s):
        return s
    return ""


def collect_openalex_ror_ids(obj: dict) -> set[str]:
    rors = set()
    for key in ("institutions", "last_known_institutions"):
        for inst in obj.get(key) or []:
            rid = extract_ror_id((inst or {}).get("ror") or "")
            if rid:
                rors.add(rid)
    for aff in obj.get("affiliations") or []:
        inst = (aff or {}).get("institution") or {}
        rid = extract_ror_id(inst.get("ror") or "")
        if rid:
            rors.add(rid)
    return rors


def affiliation_matches(aff_text: str, query: str, ror_ids: set[str] | None = None) -> bool:
    q_ror = extract_ror_id(query)
    if q_ror:
        if ror_ids and q_ror in ror_ids:
            return True
        return q_ror in str(aff_text or "").lower()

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


def compute_h_i10(citation_counts: list[int]) -> tuple[int, int]:
    counts = sorted([max(0, int(c or 0)) for c in citation_counts], reverse=True)
    h_idx = 0
    for idx, c in enumerate(counts, start=1):
        if c >= idx:
            h_idx = idx
        else:
            break
    i10_idx = sum(1 for c in counts if c >= 10)
    return h_idx, i10_idx


def map_work_type(work: dict) -> tuple[str, str]:
    raw_type = str(work.get("type") or "").strip().lower()
    loc = work.get("primary_location") or {}
    source = loc.get("source") or {}
    source_type = str(source.get("type") or "").strip().lower()
    venue_name = str(source.get("display_name") or "").lower()

    is_conf = (
        raw_type in {"proceedings-article", "conference-paper"}
        or source_type == "conference"
        or any(
            k in venue_name
            for k in (
                "proceedings",
                "conference",
                "symposium",
                "congress",
                "kongre",
                "sempozyum",
                "bildiri",
            )
        )
    )
    if is_conf:
        return "Kongre/Bildiri", raw_type or source_type

    mapping = {
        "article": "Makale",
        "review": "Derleme/Review",
        "book": "Kitap",
        "book-chapter": "Kitap Bölümü",
        "dissertation": "Tez",
        "thesis": "Tez",
        "preprint": "Ön Baskı",
        "report": "Rapor",
        "editorial": "Editoryal",
        "letter": "Mektup/Not",
    }
    if raw_type in mapping:
        return mapping[raw_type], raw_type
    return ("Diğer/Bilinmiyor", raw_type)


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
    for inst in author_obj.get("last_known_institutions") or []:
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
            ror_ids = collect_openalex_ror_ids(auth)
            if affiliation_matches(aff_str, affiliation_query, ror_ids=ror_ids):
                return True
    return False


@st.cache_data(ttl=7200, show_spinner=False)
def search_authors(query: str, mailto: str, api_key: str, orcid_filter: str = "", ror_filter: str = ""):
    params = {"per-page": 15}
    filters = []
    orcid_norm = normalize_orcid(orcid_filter)
    ror_norm = extract_ror_id(ror_filter)

    if orcid_norm:
        filters.append(f"orcid:https://orcid.org/{orcid_norm}")
    elif query.strip():
        params["search"] = query.strip()

    if ror_norm:
        filters.append(f"affiliations.institution.ror:https://ror.org/{ror_norm}")

    if filters:
        params["filter"] = ",".join(filters)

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
            "select": "id,doi,title,publication_year,type,primary_location,cited_by_count,authorships",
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
            "select": "id,doi,title,publication_year,type,primary_location,open_access,authorships,referenced_works",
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
            "fields": "authorId,name,paperCount,citationCount,hIndex,affiliations",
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
            "fields": "paperId,title,year,citationCount,authors,externalIds,url",
        },
        timeout=14,
        raise_on_error=True,
        headers=headers,
        retries=2 if api_key else 1,
    )
    papers = papers_resp.get("data", [])[:max_works]
    if not papers:
        return None

    h_calc, i10_calc = compute_h_i10([p.get("citationCount") or 0 for p in papers])

    cited_works = []
    coauthor_ids = set()
    coauthor_pairs = []
    for p in papers:
        ext_ids = p.get("externalIds") or {}
        doi = ext_ids.get("DOI") or ""
        cited_works.append(
            {
                "Eser ID": p.get("paperId") or "",
                "Başlık": p.get("title") or "",
                "Yıl": p.get("year") or "",
                "Eser Türü": "Diğer/Bilinmiyor",
                "Atıf Sayısı": int(p.get("citationCount") or 0),
                "DOI": doi,
                "Bağlantı": p.get("url") or (f"https://doi.org/{doi}" if doi else ""),
            }
        )
        for a in p.get("authors") or []:
            aid = a.get("authorId")
            aname = a.get("name") or ""
            if aid and aid != author_id:
                coauthor_ids.add(aid)
                if aname:
                    coauthor_pairs.append({"Ortak Yazar": aname, "Eser": p.get("title") or ""})

    rows = []
    citing_paper_ids = set()
    seen_keys = set()

    for p in papers[: min(15, len(papers))]:
        pid = p.get("paperId")
        ptitle = p.get("title") or ""
        if not pid or (p.get("citationCount") or 0) == 0:
            continue
        cit_resp = _get_json(
            f"{S2_BASE}/paper/{pid}/citations",
            params={"limit": max_citations_per_paper, "fields": "paperId,title,year,authors,externalIds,url"},
            timeout=14,
            raise_on_error=False,
            headers=headers,
            retries=1,
        )
        for item in cit_resp.get("data") or []:
            citing = item.get("citingPaper") or {}
            cid = citing.get("paperId")
            ext_ids = citing.get("externalIds") or {}
            doi = ext_ids.get("DOI") or ""
            dedup_work = (doi or cid or citing.get("title") or "").lower().strip()
            if dedup_work:
                citing_paper_ids.add(dedup_work)
            title = citing.get("title") or ""
            year = citing.get("year") or ""
            url = citing.get("url") or (f"https://doi.org/{doi}" if doi else "")
            for a in citing.get("authors") or []:
                name = a.get("name")
                aid = a.get("authorId")
                if name:
                    key = (dedup_work, normalize_text(name))
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    rows.append(
                        {
                            "Atıf Veren Yazar": name,
                            "Atıf Veren Kurum": "",
                            "Ülke": "",
                            "Açık Erişim": "",
                            "Eser Türü": "Diğer/Bilinmiyor",
                            "Ham Tür": "",
                            "Atıf Alan Eserim": ptitle,
                            "Öz-Atıf mı?": "Evet" if aid == author_id else "Hayır",
                            "Eski Ortak Yazar mı?": "Evet" if aid in coauthor_ids else "Hayır",
                            "Yıl": year,
                            "Atıf Veren Makale": title,
                            "DOI": doi,
                            "DOI Durumu": "Var" if doi else "Eksik",
                            "Kaynak Bağlantısı": url,
                        }
                    )
        time.sleep(0.25 if api_key else 0.5)

    if not rows and not cited_works:
        return None

    return {
        "source": "Semantic Scholar (Yedek)",
        "author_id": author_id,
        "author_name": author_name,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "work_count": len(papers),
        "total_fetched_works": len(papers),
        "citing_work_count": len(citing_paper_ids),
        "h_index": h_calc,
        "i10_index": i10_calc,
        "total_work_citations": sum(int(p.get("citationCount") or 0) for p in papers),
        "cited_works": cited_works,
        "coauthors": coauthor_pairs,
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

    def aff_match(a):
        if is_s2:
            txt = " ".join([str(x) for x in (a.get("affiliations") or [])])
            return affiliation_matches(txt, affiliation_query)
        txt = extract_openalex_author_affiliation(a)
        rors = collect_openalex_ror_ids(a)
        return affiliation_matches(txt, affiliation_query, ror_ids=rors)

    matched = [a for a in authors if aff_match(a)]
    fallback_used = False

    if strict_filter:
        authors_out = matched if matched else authors
        fallback_used = not bool(matched)
    else:
        authors_out = authors

    def score(a):
        match = 0 if aff_match(a) else 1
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
                y=alt.Y("Yazar:N", sort="-x", title="Yazar", axis=alt.Axis(labelLimit=260)),
                x=alt.X("Atıf Sayısı:Q", title="Atıf Sayısı", axis=alt.Axis(format="d")),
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


def render_cited_works_blue_chart(cited_works_df: pd.DataFrame):
    if cited_works_df.empty or "Atıf Sayısı" not in cited_works_df.columns:
        return

    work_df = cited_works_df.copy()
    work_df["Atıf Sayısı"] = pd.to_numeric(work_df["Atıf Sayısı"], errors="coerce").fillna(0).astype(int)
    work_df = work_df.sort_values("Atıf Sayısı", ascending=False).head(15).copy()
    if work_df.empty or work_df["Atıf Sayısı"].sum() == 0:
        return

    work_df["Eser Etiketi"] = work_df.apply(
        lambda r: f"({r.get('Yıl') or '-'}) {str(r.get('Başlık') or '')[:65]}",
        axis=1,
    )
    series = work_df.set_index("Eser Etiketi")["Atıf Sayısı"]
    try:
        import altair as alt

        chart = (
            alt.Chart(work_df)
            .mark_bar(color="#2563eb")
            .encode(
                y=alt.Y("Eser Etiketi:N", sort="-x", title="Atıf Alan Eser", axis=alt.Axis(labelLimit=320)),
                x=alt.X("Atıf Sayısı:Q", title="Atıf Sayısı", axis=alt.Axis(format="d")),
                tooltip=["Başlık", "Yıl", "Eser Türü", "Atıf Sayısı", "DOI"],
            )
            .properties(height=480)
        )
        show_chart(chart, series, "#2563eb")
    except Exception:
        st.bar_chart(series, color="#2563eb")


def render_type_distribution_chart(df: pd.DataFrame):
    if df.empty or "Eser Türü" not in df.columns:
        return
    dedup_col = "DOI" if "DOI" in df.columns else "Atıf Veren Makale"
    dedup_df = df.drop_duplicates(subset=[dedup_col, "Atıf Veren Makale"])
    counts = dedup_df["Eser Türü"].fillna("Diğer/Bilinmiyor").value_counts().reset_index()
    counts.columns = ["Eser Türü", "Tekil Eser Sayısı"]
    if counts.empty:
        return
    series = counts.set_index("Eser Türü")["Tekil Eser Sayısı"]
    try:
        import altair as alt

        chart = (
            alt.Chart(counts)
            .mark_bar(color="#0f766e")
            .encode(
                y=alt.Y("Eser Türü:N", sort="-x", title="Eser Türü", axis=alt.Axis(labelLimit=220)),
                x=alt.X("Tekil Eser Sayısı:Q", title="Tekil Eser Sayısı", axis=alt.Axis(format="d")),
                tooltip=["Eser Türü", "Tekil Eser Sayısı"],
            )
            .properties(height=280)
        )
        show_chart(chart, series, "#0f766e")
    except Exception:
        st.bar_chart(series, color="#0f766e")


def render_top_bar_chart(df_counts: pd.DataFrame, label_col: str, value_col: str, title: str, color: str):
    if df_counts.empty:
        return
    st.subheader(title)
    series = df_counts.set_index(label_col)[value_col]
    try:
        import altair as alt

        chart = (
            alt.Chart(df_counts)
            .mark_bar(color=color)
            .encode(
                y=alt.Y(f"{label_col}:N", sort="-x", title=label_col, axis=alt.Axis(labelLimit=280)),
                x=alt.X(f"{value_col}:Q", title=value_col, axis=alt.Axis(format="d")),
                tooltip=[label_col, value_col],
            )
            .properties(height=340)
        )
        show_chart(chart, series, color)
    except Exception:
        st.bar_chart(series, color=color)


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
        dedup_col = "DOI" if "DOI" in work_df.columns else "Atıf Veren Makale"
        base_df = work_df.drop_duplicates(subset=[dedup_col, "Atıf Veren Makale", "Yıl_num"])
        metric_col = "Atıf Veren Makale Sayısı"
        caption = "Tekil atıf veren eser (DOI/başlık + yıl) bazında hesaplanır; boş/geçersiz yıllar hariçtir."
    else:
        base_df = work_df
        metric_col = "Atıf Satırı Sayısı"
        caption = "Yazar × eser satırı bazında hesaplanır; boş/geçersiz yıllar hariçtir."

    yearly_df = base_df.groupby("Yıl_num").size().reset_index(name=metric_col).sort_values("Yıl_num")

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
                y=alt.Y(f"{metric_col}:Q", title=metric_col, axis=alt.Axis(format="d")),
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
    author_col = col_map.get("atıf veren yazar") or col_map.get("author") or col_map.get("authors") or ext_df.columns[0]
    aff_col = col_map.get("atıf veren kurum") or col_map.get("affiliation") or col_map.get("institution")
    title_col = col_map.get("atıf veren makale") or col_map.get("title") or col_map.get("article")
    year_col = col_map.get("yıl") or col_map.get("year")
    doi_col = col_map.get("doi")
    type_col = col_map.get("eser türü") or col_map.get("type") or col_map.get("tür")
    reads_col = col_map.get("reads") or col_map.get("okuma") or col_map.get("okunma") or col_map.get("views")
    cites_col = col_map.get("citations") or col_map.get("atıf") or col_map.get("alıntı")

    author_norm = normalize_text(author_query)
    rows_out = []
    for _, r in ext_df.iterrows():
        raw_name = str(r.get(author_col) or "").strip()
        if not raw_name:
            continue
        is_self = bool(author_norm and author_norm in normalize_text(raw_name))
        reads_val = pd.to_numeric(r.get(reads_col), errors="coerce") if reads_col else None
        cites_val = pd.to_numeric(r.get(cites_col), errors="coerce") if cites_col else None
        doi_val = str(r.get(doi_col) or "") if doi_col else ""
        row = {
            "Atıf Veren Yazar": raw_name,
            "Atıf Veren Kurum": str(r.get(aff_col) or "") if aff_col else "",
            "Eser Türü": str(r.get(type_col) or "Diğer/Bilinmiyor") if type_col else "Diğer/Bilinmiyor",
            "İsim Eşleşmesi Öz-Atıf": "Evet" if is_self else "Hayır",
            "Yıl": r.get(year_col) if year_col else "",
            "Atıf Veren Makale": str(r.get(title_col) or "") if title_col else "",
            "DOI": doi_val,
            "DOI Durumu": "Var" if doi_val.strip() else "Eksik",
        }
        if reads_col:
            row["Okuma (Reads)"] = 0 if pd.isna(reads_val) else int(reads_val)
        if cites_col:
            row["Atıf (CSV)"] = 0 if pd.isna(cites_val) else int(cites_val)
        rows_out.append(row)
    return pd.DataFrame(rows_out).drop_duplicates()


def build_html_report(
    report: dict,
    display_df: pd.DataFrame,
    summary_df: pd.DataFrame | None,
    cited_works_df: pd.DataFrame | None = None,
    reconciliation_df: pd.DataFrame | None = None,
) -> str:
    summary_html = summary_df.to_html(index=False) if summary_df is not None and not summary_df.empty else ""
    recon_html = (
        reconciliation_df.to_html(index=False)
        if reconciliation_df is not None and not reconciliation_df.empty
        else ""
    )
    works_html = (
        cited_works_df.head(300).to_html(index=False)
        if cited_works_df is not None and not cited_works_df.empty
        else ""
    )
    table_html = display_df.head(500).to_html(index=False) if not display_df.empty else ""
    return f"""<!doctype html>
<html lang="tr">
<head>
<meta charset="utf-8">
<title>Atıf Raporu - {report.get('author_id', '')}</title>
<style>
body {{ font-family: Arial, sans-serif; margin: 24px; color: #111827; }}
table {{ border-collapse: collapse; width: 100%; margin: 16px 0; font-size: 12px; }}
th, td {{ border: 1px solid #d1d5db; padding: 6px 8px; text-align: left; }}
th {{ background: #f3f4f6; }}
.no-print {{ margin-bottom: 16px; }}
@media print {{
  .no-print {{ display: none; }}
  body {{ margin: 0; font-size: 10.5px; }}
  h2, h3 {{ page-break-after: avoid; }}
  table {{ page-break-inside: auto; }}
  tr {{ page-break-inside: avoid; }}
}}
</style>
</head>
<body>
<div class="no-print">
  <button onclick="window.print()">PDF / Yazdır</button>
</div>
<h2>Atıf Analizi Raporu</h2>
<p><strong>Kaynak:</strong> {report.get('source', '')} | <strong>Profil ID:</strong> {report.get('author_id', '')} | <strong>Tarih:</strong> {report.get('generated_at', '')}</p>
<p><em>Not: Eser türü etiketi kaynak meta-verisine dayanır; Google Scholar sınıflandırmasıyla birebir örtüşmeyebilir.</em></p>
<h3>Özet</h3>
{summary_html}
<h3>Çoklu Kaynak Mutabakat / Fark</h3>
{recon_html}
<h3>Atıf Alan Eserler (İlk 300 Satır)</h3>
{works_html}
<h3>Atıf Verenler (İlk 500 Satır)</h3>
{table_html}
</body>
</html>"""


def clear_all_state():
    for k in (
        "last_report",
        "authors_cache",
        "s2_authors_cache",
        "last_query",
        "last_error",
        "active_source",
        "blocklist_authors",
        "blocklist_institutions",
    ):
        st.session_state.pop(k, None)


def apply_quick_profile():
    if DEFAULT_AUTHOR:
        st.session_state["author_query_input"] = DEFAULT_AUTHOR
    if DEFAULT_ORCID:
        st.session_state["orcid_query_input"] = DEFAULT_ORCID
    if DEFAULT_ROR:
        st.session_state["aff_query_input"] = DEFAULT_ROR
    st.session_state["trigger_quick_scan"] = True


if "author_query_input" not in st.session_state:
    st.session_state["author_query_input"] = DEFAULT_AUTHOR
if "orcid_query_input" not in st.session_state:
    st.session_state["orcid_query_input"] = DEFAULT_ORCID
if "aff_query_input" not in st.session_state:
    st.session_state["aff_query_input"] = DEFAULT_ROR

q_col1, q_col2 = st.columns([3, 1])
with q_col1:
    author_query = st.text_input("Akademisyen adı yazın", key="author_query_input", placeholder="Örn: Esra Maltas Cagil")
with q_col2:
    st.write("")
    quick_clicked = st.button("Hızlı Profil", on_click=apply_quick_profile)

orcid_query = st.text_input("ORCID (isteğe bağlı, kesin eşleşme)", key="orcid_query_input", placeholder="0000-0000-0000-0000")
affiliation_query = st.text_input(
    "Kurum / Affiliation veya ROR referansı (isteğe bağlı)",
    key="aff_query_input",
    placeholder="Örn: Selçuk Üniversitesi veya https://ror.org/045hc4v57",
)
strict_profile_aff = st.checkbox("Sadece referans kurumla eşleşen profilleri göster", value=False)
filter_works_by_aff = st.checkbox(
    "Çok kurumlu profillerde yalnızca referans kurumun geçtiği eserleri tara",
    value=False,
)
hide_self_citations = st.checkbox("Tabloda öz-atıf satırlarını gizle", value=False)
max_works = st.slider("İncelenecek maksimum eser (1000'e kadar)", 10, 1000, 100, step=10)
chunk_size = st.selectbox("Grup başına eser ID sayısı", [20, 40, 50], index=2)
max_pages_per_chunk = st.slider("Grup başına sayfa limiti (x200 atıf veren makale)", 1, 5, 1)
yearly_mode = st.radio("Yıllık atıf grafiği sayım birimi", ["Tekil Makale", "Satır (Yazar×Makale)"], horizontal=True)
enable_s2_fallback = st.checkbox("OpenAlex yanıt vermezse Semantic Scholar yedeğini dene", value=True)
show_debug = st.checkbox("Hata detaylarını göster", value=True)

with st.expander("Metodoloji, Tür Ayrımı ve Okuma (ResearchGate) Notları"):
    st.markdown(
        "- **Eser türü:** OpenAlex `type` ve `primary_location.source` bilgisinden Makale, Kongre/Bildiri, Tez, Kitap/Bölüm, Ön Baskı olarak eşlenir; Google Scholar ile birebir örtüşmeyebilir.\n"
        "- **Birebir eser–atıf eşleşmesi:** `referenced_works` üzerinden taranan eserlerinizle kesişim kontrol edilir; grup taramasında tek eşleşme yoksa aday eser listelenir.\n"
        "- **h-endeksi / i10-endeksi:** Taranan eserlerin atıf sayılarından hesaplanır; Google Scholar değerleri manuel kıyas içindir.\n"
        "- **Okuma oranı (Reads):** ResearchGate okuma verisi API ile çekilmez; CSV veya manuel alanla ayrı tutulur.\n"
        "- **Tekilleştirme & Gizlilik:** Satırlar `DOI / Eser ID + normalize yazar adı` bazında tekilleştirilir; CSV'ler yalnızca oturumda işlenir."
    )

with st.expander("Google Scholar & ResearchGate Manuel Kıyas / CSV Kontrolü (İsteğe Bağlı)"):
    g_col1, g_col2, g_col3 = st.columns(3)
    scholar_total = g_col1.number_input("Google Scholar toplam atıf (Hepsi)", min_value=0, step=1, value=0)
    scholar_h = g_col2.number_input("Google Scholar h-endeksi (Hepsi)", min_value=0, step=1, value=0)
    scholar_i10 = g_col3.number_input("Google Scholar i10-endeksi (Hepsi)", min_value=0, step=1, value=0)

    s_col1, s_col2, s_col3 = st.columns(3)
    scholar_since_year = s_col1.number_input("Scholar alt dönem başlangıç yılı", min_value=1900, max_value=2100, step=1, value=2021)
    scholar_since_total = s_col2.number_input("Scholar atıf (seçili yıldan beri)", min_value=0, step=1, value=0)
    scholar_since_h = s_col3.number_input("Scholar h-endeksi (seçili yıldan beri)", min_value=0, step=1, value=0)

    r_col1, r_col2 = st.columns(2)
    rg_reads_total = r_col1.number_input("ResearchGate toplam okuma (Reads, manuel)", min_value=0, step=1, value=0)
    rg_zero_cite_reads = r_col2.number_input("Atıfsız ama okunan eser sayısı (manuel)", min_value=0, step=1, value=0)

    uploaded_csv = st.file_uploader(
        "Ek atıf / okuma listesi CSV yükle (Reads / Okuma sütunu varsa ayrı özetlenir)",
        type=["csv"],
    )

with st.expander("Snapshot / Anlık Rapor Geri Yükleme (JSON)"):
    uploaded_snapshot = st.file_uploader("Dondurulmuş JSON snapshot yükle", type=["json"], key="snapshot_uploader")
    if uploaded_snapshot is not None:
        try:
            snap_data = json.load(uploaded_snapshot)
            if isinstance(snap_data, dict) and snap_data.get("report"):
                st.session_state["last_report"] = snap_data["report"]
                if isinstance(snap_data.get("blocklist_authors"), list):
                    st.session_state["blocklist_authors"] = snap_data["blocklist_authors"]
                if isinstance(snap_data.get("blocklist_institutions"), list):
                    st.session_state["blocklist_institutions"] = snap_data["blocklist_institutions"]
                st.success("Snapshot oturuma geri yüklendi.")
        except Exception as snap_exc:
            st.warning(f"Snapshot okunamadı: {snap_exc}")

col_run, col_clear = st.columns([2, 1])
run_scan = col_run.button("Analizi Başlat / Yenile", type="primary") or bool(st.session_state.pop("trigger_quick_scan", False))
if col_clear.button("Önceki Raporu Temizle"):
    clear_all_state()
    st.rerun()

query_clean = author_query.strip()
orcid_clean = normalize_orcid(orcid_query)
ror_clean = extract_ror_id(affiliation_query)
lookup_key = orcid_clean or query_clean or ror_clean
if st.session_state.get("last_query") and st.session_state["last_query"] != lookup_key and run_scan:
    clear_all_state()

if run_scan and lookup_key:
    st.session_state["last_query"] = lookup_key
    st.session_state.pop("last_report", None)
    st.session_state.pop("last_error", None)

    try:
        authors = search_authors(
            query_clean,
            OPENALEX_MAILTO,
            OPENALEX_API_KEY,
            orcid_filter=orcid_clean,
            ror_filter=ror_clean if strict_profile_aff else "",
        )
        st.session_state["authors_cache"] = authors or []
        st.session_state.pop("s2_authors_cache", None)
        st.session_state["active_source"] = "openalex"
        if not authors:
            st.info("OpenAlex'te bu kriterle eşleşen profil bulunamadı.")
    except Exception as exc:
        st.session_state["authors_cache"] = []
        st.session_state["last_error"] = f"OpenAlex arama hatası: {exc}"
        st.warning("OpenAlex şu an yanıt vermiyor; önbellekteki son rapor (varsa) korunur.")
        if show_debug:
            st.code(st.session_state["last_error"])

        if enable_s2_fallback and query_clean:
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
                if show_debug:
                    st.code(f"Semantic Scholar arama hatası: {s2_exc}")
        else:
            st.session_state["active_source"] = "none"

active_source = st.session_state.get("active_source", "openalex")
authors = st.session_state.get("authors_cache", [])
s2_authors = st.session_state.get("s2_authors_cache", [])

if active_source == "openalex" and authors:
    filtered_authors, fallback_used = filter_and_rank_authors(authors, affiliation_query, strict_profile_aff, is_s2=False)
    if fallback_used:
        st.info("Referans kurumla doğrudan eşleşen profil bulunamadı; tüm aday profiller gösteriliyor.")

    options = {}
    for a in filtered_authors:
        raw_id = a.get("id") or ""
        if not raw_id:
            continue
        aff_label = extract_openalex_author_affiliation(a)
        orcid_badge = f" | ORCID: {normalize_orcid(a.get('orcid') or '')}" if normalize_orcid(a.get("orcid") or "") else ""
        aff_part = f" — {aff_label}" if aff_label else ""
        label = f"{a.get('display_name', 'Bilinmeyen')} ({a.get('works_count', 0)} eser){orcid_badge}{aff_part}"
        options[label] = raw_id.split("/")[-1]

    if options:
        selected_label = st.selectbox("Profil seçin (OpenAlex)", list(options.keys()))
        author_id = options[selected_label]
        fetch_now = st.button("Seçili Profilin Atıflarını Getir")

        if run_scan or fetch_now:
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
                matched_works = [w for w in author_works if work_matches_author_affiliation(w, author_id, affiliation_query)]
                if matched_works:
                    author_works = matched_works
                else:
                    st.warning("Çekilen eserlerde referans kurum eşleşmesi bulunamadı; tüm eserler taranıyor.")

            work_ids = [w["id"].split("/")[-1] for w in author_works if w.get("id")]
            if work_ids:
                h_calc, i10_calc = compute_h_i10([w.get("cited_by_count") or 0 for w in author_works])
                total_work_citations = sum(int(w.get("cited_by_count") or 0) for w in author_works)

                work_title_map = {}
                cited_works = []
                coauthors = set()
                coauthor_pairs = []

                for w in author_works:
                    wid = w["id"].split("/")[-1]
                    wtitle = w.get("title") or ""
                    work_title_map[wid] = wtitle
                    doi_raw = (w.get("doi") or "").replace("https://doi.org/", "").strip()
                    w_type_tr, _ = map_work_type(w)
                    cited_works.append(
                        {
                            "Eser ID": wid,
                            "Başlık": wtitle,
                            "Yıl": w.get("publication_year") or "",
                            "Eser Türü": w_type_tr,
                            "Atıf Sayısı": int(w.get("cited_by_count") or 0),
                            "DOI": doi_raw,
                            "DOI Durumu": "Var" if doi_raw else "Eksik",
                            "Bağlantı": f"https://doi.org/{doi_raw}" if doi_raw else (w.get("id") or ""),
                        }
                    )
                    for auth in w.get("authorships", []):
                        a_info = auth.get("author") or {}
                        aid = (a_info.get("id") or "").split("/")[-1]
                        aname = a_info.get("display_name") or ""
                        if aid and aid != author_id:
                            coauthors.add(aid)
                            if aname:
                                coauthor_pairs.append({"Ortak Yazar": aname, "Eser": wtitle})

                chunks = [tuple(work_ids[i : i + chunk_size]) for i in range(0, len(work_ids), chunk_size)]
                progress = st.progress(0)
                status = st.empty()

                rows = []
                citing_work_keys = set()
                seen_keys = set()
                chunk_id_set = set(work_ids)

                for idx, chunk in enumerate(chunks, start=1):
                    status.text(f"Atıf grupları taranıyor: {idx} / {len(chunks)}")
                    citing_works = fetch_citing_chunk(chunk, max_pages_per_chunk, OPENALEX_MAILTO, OPENALEX_API_KEY)
                    chunk_set = set(chunk)

                    for w in citing_works:
                        wid = (w.get("id") or "").split("/")[-1]
                        doi_raw = (w.get("doi") or "").replace("https://doi.org/", "").strip()
                        work_key = (doi_raw or wid or w.get("title") or "").lower()
                        if work_key:
                            citing_work_keys.add(work_key)
                        w_title = w.get("title") or ""
                        year = w.get("publication_year") or ""
                        oa_status = ((w.get("open_access") or {}).get("oa_status") or "")
                        work_type_tr, work_type_raw = map_work_type(w)
                        work_url = f"https://doi.org/{doi_raw}" if doi_raw else (w.get("id") or "")

                        refs = [str(x).split("/")[-1] for x in (w.get("referenced_works") or [])]
                        matched_refs = [r for r in refs if r in chunk_set]
                        if not matched_refs:
                            matched_refs = [r for r in refs if r in chunk_id_set]
                        if matched_refs:
                            cited_work_label = "; ".join(work_title_map.get(r, r) for r in matched_refs[:3])
                            match_type = "Birebir (referenced_works)"
                        else:
                            cited_work_label = "; ".join(work_title_map.get(r, r) for r in chunk[:2])
                            match_type = "Grup Adayı"

                        for auth in w.get("authorships", []):
                            a_info = auth.get("author") or {}
                            name = a_info.get("display_name")
                            aid = (a_info.get("id") or "").split("/")[-1]
                            aff_str = extract_openalex_institutions(auth)
                            countries = []
                            for inst in auth.get("institutions") or []:
                                c = (inst or {}).get("country_code")
                                if c and c not in countries:
                                    countries.append(c)
                            if name:
                                dedup_key = (work_key, normalize_text(name))
                                if dedup_key in seen_keys:
                                    continue
                                seen_keys.add(dedup_key)
                                rows.append(
                                    {
                                        "Atıf Veren Yazar": name,
                                        "Atıf Veren Kurum": aff_str,
                                        "Ülke": ", ".join(countries),
                                        "Açık Erişim": oa_status,
                                        "Eser Türü": work_type_tr,
                                        "Ham Tür": work_type_raw,
                                        "Atıf Alan Eserim": cited_work_label,
                                        "Eşleşme Tipi": match_type,
                                        "Öz-Atıf mı?": "Evet" if aid == author_id else "Hayır",
                                        "Eski Ortak Yazar mı?": "Evet" if aid in coauthors else "Hayır",
                                        "Yıl": year,
                                        "Atıf Veren Makale": w_title,
                                        "DOI": doi_raw,
                                        "DOI Durumu": "Var" if doi_raw else "Eksik",
                                        "Kaynak Bağlantısı": work_url,
                                    }
                                )
                    progress.progress(idx / len(chunks))

                status.empty()
                st.session_state["last_report"] = {
                    "source": "OpenAlex",
                    "author_id": author_id,
                    "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "affiliation_ref": affiliation_query.strip(),
                    "work_count": len(work_ids),
                    "total_fetched_works": total_fetched_works,
                    "citing_work_count": len(citing_work_keys),
                    "h_index": h_calc,
                    "i10_index": i10_calc,
                    "total_work_citations": total_work_citations,
                    "cited_works": cited_works,
                    "coauthors": coauthor_pairs,
                    "rows": rows,
                }
            else:
                st.info("Bu profil için taranabilir eser bulunamadı.")

elif active_source == "s2" and s2_authors:
    filtered_s2, fallback_used = filter_and_rank_authors(s2_authors, affiliation_query, strict_profile_aff, is_s2=True)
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
if report:
    source_label = report.get("source", "OpenAlex")
    safe_source = source_label.lower().split()[0]
    cited_works_df = pd.DataFrame(report.get("cited_works") or [])
    df = pd.DataFrame(report.get("rows") or [])
    if not df.empty and "Eser Türü" not in df.columns:
        df["Eser Türü"] = "Diğer/Bilinmiyor"

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Taranan Eser Atıf Toplamı", int(report.get("total_work_citations", 0)))
    m2.metric("h-endeksi (Eser Bazlı)", int(report.get("h_index", 0)))
    m3.metric("i10-endeksi (Eser Bazlı)", int(report.get("i10_index", 0)))
    if rg_reads_total > 0 and report.get("total_work_citations", 0) > 0:
        ratio = rg_reads_total / report["total_work_citations"]
        m4.metric("Okuma / Atıf (Manuel)", f"{ratio:.2f}x")
    else:
        m4.metric("Atıfsız Okunan Eser (Manuel)", int(rg_zero_cite_reads))

    st.caption(
        f"Son tarama: {report.get('generated_at', '-')} | "
        f"Referans kurum: {report.get('affiliation_ref') or '-'} | "
        f"Taranan eser: {report['work_count']} / {report.get('total_fetched_works', report['work_count'])}"
    )

    if not cited_works_df.empty:
        missing_doi_works = int((cited_works_df.get("DOI Durumu", "") == "Eksik").sum()) if "DOI Durumu" in cited_works_df.columns else 0
        if missing_doi_works > 0:
            st.warning(f"Kendi eserlerinizde DOI'si eksik {missing_doi_works} kayıt var; tekilleştirme başlık/ID ile yapılmıştır.")
        st.subheader(f"Atıf Alan Eserleriniz ({source_label} — Kendi Makaleleriniz)")
        show_df(cited_works_df)
        st.download_button(
            "Atıf Alan Eserler CSV",
            data=cited_works_df.to_csv(index=False).encode("utf-8-sig"),
            file_name=f"{report['author_id']}_{safe_source}_cited_works.csv",
            mime="text/csv",
        )
        st.caption("En çok atıf alan eserleriniz (mavi görünüm — ilk 15 eser).")
        render_cited_works_blue_chart(cited_works_df)

    filtered_df = pd.DataFrame()
    summary_df = None
    reconciliation_df = None
    external_df = pd.DataFrame()
    top15_df = pd.DataFrame()

    if not df.empty:
        with st.expander("Hariç Tutma Listesi (Blocklist — Yanlış Eşleşme Temizleme)"):
            bl_upload = st.file_uploader("Blocklist JSON içe aktar", type=["json"], key="bl_json_uploader")
            if bl_upload is not None:
                try:
                    bl_data = json.load(bl_upload)
                    if isinstance(bl_data, dict):
                        st.session_state["blocklist_authors"] = [str(x) for x in (bl_data.get("authors") or [])]
                        st.session_state["blocklist_institutions"] = [str(x) for x in (bl_data.get("institutions") or [])]
                except Exception as bl_exc:
                    st.warning(f"Blocklist okunamadı: {bl_exc}")

            blocked_authors = st.multiselect(
                "Rapordan çıkarılacak yazarlar",
                options=sorted(set(df["Atıf Veren Yazar"].dropna().tolist()) | set(st.session_state.get("blocklist_authors", []))),
                default=[x for x in st.session_state.get("blocklist_authors", []) if x in set(df["Atıf Veren Yazar"].dropna().tolist())],
            )
            inst_series = df["Atıf Veren Kurum"].dropna().astype(str)
            inst_options = sorted({x.strip() for part in inst_series for x in part.split(";") if x.strip()} | set(st.session_state.get("blocklist_institutions", [])))
            blocked_insts = st.multiselect(
                "Rapordan çıkarılacak kurumlar",
                options=inst_options,
                default=[x for x in st.session_state.get("blocklist_institutions", []) if x in set(inst_options)],
            )
            st.session_state["blocklist_authors"] = blocked_authors
            st.session_state["blocklist_institutions"] = blocked_insts

            bl_payload = json.dumps(
                {"authors": blocked_authors, "institutions": blocked_insts},
                ensure_ascii=False,
                indent=2,
            ).encode("utf-8")
            st.download_button(
                "Blocklist JSON İndir",
                data=bl_payload,
                file_name=f"{report['author_id']}_blocklist.json",
                mime="application/json",
            )

        f_col1, f_col2, f_col3, f_col4 = st.columns(4)
        search_text = f_col1.text_input("Tabloda yazar / makale / kurum / eser ara", value="")
        years_valid = sorted(
            {int(y) for y in pd.to_numeric(df["Yıl"], errors="coerce").dropna() if 1900 <= int(y) <= 2100}
        )
        if years_valid:
            year_range = f_col2.select_slider("Yıl aralığı", options=years_valid, value=(years_valid[0], years_valid[-1]))
        else:
            year_range = None
        selected_types = f_col3.multiselect(
            "Eser türü",
            options=sorted(df["Eser Türü"].dropna().unique().tolist()),
            default=[],
        )
        only_oa = f_col4.checkbox("Yalnızca açık erişim (OA)", value=False)

        filtered_df = df.copy()
        if hide_self_citations:
            filtered_df = filtered_df[filtered_df["Öz-Atıf mı?"] == "Hayır"]
        if blocked_authors:
            filtered_df = filtered_df[~filtered_df["Atıf Veren Yazar"].isin(blocked_authors)]
        if blocked_insts:
            filtered_df = filtered_df[
                ~filtered_df["Atıf Veren Kurum"].apply(lambda s: any(b in str(s) for b in blocked_insts))
            ]
        if search_text.strip():
            q = normalize_text(search_text)
            mask = (
                filtered_df["Atıf Veren Yazar"].apply(lambda s: q in normalize_text(s))
                | filtered_df["Atıf Veren Kurum"].apply(lambda s: q in normalize_text(s))
                | filtered_df["Atıf Veren Makale"].apply(lambda s: q in normalize_text(s))
                | filtered_df.get("Atıf Alan Eserim", "").astype(str).apply(lambda s: q in normalize_text(s))
            )
            filtered_df = filtered_df[mask]
        if year_range:
            y_num = pd.to_numeric(filtered_df["Yıl"], errors="coerce")
            filtered_df = filtered_df[(y_num >= year_range[0]) & (y_num <= year_range[1])]
        if selected_types:
            filtered_df = filtered_df[filtered_df["Eser Türü"].isin(selected_types)]
        if only_oa and "Açık Erişim" in filtered_df.columns:
            filtered_df = filtered_df[
                filtered_df["Açık Erişim"].astype(str).str.lower().isin({"gold", "green", "hybrid", "bronze", "diamond"})
            ]

        total_rows_n = max(1, len(df))
        self_rows_n = int((df["Öz-Atıf mı?"] == "Evet").sum())
        coauth_rows_n = int((df["Eski Ortak Yazar mı?"] == "Evet").sum())
        ext_rows_n = int((df["Öz-Atıf mı?"] == "Hayır").sum())
        unique_ext_insts = len({x.strip() for s in df[df["Öz-Atıf mı?"] == "Hayır"]["Atıf Veren Kurum"].dropna() for x in str(s).split(";") if x.strip()})
        unique_ext_countries = len({x.strip() for s in df[df["Öz-Atıf mı?"] == "Hayır"]["Ülke"].dropna() for x in str(s).split(",") if x.strip()})

        b1, b2, b3, b4 = st.columns(4)
        b1.metric("Dış Atıf Oranı", f"%{(ext_rows_n / total_rows_n) * 100:.1f}")
        b2.metric("Öz-Atıf Payı", f"%{(self_rows_n / total_rows_n) * 100:.1f}")
        b3.metric("Eski Ortak Yazar Payı", f"%{(coauth_rows_n / total_rows_n) * 100:.1f}")
        b4.metric("Dış Kurum / Ülke", f"{unique_ext_insts} / {unique_ext_countries}")

        missing_doi_citing = int((filtered_df.get("DOI Durumu", "") == "Eksik").sum()) if "DOI Durumu" in filtered_df.columns else 0
        if missing_doi_citing > 0:
            st.caption(f"Uyarı: Atıf veren satırların {missing_doi_citing} tanesinde DOI eksik.")

        st.subheader(f"Atıf Verenler ({source_label} — İsim İsim)")
        st.caption("Not: Eser türü etiketi kaynak meta-verisine dayanır; Google Scholar sınıflandırmasıyla birebir örtüşmeyebilir.")
        show_df(filtered_df)

        external_df = filtered_df[filtered_df["Öz-Atıf mı?"] == "Hayır"]
        if not external_df.empty:
            coauthor_map = external_df.groupby("Atıf Veren Yazar")["Eski Ortak Yazar mı?"].agg(
                lambda s: "Eski Ortak Yazar" if (s == "Evet").any() else "Dış Yazar"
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

            dedup_works_df = filtered_df.drop_duplicates(subset=["DOI", "Atıf Veren Makale"])
            type_counts = dedup_works_df["Eser Türü"].value_counts().to_dict()
            type_summary_str = ", ".join(f"{k}: {v}" for k, v in type_counts.items())

            summary_row = {
                "Kaynak": source_label,
                "Tarama Zamanı": report.get("generated_at", ""),
                "Referans Kurum": report.get("affiliation_ref", ""),
                "Taranan / Bulunan Eser": f"{report['work_count']} / {report.get('total_fetched_works', report['work_count'])}",
                "Eser Atıf Toplamı": int(report.get("total_work_citations", 0)),
                "h-endeksi (Eser)": int(report.get("h_index", 0)),
                "i10-endeksi (Eser)": int(report.get("i10_index", 0)),
                "Atıf Veren Makale": report["citing_work_count"],
                "Tür Kırılımı (Tekil Eser)": type_summary_str,
                "Dış Atıf Kaydı (Yazar×Makale)": len(external_df),
                "Eşsiz Dış Yazar": int(counts.shape[0]),
                "İlk 15 Dışı Satır Toplamı": other_total,
                "Eski Ortak Yazar Atıf Satırı": int((external_df["Eski Ortak Yazar mı?"] == "Evet").sum()),
            }
            if scholar_total > 0:
                summary_row["Google Scholar Atıf"] = int(scholar_total)
                summary_row["Scholar - Taranan Atıf Farkı"] = int(scholar_total) - int(report.get("total_work_citations", 0))
            if scholar_h > 0:
                summary_row["Google Scholar h"] = int(scholar_h)
            if scholar_i10 > 0:
                summary_row["Google Scholar i10"] = int(scholar_i10)
            if scholar_since_total > 0:
                summary_row[f"Scholar Atıf ({scholar_since_year}+)"] = int(scholar_since_total)
            if scholar_since_h > 0:
                summary_row[f"Scholar h ({scholar_since_year}+)"] = int(scholar_since_h)
            if rg_reads_total > 0:
                summary_row["ResearchGate Reads (Manuel)"] = int(rg_reads_total)
            if rg_zero_cite_reads > 0:
                summary_row["Atıfsız Okunan Eser (Manuel)"] = int(rg_zero_cite_reads)
            summary_df = pd.DataFrame([summary_row])

            recon_rows = [
                {
                    "Kaynak": source_label,
                    "Toplam Atıf": int(report.get("total_work_citations", 0)),
                    "h-endeksi": int(report.get("h_index", 0)),
                    "i10-endeksi": int(report.get("i10_index", 0)),
                    "Fark (Scholar - Kaynak)": (int(scholar_total) - int(report.get("total_work_citations", 0))) if scholar_total > 0 else None,
                }
            ]
            if scholar_total > 0 or scholar_h > 0 or scholar_i10 > 0:
                recon_rows.append(
                    {
                        "Kaynak": "Google Scholar (Manuel)",
                        "Toplam Atıf": int(scholar_total),
                        "h-endeksi": int(scholar_h),
                        "i10-endeksi": int(scholar_i10),
                        "Fark (Scholar - Kaynak)": 0,
                    }
                )
            reconciliation_df = pd.DataFrame(recon_rows)

        snap_bytes = json.dumps(
            {
                "report": report,
                "blocklist_authors": st.session_state.get("blocklist_authors", []),
                "blocklist_institutions": st.session_state.get("blocklist_institutions", []),
            },
            ensure_ascii=False,
        ).encode("utf-8")

        dl1, dl2, dl3, dl4 = st.columns(4)
        dl1.download_button(
            "Atıf Satırları CSV",
            data=filtered_df.to_csv(index=False).encode("utf-8-sig"),
            file_name=f"{report['author_id']}_{safe_source}_citing_papers.csv",
            mime="text/csv",
        )
        if summary_df is not None:
            dl2.download_button(
                "Özet Rapor CSV",
                data=summary_df.to_csv(index=False).encode("utf-8-sig"),
                file_name=f"{report['author_id']}_{safe_source}_summary.csv",
                mime="text/csv",
            )
        dl3.download_button(
            "Raporu HTML İndir",
            data=build_html_report(report, filtered_df, summary_df, cited_works_df, reconciliation_df).encode("utf-8"),
            file_name=f"{report['author_id']}_{safe_source}_report.html",
            mime="text/html",
        )
        dl4.download_button(
            "Snapshot JSON",
            data=snap_bytes,
            file_name=f"{report['author_id']}_{safe_source}_snapshot.json",
            mime="application/json",
        )

        st.subheader(f"Eser Türü Dağılımı ({source_label})")
        render_type_distribution_chart(filtered_df)

        render_yearly_citations_chart(filtered_df, source_label, mode=yearly_mode)

        if not external_df.empty and not top15_df.empty:
            st.subheader(f"En Çok Atıf Veren Yazarlar ({source_label}, Öz-Atıf Hariç)")
            st.caption("Mobil uyumlu yatay görünüm — tüm yazar adları kesilmeden listelenir.")
            render_red_bar_chart(top15_df)

            c_left, c_right = st.columns(2)
            inst_counts = (
                pd.Series([x.strip() for s in external_df["Atıf Veren Kurum"].dropna() for x in str(s).split(";") if x.strip()])
                .value_counts()
                .head(10)
                .reset_index()
            )
            if not inst_counts.empty:
                inst_counts.columns = ["Kurum", "Atıf Satırı"]
                with c_left:
                    render_top_bar_chart(inst_counts, "Kurum", "Atıf Satırı", "İlk 10 Dış Kurum", "#4f46e5")

            country_counts = (
                pd.Series([x.strip() for s in external_df["Ülke"].dropna() for x in str(s).split(",") if x.strip()])
                .value_counts()
                .head(10)
                .reset_index()
            )
            if not country_counts.empty:
                country_counts.columns = ["Ülke", "Atıf Satırı"]
                with c_right:
                    render_top_bar_chart(country_counts, "Ülke", "Atıf Satırı", "İlk 10 Ülke", "#0891b2")

            co_df = pd.DataFrame(report.get("coauthors") or [])
            if not co_df.empty:
                st.subheader("Tekrarlayan Ortak Yazar Özeti")
                co_summary = co_df.groupby("Ortak Yazar")["Eser"].nunique().reset_index(name="Ortak Eser Sayısı").sort_values("Ortak Eser Sayısı", ascending=False).head(15)
                show_df(co_summary)

            st.subheader("Özet Satırı")
            show_df(summary_df)

            if reconciliation_df is not None and not reconciliation_df.empty:
                st.subheader("Çoklu Kaynak Mutabakat / Fark")
                show_df(reconciliation_df)

if uploaded_csv is not None:
    extra_df = normalize_uploaded_csv(uploaded_csv, author_query)
    st.subheader("Ek CSV Karşılaştırma (Ham / Kontrol Amaçlı)")
    st.caption("Not: Bu kayıtlar ana veriye karıştırılmaz; yalnızca bu oturumda işlenir.")
    if not extra_df.empty:
        if "Okuma (Reads)" in extra_df.columns:
            zero_cite_df = (
                extra_df[extra_df.get("Atıf (CSV)", 0) == 0]
                if "Atıf (CSV)" in extra_df.columns
                else extra_df[extra_df["Okuma (Reads)"] > 0]
            )
            k1, k2 = st.columns(2)
            k1.metric("CSV Toplam Okuma (Reads)", int(extra_df["Okuma (Reads)"].sum()))
            k2.metric("Okuması Olan Kayıt Sayısı", int((extra_df["Okuma (Reads)"] > 0).sum()))
            if not zero_cite_df.empty:
                st.caption("Atıfsız ama okuma kaydı bulunan satırlar:")
                show_df(zero_cite_df)
        show_df(extra_df)
    else:
        st.info("Yüklenen CSV dosyasında okunabilir satır bulunamadı.")

st.caption("Not: Uygulama ziyaretçi kimliği kaydetmez; analitik scripti yalnızca Streamlit Secrets üzerinden tanımlanırsa çalışır.")
