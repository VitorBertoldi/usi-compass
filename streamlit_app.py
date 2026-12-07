"""Run with: uv run --with streamlit streamlit run streamlit_app.py"""

import csv
from collections import Counter
from io import StringIO
from html import escape
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlencode

import streamlit as st

from usi_compass.find_experts import ExportSources, find_experts, rank_experts, read_jsonl


@st.cache_resource
def load_sources():
    return ExportSources(Path(__file__).resolve().parent / "data" / "load")

@st.cache_resource
def load_neo4j_driver():
    from neo4j import GraphDatabase

    return GraphDatabase.driver(
        "bolt://localhost:7687", auth=None, connection_timeout=2,
        connection_acquisition_timeout=3, max_transaction_retry_time=0,
    )


def profile_coauthors(sources, researcher_id):
    try:
        from neo4j.exceptions import DriverError, Neo4jError
        from usi_compass.neo4j.queries import top_coauthors
    except ModuleNotFoundError as exc:
        if exc.name != "neo4j":
            raise
    else:
        try:
            with load_neo4j_driver().session(database="neo4j") as session:
                rows = top_coauthors(session, researcher_id)
            return [(row["id"], row["shared_articles"]) for row in rows], "Neo4j"
        except (DriverError, Neo4jError):
            pass
    return sources.coauthors(researcher_id), "local exports"


def search_profile_matches(sources, query):
    try:
        from elasticsearch import ConnectionError, ConnectionTimeout, NotFoundError
        from usi_compass.es_search.queries import search_articles
    except ModuleNotFoundError as exc:
        if exc.name != "elasticsearch":
            raise
    else:
        try:
            hits = search_articles(query, size=30, require_all_terms=True)
            catalogue = load_profile_articles()
            articles = [catalogue.get(hit["id"], hit) for hit in hits]
            return rank_experts(sources, articles), "Elasticsearch"
        except (ConnectionError, ConnectionTimeout, NotFoundError):
            pass
    return find_experts(sources, query), "local exports"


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


def render_publication_table(rows, dimension, key):
    selection = st.dataframe(
        rows, hide_index=True, width="stretch", key=key,
        on_select="rerun", selection_mode="single-row",
    ).selection.rows
    output = StringIO()
    writer = csv.DictWriter(output, fieldnames=[dimension, "Publications"])
    writer.writeheader()
    writer.writerows(rows)
    st.download_button(
        "Download CSV",
        data=output.getvalue(),
        file_name=f"publications-by-{dimension.lower()}.csv",
        mime="text/csv",
        icon=":material/download:",
    )

    return rows[selection[0]][dimension] if selection else None


def select_publication_bucket(spec, dimension, key, *, line=False):
    if line:
        # Select actual points, not the connecting segments or zero-count years.
        encoding = spec.pop("encoding")
        spec["layer"] = [
            {"mark": spec.pop("mark"), "encoding": {k: v for k, v in encoding.items() if k != "tooltip"}},
            {
                "transform": [{"filter": "datum.Publications > 0"}],
                "mark": {"type": "circle", "size": 70, "cursor": "pointer"},
                "encoding": encoding,
            },
        ]
    mark_spec = spec["layer"][-1] if line else spec
    mark_spec["mark"]["cursor"] = "pointer"
    mark_spec["params"] = [{
        "name": "publication_bucket",
        "select": {"type": "point", "fields": [dimension], "toggle": False},
    }]
    selection = st.vega_lite_chart(
        spec, width="stretch", theme=None, key=key, on_select="rerun",
        selection_mode="publication_bucket",
    ).selection.get("publication_bucket", [])
    return selection[0].get(dimension) if selection else None


def publication_bucket(article, dimension):
    if dimension == "Year":
        return str(article.get("year") or "Unknown")
    return article.get("type") or "Unknown"


def clear_publication_bucket():
    st.session_state["publication_bucket_revision"] = st.session_state.get("publication_bucket_revision", 0) + 1


def render_preview_publication(article):
    title = escape(article["title"])
    url = article.get("url") or ""
    if url.startswith("https://search.usi.ch/"):
        title = f'<a href="{escape(url, quote=True)}" target="_blank" rel="noopener noreferrer">{title}</a>'
    year = article.get("year")
    date = f'<time datetime="{int(year)}">{int(year)}</time>' if year else ""
    st.markdown(
        f'<div class="recent-publication-row"><span>{title}</span>{date}</div>',
        unsafe_allow_html=True,
    )


def sync_navigation():
    if st.session_state.get("explore_page") == "Researcher Profile":
        researcher_id = st.session_state.get("last_researcher")
        params = {"researcher": researcher_id} if researcher_id else {"view": "profile"}
        params.update(st.session_state.get("expert_return_context", {}))
    elif st.session_state.get("submitted_topic_id"):
        params = {"topic": st.session_state["submitted_topic_id"]}
    elif st.session_state.get("submitted_topic"):
        params = {"q": st.session_state["submitted_topic"]}
    else:
        params = st.session_state.get("expert_return_context", {})
    if st.query_params.to_dict() != params:
        st.query_params.from_dict(params)


def remember_researcher():
    st.session_state["last_researcher"] = st.session_state.get("selected_researcher")
    sync_navigation()


