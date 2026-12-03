"""Run with: uv run --with streamlit streamlit run streamlit_app.py"""

from collections import Counter
from pathlib import Path

import streamlit as st

from usi_compass.find_experts import ExportSources, find_experts, rank_experts, read_jsonl


@st.cache_resource
def load_sources():
    return ExportSources(Path(__file__).resolve().parent / "data" / "load")

@st.cache_data
def load_profile_articles():
    path = Path(__file__).resolve().parent / "data" / "load" / "mongodb" / "articles.jsonl"
    return {article["id"]: article for article in read_jsonl(path)}


@st.cache_data
def load_topic_catalogue():
    catalogue = {}
    for article in load_profile_articles().values():
        for topic in article.get("topics") or ():
            if topic.get("id") and topic.get("name"):
                entry = catalogue.setdefault(topic["id"], (topic["name"], {}))
                entry[1][article["id"]] = article
    return catalogue


def open_profile(researcher_id):
    st.session_state["explore_page"] = "Researcher Profile"
    st.session_state["selected_researcher"] = researcher_id


def submit_search(topic, topic_id=None):
    st.session_state["submitted_topic"] = topic
    st.session_state["expert_topic"] = topic
    st.session_state["submitted_topic_id"] = topic_id
    st.session_state.pop("expert_result", None)


st.set_page_config(page_title="USI Research Explorer", layout="wide")

