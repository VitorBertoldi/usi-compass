"""Run with: uv run --with streamlit streamlit run streamlit_app.py"""

from pathlib import Path

import streamlit as st

from usi_compass.find_experts import ExportSources, find_experts


@st.cache_resource
def load_sources():
    return ExportSources(Path(__file__).resolve().parent / "data" / "load")


st.set_page_config(page_title="Find Experts | USI Research Explorer")
st.title("Find Experts")
st.caption("Prototype using local database exports. Results use keyword matching.")
with st.form("expert_search"):
    topic = st.text_input("Research topic", placeholder="e.g. machine learning")
    submitted = st.form_submit_button("Search")

if not submitted:
    st.stop()

if not topic.strip():
    st.info("Enter a research topic to find matching publications and their USI authors.")
    st.stop()

try:
    results = find_experts(load_sources(), topic)
except (OSError, ValueError, KeyError):
    st.error("Unable to read the database exports from data/load.")
    st.stop()

if not results:
    st.info("No USI researchers found for this topic.")

for researcher_id, profile, articles in results:
    st.subheader(profile["full_name"] if profile else researcher_id)
    if profile:
        if profile.get("affiliations"):
            st.caption(" · ".join(profile["affiliations"]))
        if profile.get("research_interests"):
            st.write(profile["research_interests"])
    else:
        st.caption("Profile unavailable.")
    with st.expander(f"Matching publications ({len(articles)})"):
        for article in articles:
            year = article.get("year")
            st.text(f"{article['title']} ({year})" if year else article["title"])