def render_coauthor_graph(sources, researcher, coauthors, selected_id, chart_key, on_select):
    """Show only observed direct collaborations, not inferred links between co-authors."""
    center_x = 0.05
    edges = []
    for index, (coauthor_id, count) in enumerate(coauthors):
        profile = sources.researcher_profile(coauthor_id)
        edges.append({
            "Coauthor ID": coauthor_id,
            "Name": profile["full_name"] if profile else coauthor_id,
            "Shared publications": count,
            "Label": f"{profile['full_name'] if profile else coauthor_id} · {count}",
            "Selected": coauthor_id == selected_id,
            "x": 0.63,
            "y": index,
            "center_x": center_x,
            "center_y": (len(coauthors) - 1) / 2,
        })
    x_scale = {"domain": [0, 1]}
    y_scale = {"domain": [-0.5, max(len(edges) - 0.5, 0.5)], "reverse": True}
    position = {
        "x": {"field": "x", "type": "quantitative", "scale": x_scale, "axis": None},
        "y": {"field": "y", "type": "quantitative", "scale": y_scale, "axis": None},
    }
    tooltip = [
        {"field": "Name", "type": "nominal"},
        {"field": "Shared publications", "type": "quantitative"},
    ]
    st.vega_lite_chart(
        {
            "background": "transparent",
            "config": {"view": {"stroke": None}},
            "height": max(200, len(edges) * 44),
            "data": {"values": edges},
            "layer": [
                {
                    "params": [{
                        "name": "collaboration",
                        "select": {"type": "point", "fields": ["Coauthor ID"],
                                   "on": "click", "clear": False, "toggle": False},
                    }],
                    "mark": {"type": "rule", "opacity": 0.8, "cursor": "pointer"},
                    "encoding": {
                        **position, "x2": {"field": "center_x"}, "y2": {"field": "center_y"},
                        "size": {"field": "Shared publications", "type": "quantitative",
                                 "scale": {"zero": True, "range": [1, 6]}, "legend": None},
                        "color": {
                            "condition": {"test": "datum.Selected", "value": "#274fa5"},
                            "value": "#b1bfd6",
                        },
                        "tooltip": tooltip,
                    },
                },
                {
                    "mark": {"type": "circle", "size": 120, "color": "#274fa5", "opacity": 1},
                    "encoding": {**position, "tooltip": tooltip},
                },
                {
                    "mark": {"type": "text", "align": "left", "dx": 11, "fontSize": 14, "limit": 210, "color": "#16263a"},
                    "encoding": {**position, "text": {"field": "Label"}, "tooltip": tooltip},
                },
                {
                    "data": {"values": [{"x": center_x, "y": edges[0]["center_y"], "Name": researcher}]},
                    "mark": {"type": "circle", "size": 230, "color": "#16263a", "opacity": 1},
                    "encoding": {**position, "tooltip": [{"field": "Name", "type": "nominal"}]},
                },
            ],
        },
        width="stretch",
        theme=None,
        key=chart_key,
        on_select=on_select,
        selection_mode="collaboration",
    )


@st.dialog("Collaboration explorer", width="large")
def explore_collaborations(sources, articles_by_id, researcher_id, researcher, coauthors):
    st.subheader(researcher)
    st.caption(
        f"Top {len(coauthors)} direct co-authors · Click a line to see shared publications."
    )
    names = {
        author_id: (sources.researcher_profile(author_id) or {}).get("full_name") or author_id
        for author_id, _ in coauthors
    }
    chart_key = f"collaboration_graph_{researcher_id}"
    picker_key = f"collaboration_picker_{researcher_id}"

    def select_from_graph():
        points = st.session_state[chart_key]["selection"].get("collaboration", [])
        coauthor_id = points[0].get("Coauthor ID") if points else None
        if coauthor_id in names:
            st.session_state[picker_key] = coauthor_id

    chart, details = st.columns([3, 2], gap="medium")
    with details:
        selected = st.selectbox(
            "Explore a collaboration", list(names), format_func=names.__getitem__, key=picker_key,
        )
    with chart:
        render_coauthor_graph(sources, researcher, coauthors, selected, chart_key, select_from_graph)
    with details:
        st.markdown(f"**{names[selected]}**")
        shared = sources.articles_by_researcher.get(researcher_id, set()) & sources.articles_by_researcher.get(selected, set())
        st.caption(f"{len(shared)} shared publications in the authorship data")
        rows = sorted(
            (articles_by_id[article_id] for article_id in shared if article_id in articles_by_id),
            key=lambda article: (-(article.get("year") or 0), article["title"].casefold()),
        )
        if len(rows) < len(shared):
            st.caption(f"Title and year available for {len(rows)} of {len(shared)} publications.")
        if rows:
            with st.container(height=270):
                for article in rows:
                    year = article.get("year")
                    title = escape(article["title"])
                    url = article.get("url") or ""
                    if url.startswith("https://search.usi.ch/"):
                        title = f'<a href="{escape(url, quote=True)}" target="_blank" rel="noopener noreferrer">{title}</a>'
                    date = f'<time datetime="{int(year)}">{int(year)}</time>' if year else ""
                    st.markdown(
                        f'<div class="recent-publication-row"><span>{title}</span>{date}</div>',
                        unsafe_allow_html=True,
                    )


def open_profile(researcher_id):
    st.session_state["explore_page"] = "Researcher Profile"
    st.session_state["selected_researcher"] = researcher_id
    remember_researcher()


def submit_search(topic, topic_id=None):
    st.session_state["submitted_topic"] = topic
    st.session_state["expert_topic"] = topic
    st.session_state["submitted_topic_id"] = topic_id
    st.session_state.pop("expert_publication_limit", None)
    sync_navigation()


def reset_profile_view():
    researcher_id = st.session_state.get("selected_researcher")
    if researcher_id:
        for prefix in ("profile_title", "profile_year", "profile_publication_limit", "profile_coauthors_expanded"):
            st.session_state.pop(f"{prefix}_{researcher_id}", None)
    st.session_state["selected_researcher"] = None
    st.session_state.pop("researcher_sort", None)
    remember_researcher()


def reset_topic_view():
    clear_publication_bucket()
    st.session_state.pop("expert_return_context", None)
    for key in ("browse_topic_id", "topic_sort", "topic_chart_view", "topic_table_group"):
        st.session_state.pop(key, None)
    submit_search("")


st.set_page_config(page_title="USI Research Explorer", layout="wide")