st.markdown(
    """
    <style>
    [data-testid="stMainBlockContainer"] {
        max-width: 118rem;
        padding: 3rem clamp(1rem, 3vw, 3rem) 2rem;
    }
    .st-key-site_header {
        border-bottom: 1px solid #b8beb2;
        padding-bottom: .65rem;
    }
    .st-key-site_header h1 {
        font-size: clamp(1.15rem, 2vw, 1.45rem);
        letter-spacing: -.045em;
        padding: 0;
    }
    .st-key-site_header [data-testid="stButtonGroup"] {
        justify-content: flex-end;
        margin-left: auto;
        width: fit-content;
        max-width: 100%;
    }
    .st-key-expert_detail h3,
    .st-key-home_masthead h2 {
        font-family: Georgia, "Times New Roman", serif;
        font-weight: 400;
        letter-spacing: -.045em;
    }
    .st-key-home_masthead h2 {
        color: #122729;
        font-size: clamp(1.35rem, 2.2vw, 2.35rem);
        padding: .15rem 0;
    }
    .st-key-search_panel {
        padding: .15rem 0;
    }
    .st-key-recent_publications {
        padding: .9rem 1rem;
        border-top: 1px solid #b9c9bb;
        background: #f7f7f2;
        border-radius: .45rem;
    }
    .st-key-recent_publications h3 {
        padding-top: 0;
    }
    .st-key-recent_publications a {
        color: #183634;
        text-decoration-color: #a5b7ad;
        text-underline-offset: .2em;
    }
    .st-key-recent_publications a:hover,
    .st-key-recent_publications a:focus-visible {
        text-decoration-color: #14766d;
    }
    .st-key-topic_picker {
        padding: .7rem .85rem;
        border: 1px solid #cad5ca;
        border-radius: .5rem;
        background: #f4f6f0;
    }
    .st-key-expert_index,
    .st-key-expert_detail {
        padding: 1rem;
        border-color: #abbab0;
        border-radius: .2rem;
    }
    .st-key-expert_index [data-testid="stRadio"] label:has(input:checked) {
        background: #cbe7d2;
        color: #122729;
    }
    .st-key-expert_index [role="radiogroup"],
    .st-key-expert_index [data-testid="stRadio"] label:has(input) {
        width: 100%;
        align-self: stretch;
    }
    .st-key-expert_index [data-testid="stRadio"] label:has(input) {
        margin: 0;
        padding: .55rem;
        border-bottom: 1px solid #abbab0;
    }
    .st-key-expert_detail h3 {
        font-size: clamp(1.8rem, 3vw, 2.45rem);
        padding: 0;
    }
    .st-key-topic_grid h3 {
        padding-top: 0;
    }
    .st-key-topic_grid button {
        position: relative;
        overflow: hidden;
        justify-content: flex-start;
        align-items: center;
        text-align: left;
        min-height: 3rem;
        padding: .55rem clamp(.65rem, 1.4vw, 1.1rem);
        border-radius: .85rem;
        border: 1px solid #aeb9ad;
        color: #122729;
        background: #eef0ea;
        transition: border-color .18s, box-shadow .18s;
    }
    .st-key-topic_grid button [data-testid="stIconMaterial"] {
        color: #14766d;
        font-size: 1.55rem;
    }
    .st-key-topic_preview {
        background: #fbfaf6;
        border: 1px solid #b9c9bb;
        border-radius: .85rem;
        padding: clamp(1rem, 2.2vw, 2rem);
    }
    .st-key-topic_preview h3 {
        font-family: Georgia, "Times New Roman", serif;
        font-weight: 400;
        font-size: clamp(1.8rem, 3vw, 2.65rem);
        letter-spacing: -.045em;
        padding-top: 0;
    }
    .st-key-topic_grid button[kind="primary"] {
        background: #123a37;
        border-color: #123a37;
        color: #fffcf4;
    }
    .st-key-topic_grid button[kind="primary"] [data-testid="stIconMaterial"] {
        color: #cbe7d2;
    }
    .st-key-topic_grid button[kind="primary"]:hover {
        background: #245249;
        color: #fffcf4;
    }
    .st-key-catalog_summary {
        padding: .55rem 1rem;
        background: #eef0ea;
        border-top: 1px solid #b9c9bb;
        border-bottom: 1px solid #b9c9bb;
        border-radius: .5rem;
    }
    .st-key-catalog_summary [data-testid="stMetricValue"] {
        font-size: 1.2rem;
    }
    .st-key-catalog_summary [data-testid="stMetric"] {
        display: flex;
        flex-direction: row-reverse;
        justify-content: flex-end;
        align-items: center;
        gap: .65rem;
    }
    .st-key-topic_grid button:hover,
    .st-key-topic_grid button:focus-visible {
        color: #123a37;
        border-color: #437465;
        box-shadow: inset 0 0 0 1px #437465;
    }
    .st-key-home_masthead {
        background: transparent;
        border: 0;
        border-radius: 0;
        border-bottom: 1px solid #b9c9bb;
        padding: .65rem 0 1.15rem;
    }
    .st-key-catalog_search [data-testid="stHorizontalBlock"] {
        gap: .35rem;
        padding: .25rem;
        background: #fcfcf8;
        border: 1px solid #a9bbae;
        border-radius: .75rem;
    }
    .st-key-catalog_search [data-testid="stTextInput"] [data-baseweb="input"] {
        background: transparent;
        border-color: transparent;
        box-shadow: none;
    }
    .st-key-catalog_search [data-testid="stTextInput"] [data-baseweb="input"]:focus-within {
        border-color: #14766d;
    }
    .st-key-catalog_search input {
        background: transparent;
        font-size: 1rem;
    }
    .st-key-catalog_search button {
        color: #123a37;
        background: #e0eee5;
        border-color: transparent;
        border-radius: .35rem;
    }
    .st-key-researcher_list {
        border-top: 3px solid #14766d;
        padding-top: .55rem;
        gap: .5rem;
    }
    .st-key-researcher_list button {
        padding: .1rem 0;
        min-height: 1.85rem;
        color: #122729;
    }
    .st-key-researcher_list button:hover,
    .st-key-researcher_list button:focus-visible {
        color: #14766d;
    }
    .st-key-researcher_list button strong {
        font-size: clamp(1.02rem, 1.28vw, 1.32rem);
        letter-spacing: -.025em;
    }
    .st-key-researcher_list [data-testid="stCaptionContainer"] {
        margin-top: -.25rem;
    }
    .st-key-topic_grid [data-testid="stButton"] button {
        display: grid !important;
        grid-template-columns: minmax(0, 1fr);
        justify-items: stretch !important;
        align-content: center;
        min-height: 4.35rem;
        padding: .65rem .85rem;
        text-align: left !important;
    }
    .st-key-topic_grid [data-testid="stButton"] button > * {
        width: 100% !important;
        min-width: 0;
        margin-inline: 0 !important;
        justify-content: flex-start !important;
        justify-self: stretch !important;
    }
    .st-key-topic_grid button [data-testid="stMarkdownContainer"] {
        width: 100% !important;
        text-align: left !important;
    }
    .st-key-topic_grid button p {
        text-align: left !important;
        line-height: 1.25;
        margin: 0;
    }
    .st-key-topic_grid button p + p {
        margin-top: .26rem;
        font-size: .83rem;
    }
    .st-key-topic_grid button strong {
        font-size: clamp(.88rem, 1.1vw, 1.06rem);
        letter-spacing: -.02em;
    }
    .st-key-topic_grid button[kind="primary"]:focus-visible {
        color: #fffcf4;
    }
    .st-key-expert_publications {
        border-top: 1px solid #abbab0;
        padding-top: .7rem;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

with st.container(key="site_header"):
    brand, navigation = st.columns([3, 2], vertical_alignment="center")
    with brand:
        st.title("USI Research Explorer")
    with navigation:
        page = st.segmented_control(
            "Page",
            ["Find Experts", "Researcher Profile"],
            default="Find Experts",
            required=True,
            label_visibility="collapsed",
            key="explore_page",
        )

if page == "Researcher Profile":
    st.header("Researcher Profile")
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
        key="selected_researcher",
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

saved_query = st.session_state.get("submitted_topic", "")
with st.container(key="search_panel" if saved_query else "home_masthead"):
    if not saved_query:
        heading_col, form_col, _ = st.columns([1, 2, 1], vertical_alignment="center")
        heading_col.header("Explore research at USI")
    else:
        form_col = st.container()

    with form_col, st.container(key="catalog_search"), st.form("expert_search", border=False):
        search_col, action_col = st.columns([4, 1], vertical_alignment="bottom")
        with search_col:
            topic = st.text_input(
                "Research topic",
                value=saved_query,
                placeholder="e.g. machine learning",
                label_visibility="collapsed",
                key="expert_topic",
            )
        with action_col:
            submitted = st.form_submit_button(
                "Search", icon=":material/search:", type="primary", width="stretch"
            )

if submitted:
    st.session_state["submitted_topic"] = topic.strip()
    st.session_state.pop("submitted_topic_id", None)
    st.session_state.pop("expert_result", None)
    st.rerun()

query = st.session_state.get("submitted_topic", "")
if not query:
    try:
        articles_by_id = load_profile_articles()
        topic_catalogue = load_topic_catalogue()
    except (OSError, ValueError, KeyError):
        articles_by_id = {}
        topic_catalogue = {}

    topic_order = sorted(
        topic_catalogue,
        key=lambda key: (
            -len(topic_catalogue[key][1]),
            topic_catalogue[key][0].casefold(),
            key,
        ),
    )

    if articles_by_id:
        with st.container(key="catalog_summary"):
            publications_col, researchers_col, topics_col = st.columns(3)
            publications_col.metric("Publications", f"{len(articles_by_id):,}")
            try:
                profiles = load_sources().profiles.values()
            except (OSError, ValueError, KeyError):
                researchers_col.caption("USI researcher count unavailable.")
            else:
                usi_count = sum(profile.get("is_usi") is True for profile in profiles)
                researchers_col.metric("USI researchers", f"{usi_count:,}")
            topics_col.metric("Indexed research topics", f"{len(topic_catalogue):,}")

    if not topic_order:
        st.info("No research topics are available in the catalogue.")
        st.stop()

    if st.session_state.get("browse_topic_id") not in topic_catalogue:
        st.session_state["browse_topic_id"] = topic_order[0]
    active_id = st.session_state["browse_topic_id"]

    with st.container(key="topic_grid"):
        st.caption("Most represented topics · ranked by number of publications")
        featured = topic_order[:4]
        for column, topic_id in zip(st.columns(len(featured)), featured):
            label, articles = topic_catalogue[topic_id]
            with column:
                st.button(
                    f"**{label}**\n\n{len(articles)} publications",
                    key=f"topic_{topic_id}",
                    on_click=st.session_state.update,
                    args=({"browse_topic_id": topic_id},),
                    type="primary" if topic_id == active_id else "secondary",
                    width="stretch",
                    wrap=True,
                    help=f"{len(articles)} publications tagged with {label}",
                )

    preview_area, discovery_area = st.columns([3, 2])
    with discovery_area, st.container(key="topic_picker"):
        active_id = st.selectbox(
            "Browse all topics",
            options=topic_order,
            format_func=lambda key: f"{topic_catalogue[key][0]} · {len(topic_catalogue[key][1])} publications",
            key="browse_topic_id",
        )
    active_topic, topic_articles = topic_catalogue[active_id]

    experts = None
    with preview_area, st.container(key="topic_preview"):
        st.subheader(active_topic)
        try:
            sources = load_sources()
            matched_articles = sorted(
                topic_articles.values(),
                key=lambda article: (-(article.get("year") or 0), article["title"].casefold()),
            )
            experts = rank_experts(sources, matched_articles)[:3]
        except (OSError, ValueError, KeyError):
            st.info("The topic preview is unavailable.")
        else:
            by_year = Counter(article["year"] for article in matched_articles if article.get("year"))
            date_range = range(min(by_year), max(by_year) + 1) if by_year else ()
            st.markdown("**Publications by year**")
            if by_year:
                st.bar_chart(
                    [
                        {"Year": str(year), "Publications": by_year[year]}
                        for year in date_range
                    ],
                    x="Year",
                    y="Publications",
                    x_label="",
                    y_label="",
                    color="#14766D",
                    height=170,
                )
            else:
                st.caption("No dated matches.")

            if matched_articles:
                st.markdown("**Matching publications**")
                for article in matched_articles[:2]:
                    st.text(article["title"])
            st.button(
                "See search results",
                icon=":material/arrow_forward:",
                icon_position="right",
                on_click=submit_search,
                args=(active_topic, active_id),
            )

    with discovery_area, st.container(key="researcher_list"):
        if experts is not None:
            st.subheader("Researchers to explore")
            if not experts:
                st.caption("No USI profiles found for this topic.")
            for researcher_id, profile, publications in experts:
                name = profile["full_name"] if profile else researcher_id
                publication_label = "publication" if len(publications) == 1 else "publications"
                st.button(
                    f"**{name}** →",
                    key=f"preview_profile_{researcher_id}",
                    on_click=open_profile,
                    args=(researcher_id,),
                    type="tertiary",
                    disabled=not (profile and profile.get("is_usi")),
                    help=f"View profile: {name}",
                )
                role = (profile or {}).get("role")
                details = f"{len(publications)} matching {publication_label}"
                st.caption(f"{role} · {details}" if role else details)

    with st.container(key="recent_publications"):
        st.subheader("Recent publications")
        recent = sorted(
            (
                article for article in articles_by_id.values()
                if article.get("year")
                and (article.get("url") or "").startswith("https://search.usi.ch/")
            ),
            key=lambda article: (-article["year"], article["title"].casefold()),
        )[:4]
        if not recent:
            st.info("Recent publications are unavailable.")
        if recent:
            for column, article in zip(st.columns(len(recent)), recent):
                with column:
                    title = article["title"].replace("[", "(").replace("]", ")")
                    st.markdown(f"[{title}]({article['url']})")
                    st.caption(str(article["year"]))

    st.stop()

try:
    sources = load_sources()
    reported_topic_id = st.session_state.get("submitted_topic_id")
    if reported_topic_id:
        _, matching = load_topic_catalogue()[reported_topic_id]
        results = rank_experts(sources, matching.values())
    else:
        results = find_experts(sources, query)
except (OSError, ValueError, KeyError):
    st.error("Unable to read the database exports from data/load.")
    st.stop()

if not results:
    st.info("No USI researchers found for this topic.")
    st.stop()

summary, reset = st.columns([4, 1], vertical_alignment="center")
with summary:
    st.caption(f"{len(results)} researchers found for “{query}”")
with reset:
    st.button("Explore topics", on_click=submit_search, args=("",), width="stretch")
results_by_id = {
    researcher_id: (profile, articles)
    for researcher_id, profile, articles in results
}

index_col, detail_col = st.columns([1, 2])

with index_col:
    with st.container(key="expert_index", border=True, height=420):
        selected_id = st.radio(
            "Researchers",
            options=list(results_by_id),
            format_func=lambda researcher_id: (
                f"{(results_by_id[researcher_id][0] or {}).get('full_name') or researcher_id}"
                f" · {len(results_by_id[researcher_id][1])} matching"
            ),
            key="expert_result",
        )

with detail_col:
    with st.container(key="expert_detail", border=True):
        profile, articles = results_by_id[selected_id]
        st.subheader(profile["full_name"] if profile else selected_id)
        if profile and profile.get("affiliations"):
            st.caption(" · ".join(profile["affiliations"]))
        if profile and profile.get("research_interests"):
            st.write(profile["research_interests"])
        if profile and profile.get("is_usi"):
            st.button(
                "View profile",
                key=f"open_profile_{selected_id}",
                on_click=open_profile,
                args=(selected_id,),
                type="primary",
            )

        with st.container(key="expert_publications"):
            st.markdown(f"**Matching publications ({len(articles)})**")
            for article in articles:
                title = article["title"]
                year = article.get("year")
                st.text(f"{title} ({year})" if year else title)
