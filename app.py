import requests
import pandas as pd
import streamlit as st

st.set_page_config(page_title="Atıf Analizi", layout="wide")
st.title("OpenAlex Akademisyen Atıf İnceleyici")

HEADERS = {"User-Agent": "mailto:ornek@eposta.com"}

author_query = st.text_input("Akademisyen adı yazın", value="Esra Maltas Cagil")
max_citing = st.slider("İncelenecek maksimum atıf veren makale", 10, 100, 30)

if author_query.strip():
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
        f"{a['display_name']} ({a.get('works_count', 0)} eser)": a["id"].split("/")[-1]
        for a in authors
    }
    selected_label = st.selectbox("Profil seçin", list(options.keys()))
    author_id = options[selected_label]

    # 1) Seçilen yazarın eserlerine ATIF VEREN makaleler
    citing_r = requests.get(
        "https://api.openalex.org/works",
        params={
            "filter": f"cites:{author_id}",
            "per-page": max_citing,
            "select": "title,publication_year,authorships",
        },
        headers=HEADERS,
        timeout=25,
    )
    citing_works = citing_r.json().get("results", [])

    rows = []
    for w in citing_works:
        work_title = w.get("title") or ""
        year = w.get("publication_year") or ""
        for auth in w.get("authorships", []):
            a_info = auth.get("author") or {}
            name = a_info.get("display_name")
            aid = (a_info.get("id") or "").split("/")[-1]
            if name:
                rows.append({
                    "Atıf Veren Yazar": name,
                    "Öz-Atıf mı?": "Evet" if aid == author_id else "Hayır",
                    "Yıl": year,
                    "Atıf Veren Makale": work_title,
                })

    if rows:
        df = pd.DataFrame(rows)
        st.subheader("Atıf Verenler (İsim İsim)")
        st.dataframe(df, use_container_width=True)

        external_df = df[df["Öz-Atıf mı?"] == "Hayır"]
        if not external_df.empty:
            st.subheader("En Çok Atıf Veren Yazarlar (Öz-Atıf Hariç)")
            st.bar_chart(external_df["Atıf Veren Yazar"].value_counts().head(15))
    else:
        st.info("OpenAlex'te bu profil için atıf veren kayıt bulunamadı.")
