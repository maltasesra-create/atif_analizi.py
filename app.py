import csv
import io
import json
import time
import urllib.error
import urllib.parse
import urllib.request

import streamlit as st
import streamlit.components.v1 as components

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
    if analytics_html:
        components.html(analytics_html, height=0, width=0)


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


def short_id(openalex_id: str) -> str:
    return (openalex_id or "").rstrip("/").split("/")[-1]


def extract_authors(work: dict) -> list[str]:
    names = []
    for auth in work.get("authorships", []):
        author = auth.get("author") or {}
        name = author.get("display_name")
        if name:
            names.append(name)
    return names


def find_author_id(author_name: str) -> str | None:
    q = urllib.parse.quote(author_name.strip())
    url = f"https://api.openalex.org/authors?search={q}&per-page=1"
    data = fetch_json(url)
    results = data.get("results", [])
    if not results:
        return None
    return short_id(results[0].get("id", ""))


def fetch_author_works(author_name: str, max_works: int) -> list[dict]:
    author_id = find_author_id(author_name)
    works = []
    page = 1
    per_page = 200

    while len(works) < max_works:
        if author_id:
            url = (
                "https://api.openalex.org/works"
                f"?filter=author.id:{urllib.parse.quote(author_id)}"
                f"&per-page={per_page}&page={page}"
            )
        else:
            url = (
                "https://api.openalex.org/works"
                f"?search={urllib.parse.quote(author_name)}"
                f"&per-page={per_page}&page={page}"
            )
        data = fetch_json(url)
        results = data.get("results", [])
        if not results:
            break
        works.extend(results)
        if len(results) < per_page:
            break
        page += 1
        time.sleep(0.15)

    return works[:max_works]


def fetch_citing_works_for_group(work_ids: list[str], page_limit: int) -> list[tuple[str, dict]]:
    pairs = []
    joined = "|".join(short_id(wid) for wid in work_ids if wid)
    if not joined:
        return pairs

    for page in range(1, page_limit + 1):
        url = (
            "https://api.openalex.org/works"
            f"?filter=cites:{urllib.parse.quote(joined)}"
            f"&per-page=200&page={page}"
        )
        data = fetch_json(url)
        results = data.get("results", [])
        if not results:
            break
        for cw in results:
            referenced = {short_id(r) for r in cw.get("referenced_works", [])}
            matched_targets = [short_id(wid) for wid in work_ids if short_id(wid) in referenced]
            for tid in matched_targets:
                pairs.append((tid, cw))
        if len(results) < 200:
            break
        time.sleep(0.15)

    return pairs