st.markdown(
    """
    <style>
    [data-testid="stMainBlockContainer"] {
        max-width: 118rem;
        padding: 3rem clamp(1rem, 3vw, 3rem) 2rem;
    }
    [data-testid="stAppViewContainer"], [data-testid="stHeader"] {
        background: #f4f6fa;
    }
    .st-key-site_header {
        border-bottom: 1px solid #cad4e5;
        padding: .35rem 0 .85rem;
    }
    .st-key-site_header h1 {
        color: #172137;
        font-size: clamp(1.65rem, 3vw, 2.6rem);
        text-align: center;
        font-weight: 700;
        letter-spacing: -.045em;
        line-height: 1.08;
        padding: 0;
    }
    .st-key-site_navigation {
        width: fit-content;
        max-width: 100%;
        align-self: center;
        margin-inline: auto;
    }
    .st-key-site_header [data-testid="stButtonGroup"] {
        justify-content: center;
        margin-inline: auto;
        width: fit-content;
        max-width: 100%;
    }
    .st-key-site_header [data-testid="stButtonGroup"] button[aria-pressed="true"] {
        color: #253e96;
        background: #e3eafe;
        border-color: #aabce9;
    }
    .st-key-profile_dashboard [class*="st-key-profile_panel_"] {
        background: #fff;
        border: 1px solid #cad4e5;
        border-radius: .75rem;
        padding: clamp(.85rem, 2vw, 1.5rem);
        gap: .65rem;
    }
    .st-key-profile_dashboard h2,
    .st-key-profile_dashboard h3 {
        padding-top: 0;
    }
    .st-key-profile_dashboard .profile-publication {
        display: grid;
        grid-template-columns: minmax(0, 1fr) auto;
        align-items: baseline;
        gap: .65rem;
        border-top: 1px solid #e3e9f3;
        padding-top: .6rem;
    }
    .profile-coauthor-count {
        text-align: right;
        font-variant-numeric: tabular-nums;
        color: #34415b;
    }
    .st-key-profile_panel_coauthors button {
        text-align: left;
        justify-content: flex-start;
    }
    .st-key-expert_publication_actions,
    .st-key-profile_publication_actions {
        margin-top: .8rem;
        padding-top: .8rem;
        border-top: 1px solid #e3e9f3;
    }
    .st-key-profile_dashboard .profile-publication time {
        color: #4b586e;
        font-size: .85rem;
    }
    .topic-chart-legend {
        display: grid;
        gap: .35rem;
        padding: 0;
        margin: .4rem 0;
        list-style: none;
    }
    .topic-chart-legend li {
        display: grid;
        grid-template-columns: .55rem minmax(0, 1fr) auto;
        align-items: baseline;
        gap: .5rem;
        font-size: .85rem;
        color: #34415b;
    }
    .topic-chart-legend span:first-child {
        width: .55rem;
        height: .55rem;
        border-radius: 50%;
    }
    .topic-chart-legend strong {
        font-variant-numeric: tabular-nums;
    }
    .st-key-expert_detail h3 {
        letter-spacing: -.035em;
    }
    .st-key-recent_publications {
        padding: .9rem 1rem;
        border: 1px solid #cad4e5;
        background: #fff;
        border-radius: .6rem;
        gap: .5rem;
    }
    .recent-publication-row {
        display: grid;
        grid-template-columns: minmax(0, 1fr) auto;
        align-items: baseline;
        gap: .75rem;
        padding-top: .55rem;
        border-top: 1px solid #e3e9f3;
        font-size: .9rem;
        line-height: 1.45;
    }
    .recent-publication-row time {
        color: #4b586e;
        font-size: .8rem;
        font-variant-numeric: tabular-nums;
    }
    .st-key-recent_publications h3 {
        padding-top: 0;
    }
    .st-key-recent_publications a {
        color: #243956;
        text-decoration-color: #a3b5df;
        text-underline-offset: .2em;
    }
    .st-key-recent_publications a:hover,
    .st-key-recent_publications a:focus-visible {
        text-decoration-color: #3156d4;
    }
    .st-key-expert_index,
    .st-key-expert_detail {
        padding: 1rem;
        border-color: #cad4e5;
        border-radius: .2rem;
    }
    .st-key-expert_index [data-testid="stRadio"] label:has(input:checked) {
        background: #dce6ff;
        color: #172137;
    }
    .st-key-expert_index [role="radiogroup"],
    .st-key-expert_index [data-testid="stRadio"] label:has(input) {
        width: 100%;
        align-self: stretch;
    }
    .st-key-expert_index [data-testid="stRadio"] label:has(input) {
        margin: 0;
        padding: .55rem;
        border-bottom: 1px solid #cad4e5;
    }
    .st-key-expert_detail h3 {
        font-size: clamp(1.8rem, 3vw, 2.45rem);
        padding: 0;
    }
    .st-key-topic_preview {
        background: #ffffff;
        border: 1px solid #cad4e5;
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
    .st-key-catalog_summary {
        padding: .1rem 0 .55rem;
    }
    .st-key-catalog_summary p {
        font-size: .85rem;
        margin: 0;
        color: #4b586e;
        line-height: 1.5;
    }
    .catalog-summary-label {
        color: #253e96;
        font-weight: 700;
        margin-right: .7rem;
    }
    .st-key-catalog_summary strong {
        color: #172137;
        font-size: .95rem;
        font-variant-numeric: tabular-nums;
        margin-right: .28em;
    }
    .st-key-catalog_search {
        max-width: 40rem;
        width: 100%;
        align-self: center;
        margin-inline: auto;
    }
    .st-key-catalog_search [data-testid="stHorizontalBlock"] {
        display: grid;
        grid-template-columns: minmax(0, 1fr) auto;
        gap: .3rem;
        padding: .15rem .25rem;
        border: 1px solid #cad4e5;
        background: #f4f6fa;
        border-radius: .5rem;
    }
    .st-key-catalog_search [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
        width: auto;
        min-width: 0;
    }
    .st-key-catalog_search [data-testid="stHorizontalBlock"]:focus-within {
        border-color: #3156d4;
    }
    .st-key-catalog_search [data-testid="stTextInput"] [data-baseweb="input"] {
        background: transparent;
        border-color: transparent;
        box-shadow: none;
    }
    .st-key-catalog_search input {
        background: transparent;
    }
    .st-key-catalog_search button {
        color: #253e96;
        background: #e3eafe;
        border-color: transparent;
    }
    .st-key-researcher_list {
        border: 1px solid #cad4e5;
        border-radius: .6rem;
        background: #fff;
        padding: .8rem 1rem;
        gap: .5rem;
    }
    .st-key-researcher_list h3 {
        padding-top: 0;
    }
    .st-key-researcher_list button {
        padding: .1rem 0;
        min-height: 1.85rem;
        color: #172137;
    }
    .st-key-researcher_list button:hover,
    .st-key-researcher_list button:focus-visible {
        color: #3156d4;
    }
    .st-key-researcher_list button strong {
        font-size: clamp(1.02rem, 1.28vw, 1.32rem);
        letter-spacing: -.025em;
    }
    .st-key-researcher_list [data-testid="stCaptionContainer"] {
        margin-top: -.25rem;
    }
    /* Shared visual system: ink for hierarchy, blue for interaction. */
    [data-testid="stAppViewContainer"] {
        --paper: #f3f5f7;
        --surface: #ffffff;
        --ink: #16263a;
        --muted: #495970;
        --accent: #274fa5;
        --tint: #e8effb;
        --edge: #d7e0eb;
        --display: Georgia, "Times New Roman", serif;
        --body: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
        background: var(--paper);
        color: var(--ink);
    }
    [data-testid="stHeader"] { background: #f3f5f7; }
    [data-testid="stMainBlockContainer"] {
        max-width: 112rem;
        padding-top: 3.35rem;
        font-family: var(--body);
    }
    [data-testid="stMainBlockContainer"] :is(p, label, input, button) {
        font-family: var(--body);
    }
    [data-testid="stMainBlockContainer"] h3 {
        color: var(--ink);
        font-size: clamp(1.15rem, 1.55vw, 1.45rem);
        line-height: 1.2;
        letter-spacing: -.027em;
    }
    .st-key-site_header {
        border-color: var(--edge);
        padding: .4rem 0 1.15rem;
        gap: .8rem;
    }
    .st-key-site_header h1 {
        color: var(--ink);
        font-family: var(--display);
        font-size: clamp(2rem, 4vw, 3.55rem);
        font-weight: 400;
        line-height: 1.04;
        letter-spacing: -.065em;
    }
    [data-testid="stMainBlockContainer"] .st-key-topic_preview h3,
    .st-key-profile_dashboard .st-key-profile_panel_identity :is(h2, h3) {
        font-family: var(--display);
        color: var(--ink);
        font-size: clamp(1.75rem, 3vw, 2.65rem);
        font-weight: 400;
        line-height: 1.12;
        letter-spacing: -.047em;
    }
    .st-key-profile_dashboard .st-key-profile_panel_identity {
        background: #eaf0f8;
        border-color: var(--edge);
        border-left: 4px solid var(--accent);
        padding: clamp(1.05rem, 2.4vw, 1.85rem);
    }
    .st-key-topic_preview,
    .st-key-researcher_list,
    .st-key-recent_publications,
    .st-key-profile_dashboard [class*="st-key-profile_panel_"]:not(.st-key-profile_panel_identity) {
        background: var(--surface);
        border-color: var(--edge);
        border-radius: .8rem;
    }
    .st-key-topic_preview,
    .st-key-profile_panel_work {
        box-shadow: 0 2px 5px #16263a0b;
    }
    .st-key-recent_publications,
    .st-key-researcher_list,
    .st-key-profile_dashboard .st-key-profile_panel_coauthors {
        padding: 1rem clamp(.9rem, 1.45vw, 1.35rem);
    }
    .st-key-profile_dashboard .profile-publication,
    .recent-publication-row,
    .st-key-expert_publication_actions,
    .st-key-profile_publication_actions {
        border-color: var(--edge);
    }
    .st-key-profile_dashboard .profile-publication,
    .recent-publication-row {
        padding-block: .6rem .15rem;
        line-height: 1.5;
    }
    .st-key-catalog_search [data-testid="stHorizontalBlock"] {
        background: var(--surface);
        border-color: var(--edge);
        border-radius: .65rem;
    }
    .st-key-catalog_search button {
        background: var(--accent);
        border-color: var(--accent);
        color: #fff;
    }
    .st-key-catalog_search button:hover,
    .st-key-catalog_search button:focus-visible {
        background: #1e427f;
        color: #fff;
    }
    [data-testid="stButtonGroup"] button[aria-pressed="true"],
    .st-key-site_header [data-testid="stButtonGroup"] button[aria-pressed="true"] {
        background: var(--tint);
        border-color: #8ea7ce;
        color: #1e427f;
    }
    .catalog-summary-label,
    .st-key-profile_dashboard a,
    .st-key-recent_publications a {
        color: var(--accent);
        text-decoration-color: #8ea7ce;
    }
    .st-key-profile_dashboard [data-testid="stCaptionContainer"] p,
    .st-key-topic_preview [data-testid="stCaptionContainer"] p {
        color: var(--muted);
    }
    .st-key-site_navigation {
        margin-top: .85rem;
    }
    .st-key-profile_dashboard .st-key-profile_panel_identity {
        background: var(--surface);
        box-shadow: inset 0 3px 0 #e8effb;
    }
    .st-key-profile_panel_identity [data-testid="stCaptionContainer"] {
        color: var(--muted);
    }
    .st-key-expert_index,
    .st-key-expert_detail {
        background: var(--surface);
        border: 1px solid var(--edge);
        border-radius: .8rem;
    }
    .expert-publication-row {
        display: grid;
        grid-template-columns: minmax(0, 1fr) auto;
        gap: .8rem;
        border-bottom: 1px solid var(--edge);
        padding: .35rem 0 .6rem;
        line-height: 1.45;
    }
    .expert-publication-row time {
        color: var(--muted);
        font-size: .85rem;
    }
    .st-key-home_publications {
        padding: clamp(1rem, 1.8vw, 1.75rem);
        background: var(--surface);
        border: 1px solid var(--edge);
        border-radius: .8rem;
    }
    [data-testid="stMainBlockContainer"] .st-key-home_publications h3 {
        padding-top: 0;
        font-size: clamp(1.05rem, 1.45vw, 1.35rem);
    }
    .st-key-home_publications .recent-publication-row {
        padding-block: .4rem .2rem;
    }
    .st-key-home_publications .home-route { margin-top: .35rem; }
    .home-route {
        display: inline-block;
        color: var(--accent, #274fa5);
        text-underline-offset: .18em;
        line-height: 1.4;
    }
    .st-key-topic_preview { padding: clamp(.9rem, 1.6vw, 1.5rem); }
    .st-key-site_header { padding-bottom: .75rem; }
    .st-key-researcher_list .home-route { padding-block: .2rem; }
    .recent-publication-row { padding-block: .45rem .25rem; }
    </style>
    """,
    unsafe_allow_html=True,
)

