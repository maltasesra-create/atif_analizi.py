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
                            range=["#2563eb", "#f59e0b"],
                        ),
                        title="Kategori",
                    ),
                    tooltip=["Yazar", "Atıf Sayısı", "Tür"],
                )
                .properties(height=360)
            )
            st.altair_chart(chart, use_container_width=True)
