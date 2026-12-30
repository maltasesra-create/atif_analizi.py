import requests
import pandas as pd
import streamlit as st

st.set_page_config(page_title="Atıf Analizi", layout="wide")
st.title("OpenAlex Akademisyen Atıf İnceleyici")

HEADERS = {"User-Agent": "mailto:ornek@eposta.com"}

author_query = st.text_input("Akademisyen adı yazın", placeholder="Örn: Cüneyt Dumrul")
max_works = st.slider("İncelenecek maksimum makale", 5, 50, 20)

if st.button("Ara") and author_query.strip():
    r = requests.get(
        "https://api.openalex.org/authors",
        params={"search": author_query.strip(), "per-page": 5},
        headers=HEADERS,
        timeout=20,
    )
    authors = r.json().get("results", [])
    if not authors:
        st.warning("Yazar bulunamadı.")
        st.stop()

    options = {
        f"{a['display_name']} ({a.get('works_count', 0)} eser)": a["id"]
        for a in authors
    }
    selected_label = st.selectbox("Profil seçin", list(options.keys()))
    author_id = options[selected_label].split("/")[-1]

    works_r = requests.get(
        "https://api.openalex.org/works",
        params={"filter": f"author.id:{author_id}", "per-page": max_works},
        headers=HEADERS,
        timeout=20,
    )
    works = works_r.json().get("results", [])

    rows = []
    for w in works:
        title = w.get("title") or ""
        refs = w.get("referenced_works", [])[:15]
        for ref_url in refs:
            ref_id = ref_url.split("/")[-1]
            ref_data = requests.get(
                f"https://api.openalex.org/works/{ref_id}",
                params={"select": "title,authorships"},
                headers=HEADERS,
                timeout=15,
            ).json()
            ref_authors = [
                a["author"]["display_name"]
                for a in ref_data.get("authorships", [])
                if a.get("author")
            ]
            for ra in ref_authors:
                rows.append({
                    "Kaynak Makale": title,
                    "Atıf Verilen Yazar": ra,
                    "Atıf Verilen Eser": ref_data.get("title", ""),
                })

    if rows:
        df = pd.DataFrame(rows)
        st.subheader("Kaynakçada Geçen Yazarlar (Örneklem)")
        st.dataframe(df, use_container_width=True)
        st.subheader("Yazar Bazlı Tekrar Sayısı")
        st.bar_chart(df["Atıf Verilen Yazar"].value_counts().head(15))
    else:
        st.info("Bu örneklemde kaynakça eşleşmesi bulunamadı.")