# Links between views do a real navigation, so the browser records them.
if "initial_route_loaded" not in st.session_state:
    st.session_state["initial_route_loaded"] = True
    try:
        browse_id = st.query_params.get("browse")
        if browse_id and browse_id in load_topic_catalogue():
            st.session_state["browse_topic_id"] = browse_id
            context = {"browse": browse_id}
            for param, key, choices in (
                ("sort", "topic_sort", {"Most publications", "Fewest publications", "Name A–Z", "Name Z–A", "Latest publication year"}),
                ("chart", "topic_chart_view", {"Bars", "Line", "Donut", "Table"}),
                ("group", "topic_table_group", {"Year", "Type"}),
            ):
                value = st.query_params.get(param)
                if value in choices:
                    st.session_state[key] = value
                    context[param] = value
            st.session_state["expert_return_context"] = context
        profile_id = st.query_params.get("researcher")
        topic_id = st.query_params.get("topic")
        if profile_id:
            profile = load_sources().researcher_profile(profile_id)
            if profile and profile.get("is_usi"):
                open_profile(profile_id)
        elif st.query_params.get("view") == "profile":
            st.session_state["explore_page"] = "Researcher Profile"
        elif topic_id:
            entry = load_topic_catalogue().get(topic_id)
            if entry:
                submit_search(entry[0], topic_id)
        elif st.query_params.get("q"):
            submit_search(st.query_params["q"])
    except (OSError, ValueError, KeyError):
        pass  # The destination view handles unavailable exports.

