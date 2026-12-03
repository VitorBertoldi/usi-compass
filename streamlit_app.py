"""Run with: uv run --with streamlit streamlit run streamlit_app.py"""

from pathlib import Path

import streamlit as st

from usi_compass.find_experts import ExportSources, find_experts, read_jsonl


@st.cache_resource
def load_sources():
    return ExportSources(Path(__file__).resolve().parent / "data" / "load")

@st.cache_data
def load_profile_articles():
    path = Path(__file__).resolve().parent / "data" / "load" / "mongodb" / "articles.jsonl"
    return {article["id"]: article for article in read_jsonl(path)}


st.set_page_config(page_title="USI Research Explorer")
page = st.sidebar.radio("Explore", ["Find Experts", "Researcher Profile"])

if page == "Researcher Profile":
    st.title("Researcher Profile")
    st.caption("Prototype using local database exports.")

    try:
        sources = load_sources()
        articles_by_id = load_profile_articles()
    except (OSError, ValueError, KeyError):
        st.error("Unable to read the database exports from data/load.")
        st.stop()

    profiles = sorted(
        (profile for profile in sources.profiles.values() if profile.get("is_usi")),
        key=lambda profile: (profile["full_name"].casefold(), profile["id"]),
    )
    researcher_id = st.selectbox(
        "Researcher",
        options=[profile["id"] for profile in profiles],
        format_func=lambda researcher_id: sources.profiles[researcher_id]["full_name"],
        index=None,
        placeholder="Select a researcher",
    )
    if researcher_id is None:
        st.stop()

    profile = sources.researcher_profile(researcher_id)
    st.subheader(profile["full_name"])

    if profile.get("role"):
        st.write(profile["role"])
    if profile.get("affiliations"):
        st.caption(" · ".join(profile["affiliations"]))
    if profile.get("biography"):
        st.write(profile["biography"])
    if profile.get("research_interests"):
        st.markdown("**Research interests**")
        st.write(profile["research_interests"])

    publications = [
        articles_by_id[article_id]
        for article_id in dict.fromkeys(profile.get("article_ids") or [])
        if article_id in articles_by_id
    ]
    publications.sort(
        key=lambda article: (-(article.get("year") or 0), article["title"].casefold())
    )

    st.subheader(f"Publications ({len(publications)})")
    if not publications:
        st.info("No publications available for this researcher.")
    for article in publications:
        year = article.get("year")
        st.text(f"{article['title']} ({year})" if year else article["title"])

    st.subheader("Top co-authors")
    coauthors = sources.coauthors(researcher_id)

    if not coauthors:
        st.info("No identified co-authors in the current dataset.")

    for coauthor_id, shared_count in coauthors:
        coauthor = sources.researcher_profile(coauthor_id)
        name = coauthor["full_name"] if coauthor else coauthor_id
        label = "publication" if shared_count == 1 else "publications"
        st.text(f"{name} · {shared_count} shared {label}")

    st.subheader("Related articles")
    publications_with_topics = [
        article for article in publications if article.get("topics")
    ]

    if not publications_with_topics:
        st.info("No publications with topic data are available for this researcher.")
    else:
        reference_id = st.selectbox(
            "Find articles related to",
            options=[article["id"] for article in publications_with_topics],
            format_func=lambda article_id: articles_by_id[article_id]["title"],
            key=f"related_article_{researcher_id}",
        )
        related = sources.related_articles(
            reference_id,
            exclude_ids=profile.get("article_ids") or [],
        )

        if not related:
            st.info("No other articles share topics with this publication.")

        for article, shared_topics in related:
            year = article.get("year")
            st.text(f"{article['title']} ({year})" if year else article["title"])
            st.caption("Shared topics: " + ", ".join(shared_topics))

    st.stop()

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
