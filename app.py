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
                "select": "id,title,publication_year,authorships",
            },
            headers=HEADERS,
            timeout=25,
        )
        if citing_r.status_code != 200:
            st.warning(f"API yanıt kodu: {citing_r.status_code}")
            continue

        for w in citing_r.json().get("results", []):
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
            counts = external_df["Atıf Veren Yazar"].value_counts()
            top15 = counts.head(15)
            other_total = int(counts.iloc[15:].sum()) if len(counts) > 15 else 0

            st.subheader("En Çok Atıf Veren Yazarlar (Öz-Atıf Hariç)")
            st.bar_chart(top15)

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
        st.info("Eser ID'leri üzerinden de atıf veren kayıt dönmedi (kaynakça indeksi eksik olabilir).")