saved_query = st.session_state.get("submitted_topic", "")
with st.container(key="site_header"):
    st.markdown("<h1>USI Research Explorer</h1>", unsafe_allow_html=True)
    search_slot = st.container()
    with st.container(key="site_navigation"):
        page = st.segmented_control(
            "Page",
            ["Find Experts", "Researcher Profile"],
            default="Find Experts",
            required=True,
            label_visibility="collapsed",
            key="explore_page",
            on_change=sync_navigation,
        )

    if page == "Find Experts":
        with search_slot, st.container(key="catalog_search"), st.form("expert_search", border=False):
            search_col, action_col = st.columns([4, 1.25], vertical_alignment="center")
            with search_col:
                topic = st.text_input(
                    "Research topic",
                    value=None if "expert_topic" in st.session_state else saved_query,
                    placeholder="Find experts by topic — e.g. machine learning",
                    label_visibility="collapsed",
                    key="expert_topic",
                )
            with action_col:
                submitted = st.form_submit_button(
                    "Search", icon=":material/arrow_forward:", icon_position="right", type="secondary", width="content"
                )

if page == "Researcher Profile":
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
    with st.container(key="profile_dashboard"):
        with st.container(key="profile_panel_identity"):
            identity_col = st.container()
            researcher_picker, sort_picker, reset_picker = st.columns(
                [5, 3, 1.8], vertical_alignment="bottom"
            )
            with sort_picker:
                order = st.selectbox(
                    "Sort researchers",
                    ["Name A–Z", "Name Z–A", "Most publications", "Fewest publications"],
                    key="researcher_sort",
                )
            counts = {
                profile["id"]: sum(
                    article_id in articles_by_id
                    for article_id in set(profile.get("article_ids") or [])
                )
                for profile in profiles
            }
            if order == "Name Z–A":
                profiles.reverse()
            elif order in {"Most publications", "Fewest publications"}:
                profiles.sort(
                    key=lambda profile: counts[profile["id"]],
                    reverse=order == "Most publications",
                )
            with researcher_picker:
                if "selected_researcher" not in st.session_state and st.session_state.get("last_researcher"):
                    st.session_state["selected_researcher"] = st.session_state["last_researcher"]
                researcher_id = st.selectbox(
                    "Researcher",
                    options=[profile["id"] for profile in profiles],
                    format_func=lambda researcher_id: (
                        f"{sources.profiles[researcher_id]['full_name']} · {counts[researcher_id]:,}"
                        if order in {"Most publications", "Fewest publications"}
                        else sources.profiles[researcher_id]["full_name"]
                    ),
                    index=None,
                    placeholder="Select a researcher",
                    key="selected_researcher",
                    on_change=remember_researcher,
                )
            with reset_picker:
                if researcher_id is not None or order != "Name A–Z":
                    st.button(
                        "Reset profile", icon=":material/restart_alt:", on_click=reset_profile_view
                    )
            if researcher_id is None:
                with identity_col:
                    st.header("Researcher Profile")
                    st.caption("Choose a USI researcher to see their work and collaborations.")
                st.stop()

            profile = sources.researcher_profile(researcher_id)
            publications = [
                articles_by_id[article_id]
                for article_id in dict.fromkeys(profile.get("article_ids") or [])
                if article_id in articles_by_id
            ]
            publications.sort(
                key=lambda article: (-(article.get("year") or 0), article["title"].casefold())
            )

            coauthors, coauthor_source = profile_coauthors(sources, researcher_id)

            with identity_col:
                st.caption("Researcher overview")
                st.subheader(profile["full_name"])
                identity = [profile.get("role"), " · ".join(profile.get("affiliations") or [])]
                if any(identity):
                    st.caption(" · ".join(value for value in identity if value))
                publication_count = len(publications)
                publication_label = "publication" if publication_count == 1 else "publications"
                st.markdown(f"**{publication_count:,}** {publication_label} in the catalogue")

            if profile.get("biography") or profile.get("research_interests"):
                with st.expander(
                    "Biography and research interests", key=f"profile_bio_{researcher_id}"
                ):
                    if profile.get("biography"):
                        st.write(profile["biography"])
                    if profile.get("research_interests"):
                        st.markdown("**Research interests**")
                        st.write(profile["research_interests"])

        main, sidebar = st.columns([2, 1])
        with main, st.container(key="profile_panel_work"):
            work_tab, related_tab = st.tabs(["Publications", "Related articles"])
            with work_tab:
                limit_key = f"profile_publication_limit_{researcher_id}"
                title_key = f"profile_title_{researcher_id}"
                year_key = f"profile_year_{researcher_id}"
                can_reset = False
                if publications:
                    filter_col, year_col = st.columns([3, 1])
                    with filter_col:
                        title_filter = st.text_input(
                            "Filter by title", placeholder="Type part of a title",
                            key=title_key,
                            on_change=st.session_state.pop, args=(limit_key, None),
                        ).strip().casefold()
                    with year_col:
                        years = sorted({article["year"] for article in publications if article.get("year")}, reverse=True)
                        year_filter = st.selectbox(
                            "Year", [None, *years],
                            format_func=lambda year: "All years" if year is None else str(year),
                            key=year_key,
                            on_change=st.session_state.pop, args=(limit_key, None),
                        )
                    matching = [
                        article for article in publications
                        if title_filter in article["title"].casefold()
                        and (year_filter is None or article.get("year") == year_filter)
                    ]
                    limit = st.session_state.get(limit_key, 10)
                    visible = matching[:limit]
                    can_reset = bool(st.session_state[title_key]) or year_filter is not None or limit > 10
                    if matching:
                        st.caption(f"Showing {len(visible)} of {len(matching)} · Newest first")
                    else:
                        st.info("No publications match these filters.")
                else:
                    matching = visible = []
                    st.info("No publications available for this researcher.")
                for article in visible:
                    title = escape(article["title"])
                    url = article.get("url") or ""
                    if url.startswith("https://search.usi.ch/"):
                        title = f'<a href="{escape(url, quote=True)}" target="_blank" rel="noopener noreferrer">{title}</a>'
                    year = article.get("year")
                    date = f'<time datetime="{int(year)}">{int(year)}</time>' if year else ""
                    st.markdown(
                        f'<div class="profile-publication"><span>{title}</span>{date}</div>',
                        unsafe_allow_html=True,
                    )
                remaining = len(matching) - len(visible)
                if remaining or can_reset:
                    with st.container(key="profile_publication_actions", horizontal=True):
                        if remaining:
                            step = min(10, remaining)
                            st.button(
                                f"Show {step} more",
                                key=f"{limit_key}_more",
                                on_click=st.session_state.update,
                                args=({limit_key: len(visible) + step},),
                            )
                            st.button(
                                "Show all matches",
                                key=f"{limit_key}_all",
                                on_click=st.session_state.update,
                                args=({limit_key: len(matching)},),
                            )
                        if can_reset:
                            st.button(
                                "Reset publications",
                                key=f"{limit_key}_reset",
                                type="tertiary",
                                on_click=st.session_state.update,
                                args=({limit_key: 10, title_key: "", year_key: None},),
                            )
            with related_tab:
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

        with sidebar:
            with st.container(key="profile_panel_coauthors"):
                st.subheader("Top co-authors")
                st.caption(f"Ranked by shared publications · Source: {coauthor_source}")
                if not coauthors:
                    st.info("No identified co-authors in the current dataset.")
                if coauthors:
                    if st.button("Explore collaboration network", icon=":material/hub:"):
                        explore_collaborations(
                            sources, articles_by_id, researcher_id, profile["full_name"], coauthors
                        )
                    def show_coauthor(coauthor_id, shared_count):
                        coauthor = sources.researcher_profile(coauthor_id)
                        name = coauthor["full_name"] if coauthor else coauthor_id
                        label = "publication" if shared_count == 1 else "publications"
                        name_col, count_col = st.columns([3, 1], vertical_alignment="center")
                        with name_col:
                            if coauthor and coauthor.get("is_usi"):
                                st.button(
                                    f"{name} ↗",
                                    key=f"profile_coauthor_{researcher_id}_{coauthor_id}",
                                    type="tertiary",
                                    on_click=open_profile,
                                    args=(coauthor_id,),
                                )
                            else:
                                st.write(name)
                        with count_col:
                            st.markdown(
                                f'<div class="profile-coauthor-count" aria-label="{shared_count} shared {label}">'
                                f'{shared_count}</div>',
                                unsafe_allow_html=True,
                            )

                    expanded_key = f"profile_coauthors_expanded_{researcher_id}"
                    expanded = st.session_state.get(expanded_key, False)
                    for coauthor_id, shared_count in (coauthors if expanded else coauthors[:3]):
                        show_coauthor(coauthor_id, shared_count)
                    if len(coauthors) > 3:
                        st.button(
                            "Show fewer co-authors" if expanded else f"Show {len(coauthors) - 3} more co-authors",
                            key=f"{expanded_key}_toggle",
                            type="tertiary",
                            on_click=st.session_state.update,
                            args=({expanded_key: not expanded},),
                        )

    st.stop()