def build_citation_rows(author_name: str, max_works: int, group_size: int, page_limit: int):
    works = fetch_author_works(author_name, max_works=max_works)
    works_by_id = {short_id(w.get("id", "")): w for w in works if w.get("id")}
    work_ids = list(works_by_id.keys())

    rows = []
    seen_pairs = set()

    # 1) Akademisyenin kendi eserleri arasındaki liste içi atıflar
    for src_id, src_work in works_by_id.items():
        src_authors = extract_authors(src_work)
        src_title = src_work.get("title") or ""
        src_year = src_work.get("publication_year") or ""
        src_authors_str = "; ".join(src_authors)

        for ref_id in src_work.get("referenced_works", []):
            dst_id = short_id(ref_id)
            if dst_id not in works_by_id:
                continue
            dst_work = works_by_id[dst_id]
            dst_authors = extract_authors(dst_work)
            scope = "internal_self" if set(src_authors) & set(dst_authors) else "internal_cross"
            key = (scope, src_id, dst_id)
            if key in seen_pairs:
                continue
            seen_pairs.add(key)
            rows.append(
                {
                    "citation_scope": scope,
                    "citing_work_title": src_title,
                    "citing_authors": src_authors_str,
                    "citing_work_id": src_id,
                    "citing_year": src_year,
                    "cited_work_title": dst_work.get("title") or "",
                    "cited_authors": "; ".join(dst_authors),
                    "cited_work_id": dst_id,
                    "cited_year": dst_work.get("publication_year") or "",
                }
            )

    # 2) Gruplar halinde atıf alan eserlere gelen dış atıflar
    for i in range(0, len(work_ids), group_size):
        chunk = work_ids[i : i + group_size]
        for dst_id, cw in fetch_citing_works_for_group(chunk, page_limit=page_limit):
            cw_id = short_id(cw.get("id", ""))
            if cw_id == dst_id:
                continue
            scope = "internal_citing" if cw_id in works_by_id else "external_citing"
            key = (scope, cw_id, dst_id)
            if key in seen_pairs:
                continue
            seen_pairs.add(key)
            dst_work = works_by_id.get(dst_id, {})
            rows.append(
                {
                    "citation_scope": scope,
                    "citing_work_title": cw.get("title") or "",
                    "citing_authors": "; ".join(extract_authors(cw)),
                    "citing_work_id": cw_id,
                    "citing_year": cw.get("publication_year") or "",
                    "cited_work_title": dst_work.get("title") or "",
                    "cited_authors": "; ".join(extract_authors(dst_work)),
                    "cited_work_id": dst_id,
                    "cited_year": dst_work.get("publication_year") or "",
                }
            )
        time.sleep(0.1)

    # 3) Hiç satır üretmemiş eserler de CSV'de yer alsın
    present_cited = {r["cited_work_id"] for r in rows}
    for wid, w in works_by_id.items():
        if wid not in present_cited:
            rows.append(
                {
                    "citation_scope": "no_citation_found",
                    "citing_work_title": "",
                    "citing_authors": "",
                    "citing_work_id": "",
                    "citing_year": "",
                    "cited_work_title": w.get("title") or "",
                    "cited_authors": "; ".join(extract_authors(w)),
                    "cited_work_id": wid,
                    "cited_year": w.get("publication_year") or "",
                }
            )

    return works_by_id, rows


def records_to_csv_bytes(rows: list[dict]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_FIELDNAMES)
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8-sig")


def main() -> None:
    st.set_page_config(page_title="OpenAlex Akademisyen Atıf İnceleyici", layout="centered")
    inject_analytics()

    st.title("OpenAlex Akademisyen Atıf İnceleyici")

    author_name = st.text_input("Akademisyen adı yazın", value="Nuraniye eruygur")
    max_works = st.slider(
        "İncelenecek maksimum eser (1000'e kadar)",
        min_value=10,
        max_value=1000,
        value=940,
        step=10,
    )
    group_size = st.selectbox(
        "Grup başına eser ID sayısı",
        options=[20, 40, 50, 100],
        index=1,
    )
    page_limit = st.slider(
        "Grup başına sayfa limiti (x200 atıf veren makale)",
        min_value=1,
        max_value=10,
        value=2,
    )

    if st.button("Analizi Başlat", type="primary"):
        if not author_name.strip():
            st.warning("Lütfen bir akademisyen adı girin.")
            return
        with st.spinner("OpenAlex atıf verileri çekiliyor..."):
            works_by_id, rows = build_citation_rows(
                author_name=author_name,
                max_works=max_works,
                group_size=group_size,
                page_limit=page_limit,
            )
            st.session_state["akademisyen_atif_sonuc"] = {
                "author_name": author_name,
                "works_count": len(works_by_id),
                "rows": rows,
            }

    result = st.session_state.get("akademisyen_atif_sonuc")
    if result:
        rows = result["rows"]
        st.success(f"İncelenen eser sayısı: {result['works_count']} | Atıf satırı: {len(rows)}")
        st.dataframe(rows, use_container_width=True)
        st.download_button(
            label="Atıf Listesini CSV İndir",
            data=records_to_csv_bytes(rows),
            file_name="akademisyen_atif_listesi.csv",
            mime="text/csv",
        )


if __name__ == "__main__":
    main()
