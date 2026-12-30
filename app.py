import csv
import io
import json
import time
import urllib.error
import urllib.parse
import urllib.request

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

st.set_page_config(page_title="OpenAlex Akademisyen Atıf İnceleyici", layout="wide")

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
    try:
        analytics_html = st.secrets.get("ANALYTICS_HTML", "")
    except Exception:
        analytics_html = ""
    if analytics_html and str(analytics_html).strip():
        components.html(str(analytics_html), height=0, width=0)


def fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers=HEADERS)
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt == 0:
                time.sleep(2)
                continue
            return {}
        except Exception:
            return {}
    return {}


def short_id(val: str) -> str:
    return (val or "").rstrip("/").split("/")[-1]


@st.cache_data(ttl=3600, show_spinner=False)
def search_authors(query: str, affiliation: str = "") -> list[dict]:
    combined = " ".join(p.strip() for p in [query, affiliation] if p and p.strip())
    if not combined:
        return []
    url = f"https://api.openalex.org/authors?search={urllib.parse.quote(combined)}&per-page=8"
    data = fetch_json(url)
    results = data.get("results", [])
    if not results and affiliation.strip():
        url = f"https://api.openalex.org/authors?search={urllib.parse.quote(query.strip())}&per-page=8"
        results = fetch_json(url).get("results", [])
    return results


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_author_works(author_id: str, max_works: int) -> list[dict]:
    works = []
    cursor = "*"
    while len(works) < max_works and cursor:
        page_size = min(200, max_works - len(works))
        params = urllib.parse.urlencode({
            "filter": f"author.id:{author_id}",
            "sort": "cited_by_count:desc",
            "per-page": page_size,
            "cursor": cursor,
            "select": "id,title,publication_year,cited_by_count,authorships,referenced_works",
        })
        data = fetch_json(f"https://api.openalex.org/works?{params}")
        batch = data.get("results", [])
        if not batch:
            break
        works.extend(batch)
        cursor = (data.get("meta") or {}).get("next_cursor")
        time.sleep(0.1)
    return works[:max_works]


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_citing_chunk(chunk_ids: tuple, max_pages: int) -> list[dict]:
    results = []
    cursor = "*"
    pages = 0
    chunk_filter = "|".join(chunk_ids)
    while cursor and pages < max_pages:
        params = urllib.parse.urlencode({
            "filter": f"cites:{chunk_filter}",
            "per-page": 200,
            "cursor": cursor,
            "select": "id,title,publication_year,authorships,referenced_works",
        })
        data = fetch_json(f"https://api.openalex.org/works?{params}")
        batch = data.get("results", [])
        if not batch:
            break
        results.extend(batch)
        cursor = (data.get("meta") or {}).get("next_cursor")
        pages += 1
        time.sleep(0.15)
    return results


def format_institution(author_obj: dict) -> str:
    for key in ("affiliations", "last_known_institutions"):
        items = author_obj.get(key) or []
        if items:
            first = items[0]
            inst = (first.get("institution") or first).get("display_name")
            if inst:
                return inst
    return ""


def extract_author_names(work: dict) -> list[str]:
    return [
        a["author"]["display_name"]
        for a in work.get("authorships", [])
        if (a.get("author") or {}).get("display_name")
    ]


def to_csv_bytes(rows: list[dict]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_FIELDNAMES)
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8-sig")


inject_analytics()
st.title("OpenAlex Akademisyen Atıf İnceleyici")

col1, col2 = st.columns([2, 1])
with col1:
    author_query = st.text_input("Akademisyen adı yazın", value="Esra Maltas Cagil")
with col2:
    affiliation_query = st.text_input("Kurum / Affiliation (opsiyonel)", value="")

max_works = st.slider("İncelenecek maksimum eser (1000'e kadar)", 10, 1000, 200, step=10)
chunk_size = st.selectbox("Grup başına eser ID sayısı", [20, 40, 50], index=1)
max_pages = st.slider("Grup başına sayfa limiti (x200 atıf veren makale)", 1, 5, 2)

authors = search_authors(author_query, affiliation_query) if author_query.strip() else []
if not authors:
    st.info("Aday profil bulunamadı; adı veya kurumu kontrol edip tekrar deneyin.")
    st.stop()

labels = []
label_to_id = {}
for a in authors:
    aid = short_id(a.get("id", ""))
    inst = format_institution(a)
    inst_txt = f" — {inst}" if inst else ""
    lbl = f"{a.get('display_name', '')}{inst_txt} ({a.get('works_count', 0)} eser | {aid})"
    labels.append(lbl)
    label_to_id[lbl] = aid

selected_label = st.selectbox("Profil seçin", labels)
author_id = label_to_id[selected_label]

if st.button("Analizi Başlat", type="primary"):
    with st.spinner("OpenAlex verileri çekiliyor..."):
        author_works = fetch_author_works(author_id, max_works)
        works_by_id = {short_id(w.get("id", "")): w for w in author_works if w.get("id")}
        work_ids = list(works_by_id.keys())

        coauthors = set()
        for w in author_works:
            for auth in w.get("authorships", []):
                aid = short_id((auth.get("author") or {}).get("id", ""))
                if aid and aid != author_id:
                    coauthors.add(aid)

        chunks = [tuple(work_ids[i : i + chunk_size]) for i in range(0, len(work_ids), chunk_size)]
        rows = []
        edge_rows = []
        seen_edges = set()

        for chunk in chunks:
            citing_works = fetch_citing_chunk(chunk, max_pages)
            chunk_set = set(chunk)
            for w in citing_works:
                wid = short_id(w.get("id", ""))
                w_title = w.get("title") or ""
                year = w.get("publication_year") or ""
                w_authors = extract_author_names(w)
                w_authors_str = "; ".join(w_authors)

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

        st.session_state["atif_sonuc"] = {
            "author_id": author_id,
            "works_count": len(work_ids),
            "rows": rows,
            "edge_rows": edge_rows,
        }

res = st.session_state.get("atif_sonuc")
if res and res["rows"]:
    df = pd.DataFrame(res["rows"])
    st.dataframe(df, use_container_width=True)

    c1, c2 = st.columns(2)
    with c1:
        st.download_button(
            "Yazar×Makale CSV İndir",
            data=df.to_csv(index=False).encode("utf-8-sig"),
            file_name=f"{res['author_id']}_openalex_atif_verenler.csv",
            mime="text/csv",
        )
    with c2:
        if res["edge_rows"]:
            st.download_button(
                "Satır Bazlı Eşleşme CSV İndir",
                data=to_csv_bytes(res["edge_rows"]),
                file_name=f"{res['author_id']}_atif_eslesmeleri.csv",
                mime="text/csv",
            )

    ext_df = df[df["Öz-Atıf mı?"] == "Hayır"]
    if not ext_df.empty:
        top15 = ext_df["Atıf Veren Yazar"].value_counts().head(15)
        st.subheader("En Çok Atıf Veren Yazarlar (Öz-Atıf Hariç)")
        st.bar_chart(top15)