if submitted:
    query_text = topic.strip()
    st.session_state["submitted_topic"] = query_text
    st.session_state.pop("submitted_topic_id", None)
    st.session_state.pop("expert_publication_limit", None)
    sync_navigation()
    st.rerun()

query = st.session_state.get("submitted_topic", "")
if not query:
    try:
        articles_by_id = load_profile_articles()
        topic_catalogue = load_topic_catalogue()
    except (OSError, ValueError, KeyError):
        articles_by_id = {}
        topic_catalogue = {}

    if articles_by_id:
        counts = [("Publications", len(articles_by_id))]
        try:
            profiles = load_sources().profiles.values()
        except (OSError, ValueError, KeyError):
            pass
        else:
            usi_count = sum(profile.get("is_usi") is True for profile in profiles)
            counts.append(("USI researchers", usi_count))
        counts.append(("Indexed topics", len(topic_catalogue)))
        with st.container(key="catalog_summary"):
            metrics = " &nbsp;·&nbsp; ".join(f"<strong>{count:,}</strong> {label}" for label, count in counts)
            st.markdown(
                f'<p><span class="catalog-summary-label">Catalogue overview</span>{metrics}</p>',
                unsafe_allow_html=True,
            )

    if not topic_catalogue:
        st.info("No research topics are available in the catalogue.")
        st.stop()

    experts = None
    matched_articles = []
    with st.container(key="topic_preview"):
        picker, ordering, reset_col = st.columns([5, 3, 1.6], vertical_alignment="bottom")
        with ordering:
            order = st.selectbox(
                "Sort topics",
                ["Most publications", "Fewest publications", "Name A–Z", "Name Z–A", "Latest publication year"],
                key="topic_sort",
                on_change=st.session_state.pop,
                args=("browse_topic_id", None),
            )
        topic_order = sorted(topic_catalogue, key=lambda key: (topic_catalogue[key][0].casefold(), key))
        if order == "Name Z–A":
            topic_order.reverse()
        elif order in {"Most publications", "Fewest publications"}:
            topic_order.sort(key=lambda key: len(topic_catalogue[key][1]), reverse=order == "Most publications")
        elif order == "Latest publication year":
            topic_order.sort(
                key=lambda key: max((article.get("year") or 0 for article in topic_catalogue[key][1].values()), default=0),
                reverse=True,
            )
        if st.session_state.get("browse_topic_id") not in topic_catalogue:
            st.session_state["browse_topic_id"] = topic_order[0]
        with picker:
            active_id = st.selectbox(
                "Explore topics",
                options=topic_order,
                format_func=lambda key: f"{topic_catalogue[key][0]} · {len(topic_catalogue[key][1])}",
                key="browse_topic_id",
            )
        active_topic, topic_articles = topic_catalogue[active_id]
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
            by_type = Counter(article.get("type") or "Unknown" for article in matched_articles)
            sparse = len(matched_articles) <= 2
            chart_label, chart_control = st.columns([3, 2], vertical_alignment="center")
            view = "Table"
            if not sparse:
                with chart_control:
                    view = st.segmented_control(
                        "Publication view",
                        ["Bars", "Line", "Donut", "Table"],
                        default="Bars",
                        required=True,
                        label_visibility="collapsed",
                        key="topic_chart_view",
                    )

            selection_key = f"publication_bucket_{active_id}_{view}_{st.session_state.get('publication_bucket_revision', 0)}"
            selected_bucket = None
            dimension = "Year"
            if view == "Table":
                st.caption("Select a row to see its publications.")
                chart_label.markdown("**Publication counts**")
                dimension = st.radio("Group by", ["Year", "Type"], horizontal=True, key="topic_table_group")
                counts = sorted(by_year.items()) if dimension == "Year" else by_type.most_common()
                rows = [{dimension: str(value), "Publications": count} for value, count in counts]
                missing_years = len(matched_articles) - sum(by_year.values())
                if dimension == "Year" and missing_years:
                    rows.append({"Year": "Unknown", "Publications": missing_years})
                selected_bucket = render_publication_table(rows, dimension, f"{selection_key}_{dimension}")
            elif view == "Donut":
                dimension = "Type"
                chart_label.markdown("**Publications by type**")
                st.caption("Select a slice to see its publications.")
                type_counts = by_type.most_common()
                palette = (
                    "#274fa5", "#427879", "#8b659a", "#a65b29",
                    "#658039", "#b54c68", "#496b9c", "#827053",
                    "#5556a6", "#087c9b", "#825966", "#43556b",
                )
                chart_spec = {
                    "background": "transparent",
                    "config": {"view": {"stroke": None}},
                    "data": {"values": [
                        {"Type": kind, "Publications": count}
                        for kind, count in type_counts
                    ]},
                    "mark": {"type": "arc", "innerRadius": 46, "outerRadius": 72},
                    "encoding": {
                        "theta": {"field": "Publications", "type": "quantitative"},
                        "color": {
                            "field": "Type",
                            "type": "nominal",
                            "scale": {
                                "domain": [kind for kind, _ in type_counts],
                                "range": list(palette),
                            },
                            "legend": None,
                        },
                        "tooltip": [
                            {"field": "Type", "type": "nominal"},
                            {"field": "Publications", "type": "quantitative"},
                        ],
                    },
                    "height": 182,
                }
                donut_col, legend_col = st.columns(2, vertical_alignment="center")
                with donut_col:
                    selected_bucket = select_publication_bucket(chart_spec, dimension, selection_key)
                with legend_col:
                    legend = "".join(
                        f'<li><span aria-hidden="true" style="background:{palette[index % len(palette)]}"></span>'
                        f'<span>{escape(kind)}</span><strong>{count}</strong></li>'
                        for index, (kind, count) in enumerate(type_counts)
                    )
                    st.markdown(
                        f'<ul class="topic-chart-legend" aria-label="Publication types">{legend}</ul>',
                        unsafe_allow_html=True,
                    )
            else:
                chart_label.markdown("**Publications by year**")
                if by_year:
                    st.caption("Select a point to see its publications." if view == "Line" else "Select a bar to see its publications.")
                    chart_spec = {
                        "background": "transparent",
                        "config": {
                            "view": {"stroke": None},
                            "axis": {
                                "gridColor": "#e2e9f2",
                                "labelColor": "#4b586e",
                                "domainColor": "#cad4e5",
                                "tickColor": "#cad4e5",
                            },
                        },
                        "data": {"values": [
                            {"Year": year, "Publications": by_year[year]}
                            for year in range(min(by_year), max(by_year) + 1)
                        ]},
                        "mark": (
                            {"type": "bar", "cornerRadiusTopLeft": 3, "cornerRadiusTopRight": 3}
                            if view == "Bars"
                            else {"type": "line", "strokeWidth": 2.5}
                        ),
                        "encoding": {
                            "x": {
                                "field": "Year",
                                "type": "ordinal",
                                "axis": {"title": None, "labelAngle": 0, "labelOverlap": True},
                            },
                            "y": {
                                "field": "Publications",
                                "type": "quantitative",
                                "axis": {"title": None, "tickMinStep": 1},
                            },
                            "color": {"value": "#274fa5"},
                            "tooltip": [
                                {"field": "Year", "type": "ordinal"},
                                {"field": "Publications", "type": "quantitative"},
                            ],
                        },
                        "height": 235,
                    }
                    selected_bucket = select_publication_bucket(
                        chart_spec, dimension, selection_key, line=view == "Line",
                    )
                else:
                    st.caption("No dated matches.")

            if selected_bucket is not None:
                selected_articles = [
                    article for article in matched_articles
                    if publication_bucket(article, dimension) == str(selected_bucket)
                ]
                if selected_articles:
                    heading, action = st.columns([4, 1], vertical_alignment="center")
                    heading.markdown(f"**{len(selected_articles)} publications · {escape(str(selected_bucket))}**")
                    action.button("Clear selection", on_click=clear_publication_bucket)
                    with st.container(height=min(360, len(selected_articles) * 46 + 34), border=True):
                        for article in selected_articles:
                            render_preview_publication(article)

    default_topic = min(
        topic_catalogue,
        key=lambda key: (-len(topic_catalogue[key][1]), topic_catalogue[key][0].casefold(), key),
    )
    chart = st.session_state.get("topic_chart_view", "Bars")
    group = st.session_state.get("topic_table_group", "Year")
    browse_context = {}
    if active_id != default_topic or order != "Most publications" or chart != "Bars" or group != "Year":
        browse_context = {"browse": active_id, "sort": order, "chart": chart, "group": group}
    st.session_state["expert_return_context"] = browse_context
    sync_navigation()

    if browse_context:
        with reset_col:
            st.button("Reset view", icon=":material/restart_alt:", on_click=reset_topic_view)

    with st.container(key="home_publications"):
        authors_col, matching_col, latest_col = st.columns([1, 1.4, 1.4], gap="large")
        with authors_col:
            if experts is not None:
                st.subheader("USI authors on this topic")
                st.caption("Ranked by publications on this topic")
                if not experts:
                    st.caption("No USI profiles found for this topic.")
                for researcher_id, profile, publications in experts:
                    name = profile["full_name"] if profile else researcher_id
                    publication_label = "publication" if len(publications) == 1 else "publications"
                    detail = f"{len(publications)} {publication_label}"
                    if profile and profile.get("is_usi"):
                        context = {"researcher": researcher_id, **browse_context}
                        href = escape("?" + urlencode(context), quote=True)
                        st.markdown(
                            f'<a class="home-route" href="{href}" target="_self">'
                            f'<strong>{escape(name)}</strong> · {detail} →</a>',
                            unsafe_allow_html=True,
                        )
                    else:
                        st.text(f"{name} · {detail}")
        with matching_col:
            st.subheader("Recent publications on this topic")
            if not matched_articles:
                st.caption("No matching publications available.")
            for article in matched_articles[:3]:
                render_preview_publication(article)
            href = escape("?" + urlencode({"topic": active_id}), quote=True)
            st.markdown(
                f'<a class="home-route" href="{href}" target="_self">See search results →</a>',
                unsafe_allow_html=True,
            )
        with latest_col:
            st.subheader("Recent publications across USI")
            recent = sorted(
                (
                    article for article in articles_by_id.values()
                    if article.get("year")
                    and (article.get("url") or "").startswith("https://search.usi.ch/")
                ),
                key=lambda article: (-article["year"], article["title"].casefold()),
            )[:3]
            if not recent:
                st.info("Recent publications are unavailable.")
            for article in recent:
                title = escape(article["title"])
                url = escape(article["url"], quote=True)
                year = int(article["year"])
                st.markdown(
                    f'<div class="recent-publication-row"><a href="{url}" target="_blank" '
                    f'rel="noopener noreferrer">{title}</a><time datetime="{year}">{year}</time></div>',
                    unsafe_allow_html=True,
                )

    st.stop()

