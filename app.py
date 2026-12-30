import time
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="Atıf Analizi", layout="wide")
st.title("OpenAlex Akademisyen Atıf İnceleyici")

HEADERS = {"User-Agent": "mailto:ornek@eposta.com"}


@st.cache_data(ttl=3600, show_spinner=False)
def search_authors(query: str):
    r = requests.get(
        "https://api.openalex.org/authors",
        params={"search": query.strip(), "per-page": 5},
        headers=HEADERS,
        timeout=20,
    )
    r.raise_for_status()
    return r.json().get("results", [])


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_author_works(author_id: str, max_works: int):
    works = []
    cursor = "*"
    while len(works) < max_works and cursor:
        page_size = min(200, max_works - len(works))
        r = requests.get(
            "https://api.openalex.org/works",
            params={
                "filter": f"author.id:{author_id}",
                "sort": "cited_by_count:desc",
                "per-page": page_size,
                "cursor": cursor,
                "select": "id,title,publication_year,cited_by_count,authorships",
            },
            headers=HEADERS,
            timeout=30,
        )
        r.raise_for_status()
        data = r.json()
        batch = data.get("results", [])
        if not batch:
            break
        works.extend(batch)
        cursor = (data.get("meta") or {}).get("next_cursor")
    return works


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_citing_chunk(chunk_ids: tuple, max_pages_per_chunk: int):
    results = []
    cursor = "*"
    pages = 0
    chunk_filter = "|".join(chunk_ids)

    while cursor and pages < max_pages_per_chunk:
        r = requests.get(
            "https://api.openalex.org/works",
            params={
                "filter": f"cites:{chunk_filter}",
                "per-page": 200,
                "cursor": cursor,
                "select": "id,title,publication_year,authorships",
            },
            headers=HEADERS,
            timeout=30,
        )
        if r.status_code != 200:
            break
        data = r.json()
        batch = data.get("results", [])
        if not batch:
            break
        results.extend(batch)
        cursor = (data.get("meta") or {}).get("next_cursor")
        pages += 1
        time.sleep(0.15)
    return results


def render_red_bar_chart(top15_df: pd.DataFrame):
    try:
        import altair as alt

        chart = (
            alt.Chart(top15_df)
            .mark_bar()
            .encode(
                x=alt.X("Yazar:N", sort="-y", title="Yazar"),
                y=alt.Y("Atıf Sayısı:Q", title="Atıf Sayısı"),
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
            .properties(height=360)
        )
        st.altair_chart(chart, use_container_width=True)
    except Exception:
        series = top15_df.set_index("Yazar")["Atıf Sayısı"]
        st.bar_chart(series, color="#dc2626")


author_query = st.text_input("Akademisyen adı yazın", value="Esra Maltas Cagil")
max_works = st.slider("İncelenecek maksimum eser (1000'e kadar)", 10, 1000, 1000, step=10)
chunk_size = st.selectbox("Grup başına eser ID sayısı", [20, 40, 50], index=1)
max_pages_per_chunk = st.slider("Grup başına sayfa limiti (x200 atıf veren makale)", 1, 5, 2)

if author_query.strip():
    authors = search_authors(author_query)
    if not authors:
        st.warning("Yazar bulunamadı.")
        st.stop()

    options = {
        f"{a['display_name']} ({a.get('works_count', 0)} eser)": a["id"].split("/")[-1]
        for a in authors
    }
    selected_label = st.selectbox("Profil seçin", list(options.keys()))
    author_id = options[selected_label]

    with st.spinner("Yazar eserleri çekiliyor..."):
        author_works = fetch_author_works(author_id, max_works)

    work_ids = [w["id"].split("/")[-1] for w in author_works if w.get("id")]
    if not work_ids:
        st.info("Bu yazar için eser kaydı bulunamadı.")
        st.stop()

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
        df = pd.DataFrame(rows)
        st.subheader("Atıf Verenler (İsim İsim)")
        st.dataframe(df, use_container_width=True)

        st.download_button(
            "CSV Olarak İndir",
            data=df.to_csv(index=False).encode("utf-8-sig"),
            file_name=f"{author_id}_atif_verenler.csv",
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

            st.subheader("En Çok Atıf Veren Yazarlar (Öz-Atıf Hariç)")
            render_red_bar_chart(top15_df)

            summary_df = pd.DataFrame([{
                "İncelenen Eser": len(work_ids),
                "Atıf Veren Makale": len(citing_work_ids),
                "Dış Atıf Satırı": len(external_df),
                "Eşsiz Dış Yazar": int(counts.shape[0]),
                "İlk 15 Dışı Satır Toplamı": other_total,
                "Eski Ortak Yazar Atıf Satırı": int((external_df["Eski Ortak Yazar mı?"] == "Evet").sum()),
            }])
            st.subheader("Özet Satırı")
            st.dataframe(summary_df, use_container_width=True)
    else:
        st.info("Eser ID'leri üzerinden de atıf veren kayıt dönmedi.")
