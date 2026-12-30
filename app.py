import requests
import pandas as pd
import streamlit as st

st.set_page_config(page_title="Atıf Analizi", layout="wide")
st.title("OpenAlex Akademisyen Atıf İnceleyici")

HEADERS = {"User-Agent": "mailto:ornek@eposta.com"}

author_query = st.text_input("Akademisyen adı yazın", value="Serkan Erdemir")
max_works = st.slider("İncelenecek yazar eseri", 5, 40, 20)
max_citing = st.slider("Grup başına atıf veren makale", 10, 100, 50)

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

    works_r = requests.get(
        "https://api.openalex.org/works",
        params={
            "filter": f"author.id:{author_id}",
            "sort": "cited_by_count:desc",
            "per-page": max_works,
            "select": "id,title,publication_year,cited_by_count,authorships",
        },
        headers=HEADERS,
        timeout=25,
    )
    author_works = works_r.json().get("results", [])
    work_ids = [w["id"].split("/")[-1] for w in author_works if w.get("id")]

    if not work_ids:
        st.info("Bu yazar için eser kaydı bulunamadı.")
        st.stop()

    # Seçili yazarın eserlerinde birlikte yer aldığı ortak yazar ID'leri
    coauthors = set()
    for w in author_works:
        for auth in w.get("authorships", []):
            aid = ((auth.get("author") or {}).get("id") or "").split("/")[-1]
            if aid and aid != author_id:
                coauthors.add(aid)

    rows = []
    citing_work_ids = set()

    for i in range(0, len(work_ids), 20):
        chunk = "|".join(work_ids[i : i + 20])
        citing_r = requests.get(
            "https://api.openalex.org/works",
            params={
                "filter": f"cites:{chunk}",
                "per-page": max_citing,
                "select": "id,title,publication_year,auth