try:
    sources = load_sources()
    reported_topic_id = st.session_state.get("submitted_topic_id")
    if reported_topic_id:
        _, matching = load_topic_catalogue()[reported_topic_id]
        results = rank_experts(sources, matching.values())
        search_source = "topic catalogue"
    else:
        results, search_source = search_profile_matches(sources, query)
except (OSError, ValueError, KeyError):
    st.error("Unable to read the database exports from data/load.")
    st.stop()

if not results:
    st.caption(f"Source: {search_source}")
    st.info("No USI researchers found for this topic.")
    st.stop()

summary, reset = st.columns([4, 1], vertical_alignment="center")
with summary:
    st.caption(f"{len(results)} researchers found for “{query}” · Source: {search_source}")
with reset:
    st.button("Explore topics", on_click=submit_search, args=("",), width="stretch")
results_by_id = {
    researcher_id: (profile, articles)
    for researcher_id, profile, articles in results
}

index_col, detail_col = st.columns([1, 2])

with index_col:
    with st.container(key="expert_index", border=True):
        st.subheader("Researchers")
        st.caption("Ordered by matching publications")
        labels = {
            researcher_id: (
                f"{(profile or {}).get('full_name') or researcher_id} · {len(articles)} matching"
            )
            for researcher_id, (profile, articles) in results_by_id.items()
        }
        # Refresh the widget when counts change even if the selected ID stays the same.
        signature = sha256(repr((query, list(labels.items()))).encode()).hexdigest()
        selected_id = st.selectbox(
            "Select a researcher",
            options=list(labels),
            format_func=labels.__getitem__,
            key=f"expert_result_{signature}",
            on_change=st.session_state.pop,
            args=("expert_publication_limit", None),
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
            def show_matching_article(article):
                title = escape(article["title"])
                url = article.get("url") or ""
                if url.startswith("https://search.usi.ch/"):
                    title = f'<a href="{escape(url, quote=True)}" target="_blank" rel="noopener noreferrer">{title}</a>'
                year = article.get("year")
                date = f'<time datetime="{int(year)}">{int(year)}</time>' if year else ""
                st.markdown(
                    f'<div class="expert-publication-row"><span>{title}</span>{date}</div>',
                    unsafe_allow_html=True,
                )

            limit_key = "expert_publication_limit"
            limit = st.session_state.get(limit_key, 10)
            visible = articles[:limit]
            remaining = len(articles) - len(visible)
            st.caption(f"Showing {len(visible)} of {len(articles)}")
            for article in visible:
                show_matching_article(article)
            if remaining or limit > 10:
                with st.container(key="expert_publication_actions", horizontal=True):
                    if remaining:
                        step = min(10, remaining)
                        st.button(
                            f"Show {step} more",
                            on_click=st.session_state.update,
                            args=({limit_key: len(visible) + step},),
                        )
                        st.button(
                            "Show all matches",
                            on_click=st.session_state.update,
                            args=({limit_key: len(articles)},),
                        )
                    if limit > 10:
                        st.button(
                            "Reset publications",
                            type="tertiary",
                            on_click=st.session_state.pop,
                            args=(limit_key, None),
                        )
