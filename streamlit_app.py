"""Run with: uv run --with streamlit streamlit run streamlit_app.py"""

import csv
import json
import os
import re
from collections import Counter
from copy import copy
from io import StringIO
from html import escape
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlencode

import streamlit as st
from dotenv import load_dotenv

from usi_compass.find_experts import ExportSources, rank_experts, read_jsonl
from usi_compass.neo4j.queries import TOP_COAUTHORS


@st.cache_resource
def load_export_sources():
    return ExportSources(Path(__file__).resolve().parent / "data" / "load")

def mongo_settings():
    load_dotenv(Path(__file__).resolve().parent / ".env")
    return (
        os.getenv("MONGODB_URI", "mongodb://127.0.0.1:27017"),
        os.getenv("MONGODB_DB", "usi_compass"),
    )


@st.cache_data(ttl=60, show_spinner=False)
def load_mongo_catalogue():
    """Read catalogue documents from MongoDB; retain exports for offline development."""
    try:
        from pymongo import MongoClient
        from pymongo.errors import ConnectionFailure
    except ModuleNotFoundError as exc:
        if exc.name != "pymongo":
            raise
        return None

    uri, database = mongo_settings()
    try:
        with MongoClient(uri, serverSelectionTimeoutMS=1500, timeoutMS=3000) as client:
            db = client[database]
            profiles = {row["id"]: row for row in db.researchers.find({}, {"_id": 0})}
            articles = {row["id"]: row for row in db.articles.find({}, {"_id": 0})}
    except ConnectionFailure:
        return None
    return (profiles, articles) if profiles and articles else None


def load_sources():
    sources = load_export_sources()
    catalogue = load_mongo_catalogue()
    if catalogue is None:
        return sources
    sources = copy(sources)
    sources.profiles = catalogue[0]
    return sources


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


def rank_experts_with_authorship(sources, articles):
    from neo4j.exceptions import DriverError, Neo4jError

    articles = list(articles)
    if not articles:
        return [], None
    try:
        with load_neo4j_driver().session(database="neo4j") as session:
            rows = session.run(
                """MATCH (r:Researcher)-[authorship:AUTHORED]->(a:Article)
                   WHERE a.id IN $article_ids
                   RETURN a.id AS article_id,
                          collect(DISTINCT CASE WHEN authorship.is_usi THEN r.id END) AS researcher_ids""",
                article_ids=[article["id"] for article in articles],
            ).data()
        authors = {row["article_id"]: row["researcher_ids"] for row in rows}
        if authors:
            return rank_experts(sources, articles, authors_for_article=lambda key: authors.get(key, ())), "Neo4j"
    except (DriverError, Neo4jError):
        pass
    return rank_experts(sources, articles), "Authorship export"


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
            ranked, authorship = rank_experts_with_authorship(sources, articles)
            return ranked, "Elasticsearch", authorship, articles
        except (ConnectionError, ConnectionTimeout, NotFoundError):
            pass
    articles = sources.search_articles(query, 30)
    ranked, authorship = rank_experts_with_authorship(sources, articles)
    return ranked, "local exports", authorship, articles


@st.cache_data
def load_export_articles():
    path = Path(__file__).resolve().parent / "data" / "load" / "mongodb" / "articles.jsonl"
    return {article["id"]: article for article in read_jsonl(path)}


def load_profile_articles():
    catalogue = load_mongo_catalogue()
    return catalogue[1] if catalogue is not None else load_export_articles()


@st.cache_data(ttl=60)
def load_topic_catalogue():
    catalogue = {}
    for article in load_profile_articles().values():
        for topic in article.get("topics") or ():
            if topic.get("id") and topic.get("name"):
                entry = catalogue.setdefault(topic["id"], (topic["name"], {}))
                entry[1][article["id"]] = article
    return catalogue


SCHEMA_FILES = {
    "MongoDB": {
        name: f"mongodb/{name}.jsonl"
        for name in ("articles", "researchers", "departments", "partner_institutions")
    },
    "Neo4j": {
        label: f"neo4j/nodes_{name}.jsonl"
        for label, name in (
            ("Researcher", "researchers"), ("Article", "articles"), ("Topic", "topics"),
            ("Department", "departments"), ("PartnerInstitution", "partner_institutions"),
        )
    },
}

GRAPH_RELATIONSHIPS = (
    ("Researcher", "AUTHORED", "Article"),
    ("Researcher", "WORKS_IN", "Department"),
    ("Researcher", "AFFILIATED_WITH", "PartnerInstitution"),
    ("Department", "CONTAINS", "Department"),
    ("Article", "CITES", "Article"),
    ("Article", "ABOUT", "Topic"),
)


@st.cache_data
def lab_schema_fields(file):
    rows = read_jsonl(Path(__file__).resolve().parent / "data/load" / file)
    return sorted({key for row in rows for key in row})


def schema_diagram_spec(positions, edges, selected, embedded=None):
    dark = st.context.theme.type == "dark"
    active_edge, idle_edge = ("#a0e6c4", "#a6c5b5") if dark else ("#146354", "#587e6b")
    border, active_fill, idle_fill = ("#709b86", "#305c47", "#21382e") if dark else (
        "#9bbca9", "#d7f1e4", "#f3f8f5",
    )
    ink, muted = ("#edf0f5", "#bfcbd6") if dark else ("#152b25", "#53665e")
    nodes = [
        {"entity": name, "x": x, "y": y, "left": x - 65, "right": x + 65,
         "top": y - 22, "bottom": y + 22, "active": name == selected,
         "subtitle": "Embedded: authors[]" if name == embedded else ""}
        for name, (x, y) in positions.items()
    ]
    segments, labels, arrows = [], [], []
    for source, label, target in edges:
        x, y = positions[source]
        x2, y2 = positions[target]
        color = active_edge if selected in (source, target) else idle_edge
        if source == target:
            path = [(x - 35, y - 22), (x - 35, y - 55), (x + 35, y - 55), (x + 35, y - 26)]
            label_x, label_y, arrow_angle = x, y - 66, 180
        else:
            start, end = (x + 65, y), (x2 - 68, y2)
            path = [start, end]
            label_x, label_y = (start[0] + end[0]) / 2, (y + y2) / 2 - 13
            arrow_angle = 90 if y == y2 else (120 if y2 > y else 60)
        segments.extend(
            {"edge": label, "order": index, "x": px, "y": py, "color": color}
            for index, (px, py) in enumerate(path)
        )
        labels.append({"label": label, "x": label_x, "y": label_y, "color": color})
        arrows.append({"x": path[-1][0], "y": path[-1][1], "angle": arrow_angle, "color": color})

    def xy(x="x", y="y"):
        return {
            "x": {"field": x, "type": "quantitative", "axis": None, "scale": {"domain": [0, 660]}},
            "y": {"field": y, "type": "quantitative", "axis": None, "scale": {"domain": [0, 335], "reverse": True}},
        }

    def layer(rows, mark, encoding):
        return {"data": {"values": rows}, "mark": mark, "encoding": {"tooltip": None, **encoding}}

    color = {"field": "color", "type": "nominal", "scale": None}
    boxes = {**xy("left", "top"), "x2": {"field": "right"}, "y2": {"field": "bottom"}}
    click_target = layer(nodes, {"type": "rect", "opacity": 0.001, "cursor": "pointer"}, {
        **boxes, "tooltip": {"field": "entity", "type": "nominal", "title": "Inspect"},
    })
    click_target["params"] = [{
        "name": "schema_node", "select": {"type": "point", "fields": ["entity"], "toggle": False, "clear": False},
    }]
    return {
        "height": 335, "background": "transparent", "config": {"view": {"stroke": None}},
        "layer": [
            layer(segments, {"type": "line", "strokeWidth": 2}, {
                **xy(), "detail": {"field": "edge"}, "order": {"field": "order"}, "color": color,
            }),
            layer(arrows, {"type": "point", "shape": "triangle-up", "filled": True, "size": 66}, {
                **xy(), "angle": {"field": "angle", "type": "quantitative", "scale": None}, "color": color,
            }),
            layer(labels, {"type": "text", "fontSize": 11}, {**xy(), "text": {"field": "label"}, "color": color}),
            layer(nodes, {"type": "rect", "cornerRadius": 9, "stroke": border}, {
                **boxes, "color": {"condition": {"test": "datum.active", "value": active_fill}, "value": idle_fill},
            }),
            layer(nodes, {"type": "text", "fontWeight": "bold", "fontSize": 12, "dy": -4, "color": ink}, {
                **xy(), "text": {"field": "entity"},
            }),
            layer(nodes, {"type": "text", "fontSize": 10, "dy": 11, "color": muted}, {
                **xy(), "text": {"field": "subtitle"},
            }),
            click_target,
        ],
    }


def render_model_diagrams():
    engine = st.radio("Model", ["Neo4j", "MongoDB"], horizontal=True, key="data_model_engine")
    files = SCHEMA_FILES[engine]
    picker_key = f"diagram_entity_{engine}"
    chart_key = f"model_diagram_{engine}"
    graph, details = st.columns([2.6, 1], gap="medium")

    with details:
        entity = st.selectbox("Selected node" if engine == "Neo4j" else "Selected collection", list(files), key=picker_key)
        st.markdown(f"**Fields · {entity}**")
        st.markdown(" · ".join(f"`{field}`" for field in lab_schema_fields(files[entity])))
        st.caption("Field names from the project exports.")

    def pick_from_diagram():
        points = st.session_state[chart_key]["selection"].get("schema_node", [])
        if points and points[0].get("entity") in files:
            st.session_state[picker_key] = points[0]["entity"]

    if engine == "Neo4j":
        positions = {"Researcher": (78, 190), "Article": (330, 96), "Department": (330, 198),
                     "PartnerInstitution": (330, 294), "Topic": (580, 96)}
        edges, embedded = GRAPH_RELATIONSHIPS, None
        note = "Relationships connect node types. Co-authorship is derived through shared Article nodes."
    else:
        positions = {"researchers": (78, 145), "articles": (330, 97), "departments": (330, 255),
                     "partner_institutions": (580, 97)}
        edges = (
            ("researchers", "article_ids[]", "articles"),
            ("researchers", "institute_ids[]", "departments"),
            ("articles", "partner_ids[]", "partner_institutions"),
            ("departments", "parent_id", "departments"),
        )
        embedded = "articles"
        note = "Arrows point to referenced collections; authors[] is embedded in each article."

    with graph:
        st.caption("Click a box to highlight its connections and inspect its fields.")
        st.vega_lite_chart(
            schema_diagram_spec(positions, edges, entity, embedded),
            width="stretch", theme=None, key=chart_key, selection_mode="schema_node", on_select=pick_from_diagram,
        )
        st.caption(note)


def render_query_details(researcher_id, example, query, search_source, coauthor_source, mongo_source):
    st.caption("Inspect the queries behind this view. Opening this tab does not run them.")
    if search_source in {"Elasticsearch", "local exports"}:
        with st.expander("Elasticsearch · Match search terms"):
            if search_source == "Elasticsearch":
                st.caption("Core query from this search. Highlighting and response fields are omitted.")
            else:
                st.caption("Illustrative only: this search used local exports, not Elasticsearch.")
            try:
                from usi_compass.es_search.queries import topic_query
            except ModuleNotFoundError as exc:
                if exc.name != "elasticsearch":
                    raise
                st.caption("The Elasticsearch client is not installed in this session.")
            else:
                st.code(json.dumps({
                    "query": {"bool": {"must": topic_query(query), "filter": []}},
                    "size": 30,
                }, indent=2), language="json")
    elif search_source == "topic catalogue":
        st.caption("This view filters the topic catalogue by tag; no Elasticsearch request was sent.")

    if example:
        with st.expander("MongoDB · Look up a publication"):
            st.markdown(f"**Publication:** {example['title']}")
            st.caption(f"Illustrative single-document lookup. The app reads publication details from the "
                       f"catalogue ({mongo_source}); it does not run this findOne for each displayed article.")
            article_id = json.dumps(example["id"])
            st.code(f"db.articles.findOne({{ id: {article_id} }}, {{ _id: 0 }})", language="javascript")

    if query is None and coauthor_source:
        with st.expander("Neo4j · Rank co-authors"):
            if coauthor_source == "Neo4j":
                st.caption("This Cypher counts distinct shared articles and ranks the selected researcher’s co-authors.")
            else:
                st.caption("Illustrative Cypher: this ranking used local exports, not Neo4j.")
            st.code(TOP_COAUTHORS.strip(), language="cypher")
            st.markdown("**Parameters for this profile**")
            st.code(json.dumps({"researcher_id": researcher_id, "limit": 10}, indent=2), language="json")


def render_result_flow(researcher_id, articles, *, query=None, search_source=None, coauthor_source=None, authorship_source=None, expanded=False):
    mongo_source = "MongoDB" if load_mongo_catalogue() is not None else "local exports"
    example = articles[0] if articles else None

    with (st.container(key="technical_detail", border=True) if expanded else st.expander("Behind the results")):
        flow, models, queries, validation = st.tabs(
            ["Data flow", "Data models", "Behind the query", "Spark validation"]
        )
        with flow:
            if query is not None:
                st.markdown("**From publications to USI experts**")
                st.caption(f"Current search: {query}")
                if search_source == "topic catalogue":
                    first = ("Filter by topic", f"Topic catalogue · {mongo_source}", "Publications tagged with this topic")
                else:
                    first = ("Match search terms", search_source or "Search", "Up to 30 matching publications")
                steps = (
                    first,
                    ("Find USI authors", authorship_source or "Authorship export", "Match each publication ID to its USI authors"),
                    ("Rank and display experts", "Explorer", "Rank by matching publications and show catalogue details"),
                )
                if search_source == "Elasticsearch":
                    st.caption(f"Publication details use {mongo_source} where available; "
                               "Elasticsearch hits supply details for missing catalogue records.")
                elif search_source == "local exports":
                    st.caption("This text search uses exported article records rather than live Elasticsearch.")
            else:
                st.markdown("**One researcher ID, two lookups**")
                st.markdown(f"**Selected researcher ID:** `{researcher_id}`")
                st.caption("The same ID goes to the catalogue and to the co-author lookup independently.")
                steps = (
                    ("Publications", mongo_source, "Show the profile and its publication documents"),
                    ("Co-authors", coauthor_source or "Not loaded", "Rank collaborators by distinct shared publications"),
                )
            cards = "".join(
                f'<li><span>{escape(source)}</span>'
                f'<strong>{escape(title)}</strong><small>{escape(output)}</small></li>'
                for title, source, output in steps
            )
            st.markdown(f'<ol class="result-flow-steps">{cards}</ol>', unsafe_allow_html=True)
            if example:
                st.write("**Example publication:**", example["title"])
            context_ids = []
            if query is not None and researcher_id is not None:
                context_ids.append(f"Researcher ID: `{researcher_id}`")
            if example:
                context_ids.append(f"Publication ID: `{example['id']}`")
            if context_ids:
                st.caption(" · ".join(context_ids))
            if query is not None:
                st.caption("Select a researcher in the results to explore their profile and co-authors.")

        with models:
            st.markdown(
                "**Elasticsearch · Inverted index**  \n"
                "Article titles, abstracts, keywords and topics are searchable fields. "
                "The index retrieves relevant articles without walking author relationships."
            )
            render_model_diagrams()

        with queries:
            render_query_details(researcher_id, example, query, search_source, coauthor_source, mongo_source)

        with validation:
            st.markdown("**Do the different data models give the same answer?**")
            st.write("Two offline checks compare Spark results from Parquet snapshots with equivalent "
                     "database queries. They check both row values and order; opening this tab runs nothing.")
            checks = (
                ("Spark S2 ↔ Neo4j N4", "Distinct joint publications per institute pair",
                 "s2_institute_collaboration.json", "Neo4j N4"),
                ("Spark S5 ↔ MongoDB M6", "Distinct USI researchers per partner institution "
                 "(publication count breaks ties)", "s5_partner_ranking.json", "MongoDB M6"),
            )
            folder = Path(__file__).resolve().parent / "results" / "spark"
            for label, description, filename, reference in checks:
                status = "No saved comparison available"
                try:
                    report = json.loads((folder / filename).read_text(encoding="utf-8"))
                    count = len(report["results"])
                    if report["comparison"] == f"matches {reference} ({count} rows identical)":
                        status = f"{count:,} ordered rows matched"
                    else:
                        status = ("Not compared · reference database unavailable"
                                  if report["comparison"].startswith("not compared:")
                                  else "Saved report does not confirm a match")
                except (OSError, ValueError, TypeError, KeyError):
                    pass
                st.markdown(f"**{label}** · {status}  \n{description}")
            st.caption("Source: saved reports in results/spark/. These are not live database health checks.")



@st.dialog("Behind the results", width="large")
def show_technical_details(researcher_id, articles, *, query=None, search_source=None,
                           authorship_source=None, coauthor_source=None):
    render_result_flow(researcher_id, articles, query=query, search_source=search_source,
                       authorship_source=authorship_source, coauthor_source=coauthor_source,
                       expanded=True)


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


def render_coauthor_graph(sources, researcher, coauthors, selected_id, chart_key, on_select, *, inline=False):
    """Show only observed direct collaborations, not inferred links between co-authors."""
    dark = st.context.theme.type == "dark"
    graph_accent = "#91c6b5" if dark else "#146354"
    graph_ink = "#edf0f5" if dark else "#152b25"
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
            "x": 0.43 if inline else 0.63,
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
                            "condition": {"test": "datum.Selected", "value": graph_accent},
                            "value": "#a8c6b6",
                        },
                        "tooltip": tooltip,
                    },
                },
                {
                    "mark": {"type": "circle", "size": 120, "color": graph_accent, "opacity": 1},
                    "encoding": {**position, "tooltip": tooltip},
                },
                {
                    "mark": {"type": "text", "align": "left", "dx": 11, "fontSize": 12 if inline else 14, "limit": 210, "color": graph_ink},
                    "encoding": {**position, "text": {"field": "Label"}, "tooltip": tooltip},
                },
                {
                    "data": {"values": [{"x": center_x, "y": edges[0]["center_y"], "Name": researcher}]},
                    "mark": {"type": "circle", "size": 230, "color": graph_ink, "opacity": 1},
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


def render_collaborations(sources, articles_by_id, researcher_id, researcher, coauthors, *, inline=False):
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

    if inline:
        details, chart = st.container(), st.container()
    else:
        chart, details = st.columns([3, 2], gap="medium")
    with details:
        selected = st.selectbox(
            "Explore a collaboration", list(names), format_func=names.__getitem__, key=picker_key,
        )
    with chart:
        render_coauthor_graph(sources, researcher, coauthors, selected, chart_key, select_from_graph, inline=inline)
    with (st.container() if inline else details):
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


@st.dialog("Collaboration explorer", width="large")
def explore_collaborations(sources, articles_by_id, researcher_id, researcher, coauthors):
    render_collaborations(sources, articles_by_id, researcher_id, researcher, coauthors)


def open_profile(researcher_id):
    st.session_state["explore_page"] = "Researcher Profile"
    st.session_state["selected_researcher"] = researcher_id
    remember_researcher()


def submit_search(topic, topic_id=None):
    st.session_state["expert_search_revision"] = st.session_state.get("expert_search_revision", 0) + 1
    st.session_state["submitted_topic"] = topic
    st.session_state["expert_topic"] = topic
    st.session_state["submitted_topic_id"] = topic_id
    st.session_state.pop("expert_publication_limit", None)
    sync_navigation()


def reset_profile_view():
    researcher_id = st.session_state.get("selected_researcher")
    if researcher_id:
        st.session_state.update({
            f"profile_title_{researcher_id}": "",
            f"profile_year_{researcher_id}": None,
            f"profile_publication_limit_{researcher_id}": 10,
            f"profile_coauthors_expanded_{researcher_id}": False,
        })
    st.session_state["selected_researcher"] = None
    st.session_state["researcher_sort"] = "Name A–Z"
    remember_researcher()


def reset_topic_view():
    clear_publication_bucket()
    st.session_state.pop("expert_return_context", None)
    # Removing a widget key alone lets Streamlit reuse its frontend value on rerun.
    st.session_state.update({
        "browse_topic_id": None,
        "topic_sort": "Most publications",
        "topic_chart_view": "Bars",
        "topic_table_group": "Year",
    })
    submit_search("")


def biography_paragraphs(value):
    """Preserve source paragraphs and make long, flattened biographies readable."""
    paragraphs = []
    for block in re.split(r"\n\s*\n", value.strip()):
        block = re.sub(r"\s+", " ", block).strip()
        block = re.sub(r"\s+([,;.!?])", r"\1", block)
        block = re.sub(r"(?<=[a-z]{3}\.)(?=[A-Z][a-z])", " ", block)
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", block)
        current = ""
        for sentence in sentences:
            if current and len(current) >= 300 and not re.search(
                r"\b(?:[A-Z]|Prof|Dr|Mr|Ms|Mrs|Ph\.D|etc|e\.g|i\.e)\.$", current
            ):
                paragraphs.append(current)
                current = ""
            current = f"{current} {sentence}".strip()
        if current:
            paragraphs.append(current)
    return paragraphs


def biography_html(value):
    paragraphs = []
    for paragraph in biography_paragraphs(value):
        parts = re.split(r"(https?://[^\s<>]+)", paragraph)
        for i in range(1, len(parts), 2):
            url = parts[i].rstrip(".,;!?)]")
            suffix = parts[i][len(url):]
            parts[i] = f'<a href="{escape(url, quote=True)}" target="_blank" rel="noopener noreferrer">{escape(url)}</a>{escape(suffix)}'
        paragraphs.append("<p>" + "".join(part if i % 2 else escape(part) for i, part in enumerate(parts)) + "</p>")
    return paragraphs


def render_researcher_about(profile):
    """Keep a readable overview with the complete source biography available."""
    bio = profile.get("biography") or ""
    interests = profile.get("research_interests") or ""
    if not bio.strip() and not interests.strip():
        if not profile.get("has_usi_profile"):
            message = "This author is indexed through publications; no USI profile biography is available in the catalogue."
        else:
            message = "No biography or research interests were provided in the source profile."
        st.caption(message)
        return

    paragraphs = biography_html(bio) if bio.strip() else []
    source_url = profile.get("profile_url") or ""
    source = (f'<a class="bio-source-link" href="{escape(source_url, quote=True)}" target="_blank" rel="noopener noreferrer">Official USI profile ↗</a>'
              if source_url.startswith("https://search.usi.ch/") else "")
    body = ['<section class="researcher-biography"><div class="bio-sidebar">'
            '<div class="bio-kicker">RESEARCHER PROFILE</div><h3>Biography</h3>'
            '<p>Background and academic experience from the source profile.</p>' + source + '</div>'
            '<div class="bio-reading">']
    if paragraphs:
        body.append('<div class="bio-lead">' + paragraphs[0] + '</div>')
        if len(paragraphs) > 1:
            body.append('<details class="bio-more"><summary>Read full biography</summary><div class="bio-full">' + "".join(paragraphs[1:]) + '</div></details>')
    else:
        body.append('<p class="bio-note">No biography provided in the source profile.</p>')
    if interests.strip():
        body.append('<div class="bio-interests"><h4>Research interests</h4>' + "".join(biography_html(interests)) + '</div>')
    body.append("</div></section>")
    st.markdown("".join(body), unsafe_allow_html=True)


def render_profile_work(sources, articles_by_id, researcher_id, profile, publications):
    with st.container(key="profile_panel_work"):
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


st.set_page_config(page_title="USI Compass", layout="wide")

st.markdown(
    """
    <style>
    [data-testid="stMainBlockContainer"] {
        max-width: 118rem;
        padding: 3rem clamp(1rem, 3vw, 3rem) 2rem;
    }
    [data-testid="stAppViewContainer"], [data-testid="stHeader"] {
        background: light-dark(#f2f6f4, #111318);
    }
    .st-key-site_header {
        border-bottom: 1px solid light-dark(#d8e6df, #3d4652);
        padding: .35rem 0 .85rem;
    }
    .st-key-site_header h1 {
        color: light-dark(#152b25, #edf0f5);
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
        color: light-dark(#146354, #91c6b5);
        background: light-dark(#e1f3eb, #303a40);
        border-color: light-dark(#92c3aa, #546371);
    }
    .st-key-profile_dashboard [class*="st-key-profile_panel_"] {
        background: light-dark(#fff, #1c2027);
        border: 1px solid light-dark(#d8e6df, #3d4652);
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
        border-top: 1px solid light-dark(#e1ebe5, #323b46);
        padding-top: .6rem;
    }
    .profile-coauthor-count {
        text-align: right;
        font-variant-numeric: tabular-nums;
        color: light-dark(#344a40, #c1c9d4);
    }
    .st-key-profile_panel_coauthors button {
        text-align: left;
        justify-content: flex-start;
    }
    .st-key-expert_publication_actions,
    .st-key-profile_publication_actions {
        margin-top: .8rem;
        padding-top: .8rem;
        border-top: 1px solid light-dark(#e1ebe5, #323b46);
    }
    .st-key-profile_dashboard .profile-publication time {
        color: light-dark(#53665e, #c1c9d4);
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
        color: light-dark(#344a40, #c1c9d4);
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
        border: 1px solid light-dark(#d8e6df, #3d4652);
        background: light-dark(#fff, #1c2027);
        border-radius: .6rem;
        gap: .5rem;
    }
    .recent-publication-row {
        display: grid;
        grid-template-columns: minmax(0, 1fr) auto;
        align-items: baseline;
        gap: .75rem;
        padding-top: .55rem;
        border-top: 1px solid light-dark(#e1ebe5, #323b46);
        font-size: .9rem;
        line-height: 1.45;
    }
    .recent-publication-row time {
        color: light-dark(#53665e, #c1c9d4);
        font-size: .8rem;
        font-variant-numeric: tabular-nums;
    }
    .st-key-recent_publications h3 {
        padding-top: 0;
    }
    .st-key-recent_publications a {
        color: light-dark(#234a3c, #c4e2d8);
        text-decoration-color: light-dark(#9ebcae, #76a995);
        text-underline-offset: .2em;
    }
    .st-key-recent_publications a:hover,
    .st-key-recent_publications a:focus-visible {
        text-decoration-color: light-dark(#167769, #a6d1c1);
    }
    .st-key-expert_index,
    .st-key-expert_detail {
        padding: 1rem;
        border-color: light-dark(#d8e6df, #3d4652);
        border-radius: .2rem;
    }
    .st-key-expert_index [data-testid="stRadio"] label:has(input:checked) {
        background: light-dark(#e1f3eb, #303a40);
        color: light-dark(#152b25, #edf0f5);
    }
    .st-key-expert_index [role="radiogroup"],
    .st-key-expert_index [data-testid="stRadio"] label:has(input) {
        width: 100%;
        align-self: stretch;
    }
    .st-key-expert_index [data-testid="stRadio"] label:has(input) {
        margin: 0;
        padding: .55rem;
        border-bottom: 1px solid light-dark(#d8e6df, #3d4652);
    }
    .st-key-expert_detail h3 {
        font-size: clamp(1.8rem, 3vw, 2.45rem);
        padding: 0;
    }
    .st-key-topic_preview {
        background: light-dark(#ffffff, #1c2027);
        border: 1px solid light-dark(#d8e6df, #3d4652);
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
        color: light-dark(#53665e, #c1c9d4);
        line-height: 1.5;
    }
    .catalog-summary-label {
        color: light-dark(#146354, #91c6b5);
        font-weight: 700;
        margin-right: .7rem;
    }
    .st-key-catalog_summary strong {
        color: light-dark(#152b25, #edf0f5);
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
        border: 1px solid light-dark(#d8e6df, #3d4652);
        background: light-dark(#f2f6f4, #111318);
        border-radius: .5rem;
    }
    .st-key-catalog_search [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
        width: auto;
        min-width: 0;
    }
    .st-key-catalog_search [data-testid="stHorizontalBlock"]:focus-within {
        border-color: light-dark(#167769, #a6d1c1);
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
        color: light-dark(#146354, #91c6b5);
        background: light-dark(#e1f3eb, #303a40);
        border-color: transparent;
    }
    .st-key-researcher_list {
        border: 1px solid light-dark(#d8e6df, #3d4652);
        border-radius: .6rem;
        background: light-dark(#fff, #1c2027);
        padding: .8rem 1rem;
        gap: .5rem;
    }
    .st-key-researcher_list h3 {
        padding-top: 0;
    }
    .st-key-researcher_list button {
        padding: .1rem 0;
        min-height: 1.85rem;
        color: light-dark(#152b25, #edf0f5);
    }
    .st-key-researcher_list button:hover,
    .st-key-researcher_list button:focus-visible {
        color: light-dark(#167769, #a6d1c1);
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
        --paper: light-dark(#f2f6f4, #111318);
        --surface: light-dark(#ffffff, #1c2027);
        --ink: light-dark(#152b25, #edf0f5);
        --muted: light-dark(#53665e, #c1c9d4);
        --accent: light-dark(#146354, #91c6b5);
        --tint: light-dark(#e1f3eb, #303a40);
        --edge: light-dark(#d8e6df, #46515f);
        --display: Georgia, "Times New Roman", serif;
        --body: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
        background: var(--paper);
        color: var(--ink);
    }
    [data-testid="stHeader"] { background: light-dark(#f2f6f4, #111318); }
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
        background: light-dark(#e1f3eb, #303a40);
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
        background: light-dark(#146354, #91c6b5);
        border-color: transparent;
        color: light-dark(#fff, #17231f);
    }
    .st-key-catalog_search button:hover,
    .st-key-catalog_search button:focus-visible {
        background: light-dark(#104b40, #b3d8cb);
        color: light-dark(#fff, #17231f);
    }
    [data-testid="stButtonGroup"] button[aria-pressed="true"],
    .st-key-site_header [data-testid="stButtonGroup"] button[aria-pressed="true"] {
        background: var(--tint);
        border-color: light-dark(#76ad95, #76a995);
        color: light-dark(#104b40, #b3d8cb);
    }
    .catalog-summary-label,
    .st-key-profile_dashboard a,
    .st-key-recent_publications a {
        color: var(--accent);
        text-decoration-color: light-dark(#76ad95, #76a995);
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
        box-shadow: inset 0 3px 0 light-dark(#e1f3eb, #303a40);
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
        color: var(--accent, light-dark(#146354, #91c6b5));
        text-underline-offset: .18em;
        line-height: 1.4;
    }
    .st-key-topic_preview { padding: clamp(.9rem, 1.6vw, 1.5rem); }
    .st-key-site_header { padding-bottom: .75rem; }
    .st-key-researcher_list .home-route { padding-block: .2rem; }
    .recent-publication-row { padding-block: .45rem .25rem; }

    [data-testid="stMainBlockContainer"] [data-testid="stCaptionContainer"] p {
        color: light-dark(#596f65, #aeb9c8);
    }
    [data-testid="stTabs"] [role="tab"][aria-selected="true"] {
        color: light-dark(#146354, #91c6b5);
    }

    .result-flow-steps {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(min(100%, 12rem), 1fr));
        gap: .7rem;
        list-style: none;
        padding: 0;
        margin: .2rem 0 0;
    }
    .result-flow-steps li {
        display: grid;
        gap: .25rem;
        background: var(--tint);
        border: 1px solid var(--edge);
        border-radius: .65rem;
        padding: .75rem .9rem;
        overflow-wrap: anywhere;
    }
    .result-flow-steps span, .result-flow-steps small {
        color: var(--muted);
        font-size: .85rem;
    }

    /* Scale rem-based text, controls and spacing only on large browser viewports. */
    @media (min-width: 1920px) {
        html {
            font-size: clamp(100%, calc(100% + (100vw - 1920px) / 200), 150%);
        }
        [data-testid="stMainBlockContainer"] {
            max-width: clamp(112rem, 78vw, 144rem);
        }
    }

    [data-testid="stAppViewContainer"] { --display: var(--body); }
    .st-key-site_header { padding: .55rem 0 .9rem; background:var(--paper); }
    [data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] > [data-testid="stElementContainer"]:has(> .st-key-site_header),
    [data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] > [data-testid="stLayoutWrapper"]:has(> .st-key-site_header),
    [data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] > .st-key-site_header {
        position:sticky; top:3.75rem; z-index:20; background:var(--paper);
    }
    .st-key-site_navigation { margin: 0 0 0 auto; }
    .st-key-site_header [data-testid="stButtonGroup"] { margin: 0 0 0 auto; }
    .compass-brand { display:flex; align-items:center; gap:.6rem; color:var(--ink); font-weight:750; font-size:1.05rem; }
    .compass-mark { display:inline-grid; place-items:center; height:2.35rem; width:2.35rem; border-radius:.65rem; background:light-dark(#146354,#91c6b5); color:light-dark(#fff,#17231f); font-size:1.35rem; }
    .compass-label,.compass-eyebrow { font-size:.65rem; font-weight:800; letter-spacing:.13em; color:var(--accent); }
    .compass-label { margin-left:.4rem; }
    .st-key-search_intro { padding:1.5rem 0 1rem; text-align:center; }
    .st-key-search_intro .compass-eyebrow, .st-key-search_intro .compass-intro { text-align:center!important; }
    .st-key-search_intro h1 { text-align:center; color:var(--ink); font-family:var(--body); font-size:clamp(2.25rem,4vw,3.75rem); font-weight:650; letter-spacing:-.055em; line-height:1.05; margin:.35rem 0; padding:0; }
    .compass-intro { color:var(--muted); margin:.5rem 0; font-size:1rem; }
    .st-key-catalog_search { margin-inline:auto; max-width:43rem; align-self:center; }
    .st-key-catalog_search [data-testid="stHorizontalBlock"] { padding:.4rem; box-shadow:0 4px 14px #152b2510; }
    .st-key-catalog_search [data-testid="stTextInput"] [data-baseweb="input"] { background:light-dark(#f3f8f5,#282d36); border-radius:.55rem; }
    .st-key-catalog_summary { padding:.7rem .9rem; border:1px solid var(--edge); border-radius:.8rem; background:var(--surface); }
    .st-key-profile_dashboard .st-key-profile_panel_identity :is(h2,h3), [data-testid="stMainBlockContainer"] .st-key-topic_preview h3 { font-weight:650; letter-spacing:-.045em; }
    .st-key-expert_detail,.st-key-expert_index,.st-key-topic_preview,.st-key-home_publications { box-shadow:0 4px 18px #152b2508; }
    .profile-coauthor-count { background:var(--tint); border-radius:999px; padding:.22rem .6rem; width:fit-content; margin-left:auto; color:var(--accent); font-weight:700; }
    [data-testid="stMainBlockContainer"] a { color:var(--accent); }
    .st-key-expert_detail .st-key-profile_panel_work h3 { font-size:1.1rem; }
    [data-testid="stMainBlockContainer"] [data-testid="stCaptionContainer"] { color:var(--muted); opacity:1; }
    [data-testid="stMainBlockContainer"] [data-testid="stCaptionContainer"] p { color:var(--muted)!important; opacity:1; }
    [data-testid="stMainBlockContainer"] button[kind="primary"] { color:light-dark(#fff,#17231f); }
    .st-key-profile_panel_coauthors button p, .st-key-expert_index button p { white-space:normal; overflow-wrap:anywhere; }
    .st-key-expert_index button { white-space:normal; text-align:left; justify-content:flex-start; font-size:.86rem; }
    .st-key-expert_index button[kind="primary"] { background:var(--tint); border-color:var(--accent); color:var(--accent); }
    .st-key-expert_index button[kind="primary"]:hover { background:var(--tint); color:var(--accent); }
    @media(max-width:760px){.compass-label{display:none}.st-key-site_navigation{margin-inline:0 auto}.st-key-search_intro{padding-top:.75rem}}

    .st-key-catalog_summary { padding:1.35rem 1.5rem; }
    .catalog-overview { display:grid; grid-template-columns:minmax(0,.9fr) minmax(0,1.4fr); align-items:stretch; gap:1rem; }
    .catalog-overview-title { display:flex; flex-direction:column; justify-content:center; gap:.35rem; padding:.35rem 0; }
    .catalog-overview-title .compass-eyebrow { display:block; line-height:1.15; margin:0; }
    .catalog-overview-title h2 { font-size:clamp(1.2rem,2vw,1.65rem); font-weight:550; letter-spacing:-.035em; margin:0; padding:0!important; line-height:1.2; }
    .catalog-metrics { display:grid; grid-template-columns:repeat(auto-fit,minmax(7rem,1fr)); gap:0; align-items:center; }
    .catalog-metric { border-left:1px solid var(--edge); padding:.65rem .8rem; display:flex; flex-direction:column; align-items:center; justify-content:center; text-align:center; gap:.4rem; }
    .st-key-catalog_summary .catalog-metric strong { font-size:1.45rem; font-weight:750; line-height:1; margin:0; }
    .catalog-metric span { font-size:.72rem; color:var(--muted); font-weight:650; }
    .compass-eyebrow { text-transform:uppercase; }
    .compass-eyebrow span { color:var(--muted); font-weight:650; letter-spacing:0; text-transform:none; }
    .workspace-identity { display:flex; align-items:center; gap:.9rem; margin:.35rem 0 .7rem; }
    .workspace-avatar { display:grid; place-items:center; width:3.1rem; min-width:3.1rem; height:3.1rem; border-radius:.65rem; background:var(--tint); color:var(--accent); font-weight:800; font-size:1.05rem; }
    .workspace-identity h2 { margin:0; padding:0; font-size:clamp(1.3rem,2vw,1.7rem); line-height:1.15; font-weight:600; letter-spacing:-.035em; }
    .workspace-identity p { margin:.3rem 0 0; line-height:1.35; color:var(--muted); font-size:.85rem; }
    .st-key-expert_index h3 { font-size:1.45rem!important; font-weight:600; }
    .st-key-expert_index [class*="st-key-expert_card_"] button { display:flex; justify-content:flex-start!important; text-align:left!important; gap:.55rem; padding:.5rem .65rem; min-height:3.35rem; border-radius:.55rem; }
    .st-key-expert_index [class*="st-key-expert_card_"] button::before { display:grid; place-items:center; min-width:2.15rem; height:2.15rem; border-radius:.5rem; color:var(--accent); background:var(--tint); font-size:.75rem; font-weight:750; }
    .st-key-expert_index [class*="st-key-expert_card_"] button::after { content:"↗"; margin-left:auto; font-size:.9rem; }
    .st-key-expert_index [class*="st-key-expert_card_"] button p { text-align:left; font-size:.78rem; line-height:1.25; }
    .st-key-expert_index [class*="st-key-expert_card_"] button strong { font-size:.88rem; color:var(--ink); }
    .st-key-expert_index [data-testid="stVerticalBlock"] { gap:.45rem; }
    .st-key-expert_detail .expert-publication-row a { text-decoration:none; color:var(--ink); }
    .st-key-expert_detail .expert-publication-row a:hover { text-decoration:underline; color:var(--accent); }
    @media(max-width:760px){ .catalog-metric { padding:.3rem .55rem; } .catalog-overview{grid-template-columns:1fr;gap:.8rem;} }
    .st-key-workspace_navigation [role="radiogroup"] { gap:.35rem; }
    .st-key-workspace_navigation button[data-variant="segmented_control"] { border:1px solid var(--edge); border-radius:.5rem!important; background:var(--surface); }
    .st-key-workspace_navigation button[aria-checked="true"] { background:light-dark(#146354,#91c6b5)!important; color:light-dark(#fff,#17231f)!important; border-color:transparent!important; }
    .st-key-workspace_navigation button[aria-checked="true"] p { color:inherit!important; }
    .st-key-expert_index [class*="st-key-expert_card_"] button > div { flex:1; min-width:0; justify-content:flex-start; }
    .st-key-expert_index [class*="st-key-expert_card_"] button [data-testid="stMarkdownContainer"] { width:100%; text-align:left; }
    .st-key-workspace_actions { margin-top:1rem; }
    .st-key-expert_detail .st-key-profile_panel_work { box-shadow:none; }
    .st-key-profile_panel_work .profile-publication, .expert-publication-row {
        display:grid; grid-template-columns:minmax(0,1fr) auto; align-items:baseline;
        gap:1rem; border-top:0; border-bottom:1px solid var(--edge); padding:.5rem 0 .65rem; line-height:1.45;
    }
    .st-key-profile_panel_work .profile-publication time, .expert-publication-row time { color:var(--muted); font-size:.85rem; white-space:nowrap; }
    .st-key-profile_panel_work .profile-publication a { color:var(--ink); text-decoration:none; }
    .st-key-profile_panel_work .profile-publication a:hover { color:var(--accent); text-decoration:underline; }
    .researcher-biography { border:1px solid var(--edge); border-radius:.7rem; background:var(--surface); padding:clamp(1rem,2vw,1.6rem); overflow-wrap:anywhere; }
    .st-key-site_header a.compass-brand { color:var(--ink); text-decoration:none; width:fit-content; }
    .st-key-site_header a.compass-brand:hover strong { color:var(--accent); }
    .researcher-biography { display:grid; grid-template-columns:minmax(12rem,1fr) minmax(0,3fr); gap:clamp(1rem,3vw,2.5rem); margin-bottom:1rem; }
    .bio-sidebar { padding-right:1.2rem; border-right:1px solid var(--edge); }
    .bio-sidebar h3 { margin:0 0 .4rem; padding:0!important; font-size:1.45rem!important; }
    .bio-sidebar p { font-size:.83rem!important; color:var(--muted)!important; }
    .bio-source-link { display:inline-block; margin-top:.7rem; font-size:.83rem; font-weight:650; }
    .bio-reading { max-width:none; margin:0; }
    .bio-reading .bio-lead { border-left:0; padding:0; }
    .bio-reading .bio-full { font-size:.9rem; }
    .st-key-home_publications > div > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] + [data-testid="stColumn"],
    .st-key-home_publications [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] + [data-testid="stColumn"] { border-left:1px solid var(--edge); padding-left:clamp(.8rem,1.7vw,1.5rem); }
    .st-key-home_publications a.home-author { display:grid; grid-template-columns:auto minmax(0,1fr) auto; align-items:center; gap:.65rem; padding:.7rem .55rem; border:1px solid var(--edge); border-radius:.55rem; text-decoration:none; color:var(--ink); background:var(--surface); }
    .st-key-home_publications a.home-author:hover { background:var(--tint); border-color:var(--accent); }
    .home-author-avatar { display:grid; place-items:center; width:2rem; height:2rem; border-radius:.45rem; color:var(--accent); background:var(--tint); font-size:.75rem; font-weight:750; }
    .home-author strong, .home-author small { display:block; line-height:1.3; }
    .home-author small { color:var(--muted); font-size:.75rem; margin-top:.15rem; }
    .home-author-arrow { color:var(--accent); }
    @media(max-width:760px) { .researcher-biography { grid-template-columns:1fr; gap:.8rem; } .bio-sidebar { border-right:0; border-bottom:1px solid var(--edge); padding:0 0 .8rem; } .st-key-home_publications [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] + [data-testid="stColumn"] { border-left:0; padding-left:0; } }
    .bio-reading .bio-kicker { text-align:left; }
    .bio-source { border-top:1px solid var(--edge); margin-top:1.2rem; padding-top:.8rem; font-size:.72rem; color:var(--muted); text-align:center; }
    .st-key-expert_detail { max-width:68rem; width:100%; margin-inline:auto; align-self:center; padding:clamp(1rem,2vw,1.75rem); }
    .st-key-expert_publications, .st-key-expert_collaborators { border:1px solid var(--edge); border-radius:.7rem; padding:clamp(.9rem,1.7vw,1.4rem); margin-top:.9rem; }
    .st-key-expert_detail .workspace-identity { margin:.6rem 0 1rem; }
    .st-key-expert_detail .workspace-identity h2 { font-size:clamp(1.6rem,3vw,2.15rem); }
    .st-key-expert_detail .workspace-actions-note { color:var(--muted); font-size:.8rem; }
    .workspace-coauthor-row { display:flex; align-items:center; gap:.75rem; border-bottom:1px solid var(--edge); padding:.65rem 0; }
    .workspace-coauthor-row strong { flex:1; color:var(--ink); }
    .workspace-coauthor-row span:last-child { color:var(--accent); background:var(--tint); border-radius:999px; padding:.25rem .6rem; font-size:.8rem; }
    .bio-kicker { color:var(--accent); font-size:.72rem; font-weight:750; letter-spacing:.12em; margin-bottom:.8rem; }
    .researcher-biography p { font-size:.93rem!important; color:var(--ink); line-height:1.75; max-width:none; margin:0 0 1rem; text-align:left; }
    .researcher-biography p:last-child { margin-bottom:0; }
    .researcher-biography .bio-lead { border-left:0; padding:0; }
    .researcher-biography .bio-lead p { color:var(--ink); font-size:.98rem!important; }
    .bio-more { margin-top:1rem; border-top:1px solid var(--edge); padding-top:.8rem; }
    .bio-more summary { cursor:pointer; color:var(--accent); font-size:.85rem; font-weight:650; }
    .bio-full { padding-top:1rem; }
    .bio-interests { margin-top:1.1rem; background:var(--tint); border-radius:.5rem; padding:.9rem 1rem; }
    .bio-interests h4 { font-size:.9rem; color:var(--accent); padding:0; margin:0 0 .45rem; }
    .st-key-workspace_navigation button[kind="primary"] { background:light-dark(#146354,#91c6b5)!important; border-color:transparent!important; }
    .st-key-workspace_navigation button:disabled { opacity:.45; }
    .st-key-expert_index [class*="st-key-expert_card_"] button { min-height:3.65rem; }
    .workspace-matches { display:flex; align-items:center; justify-content:space-between; gap:.6rem; }
    .workspace-matches strong { font-size:1rem; font-weight:600; }
    .workspace-matches span { display:inline-block; padding:.3rem .65rem; background:var(--tint); color:var(--accent); border-radius:999px; font-size:.75rem; }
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
    brand, navigation = st.columns([1.6, 1], vertical_alignment="center")
    with brand:
        st.markdown('<a class="compass-brand" href="./" target="_self" aria-label="USI Compass home"><span class="compass-mark">✧</span><strong>USI Compass</strong><span class="compass-label">RESEARCH EXPLORER</span></a>', unsafe_allow_html=True)
    with navigation, st.container(key="site_navigation"):
        page = st.segmented_control(
            "Page", ["Find Experts", "Researcher Profile"],
            default="Find Experts", required=True, label_visibility="collapsed",
            key="explore_page", on_change=sync_navigation,
        )

if page == "Find Experts":
    with st.container(key="search_intro"):
        st.markdown(
            '<div class="compass-eyebrow">UNIVERSITÀ DELLA SVIZZERA ITALIANA</div>'
            '<h1>Research workspace</h1>'
            '<p class="compass-intro">Find experts, explore publications and discover collaborators.</p>',
            unsafe_allow_html=True,
        )
        with st.container(key="catalog_search"), st.form("expert_search", border=False):
            search_col, action_col = st.columns([4, 1.25], vertical_alignment="center")
            with search_col:
                topic = st.text_input(
                    "Research topic", value=None if "expert_topic" in st.session_state else saved_query,
                    placeholder="Find experts by topic — e.g. machine learning",
                    label_visibility="collapsed", key="expert_topic",
                )
            with action_col:
                submitted = st.form_submit_button(
                    "Search", icon=":material/arrow_forward:", icon_position="right", type="primary", width="content"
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
                profile_ids = [profile["id"] for profile in profiles]
                last_researcher = st.session_state.get("last_researcher")
                # Changing the option labels or ordering can reset the widget’s frontend value.
                # Keep the stable ID already recorded by the selection callback.
                st.session_state["selected_researcher"] = (
                    last_researcher if last_researcher in counts else None
                )
                researcher_id = st.selectbox(
                    "Researcher",
                    options=profile_ids,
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

            identity_text, identity_action = identity_col.columns([4, 1.4], vertical_alignment="center")
            with identity_text:
                source = "MongoDB" if load_mongo_catalogue() is not None else "local exports"
                name = profile["full_name"]
                initials = "".join(part[0] for part in name.split()[:2] if part).upper()
                identity = " · ".join(value for value in (profile.get("role"), " · ".join(profile.get("affiliations") or [])) if value)
                st.markdown(
                    f'<div class="compass-eyebrow">Researcher overview <span>· {source}</span></div>'
                    f'<div class="workspace-identity"><span class="workspace-avatar">{escape(initials)}</span>'
                    f'<div><h2>{escape(name)}</h2>{f"<p>{escape(identity)}</p>" if identity else ""}</div></div>',
                    unsafe_allow_html=True,
                )
                publication_count = len(publications)
                publication_label = "publication" if publication_count == 1 else "publications"
                st.markdown(f"**{publication_count:,}** {publication_label} in the catalogue")

            with identity_action:
                if st.button("Behind the results ↗", key=f"profile_technical_{researcher_id}_open", width="stretch"):
                    show_technical_details(researcher_id, publications, coauthor_source=coauthor_source)

        render_researcher_about(profile)

        main, sidebar = st.columns([2, 1])
        with main:
            render_profile_work(sources, articles_by_id, researcher_id, profile, publications)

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
    st.session_state["expert_search_revision"] = st.session_state.get("expert_search_revision", 0) + 1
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
            metrics = "".join(
                f'<div class="catalog-metric"><strong>{count:,}</strong><span>{escape(label)}</span></div>'
                for label, count in counts
            )
            st.markdown(
                '<div class="catalog-overview"><div class="catalog-overview-title">'
                '<span class="compass-eyebrow">Catalogue overview</span><h2>Explore USI research</h2>'
                f'</div><div class="catalog-metrics">{metrics}</div></div>',
                unsafe_allow_html=True,
            )

    if not topic_catalogue:
        st.info("No research topics are available in the catalogue.")
        st.stop()

    experts = None
    matched_articles = []
    with st.container(key="topic_preview"):
        picker, ordering = st.columns([5, 3], vertical_alignment="bottom")
        with ordering:
            order = st.selectbox(
                "Sort topics",
                ["Most publications", "Fewest publications", "Name A–Z", "Name Z–A", "Latest publication year"],
                key="topic_sort",
                on_change=st.session_state.update,
                args=({"browse_topic_id": None},),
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
                    "#146354", "#427879", "#8b659a", "#a65b29",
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
                    dark = st.context.theme.type == "dark"
                    chart_spec = {
                        "background": "transparent",
                        "config": {
                            "view": {"stroke": None},
                            "axis": {
                                "gridColor": "#354e43" if dark else "#e0ebe5",
                                "labelColor": "#c1c9d4" if dark else "#53665e",
                                "domainColor": "#5b7869" if dark else "#d8e6df",
                                "tickColor": "#5b7869" if dark else "#d8e6df",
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
                            "color": {"value": "#91c6b5" if dark else "#146354"},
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
                            f'<a class="home-author" href="{href}" target="_self">'
                            f'<span class="home-author-avatar">{escape("".join(part[0] for part in name.split()[:2] if part).upper())}</span>'
                            f'<span><strong>{escape(name)}</strong><small>{detail}</small></span><span class="home-author-arrow">↗</span></a>' ,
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
        topic_articles = list(matching.values())
        results, authorship_source = rank_experts_with_authorship(sources, topic_articles)
        search_source = "topic catalogue"
    else:
        results, search_source, authorship_source, topic_articles = search_profile_matches(sources, query)
except (OSError, ValueError, KeyError):
    st.error("Unable to read the database exports from data/load.")
    st.stop()

summary, reset = st.columns([4, 1], vertical_alignment="center")
with summary:
    if results:
        st.caption(f"{len(results)} researchers found for “{query}” · Source: {search_source}")
    else:
        st.caption(f"Source: {search_source}")
with reset:
    st.button("Explore topics", on_click=submit_search, args=("",), width="stretch")
if not results:
    st.info("No USI researchers found for this topic. To look up a person by name, use Researcher Profile.")
    st.stop()

results_by_id = {
    researcher_id: (profile, articles)
    for researcher_id, profile, articles in results
}

labels = {
    researcher_id: ((profile or {}).get("full_name") or researcher_id)
    for researcher_id, (profile, _) in results_by_id.items()
}
signature = sha256(repr((query, st.session_state.get("submitted_topic_id"), st.session_state.get("expert_search_revision", 0), list(labels.items()))).encode()).hexdigest()
selection_key = f"expert_result_{signature}"
view_key = f"expert_workspace_{signature}"
selected_id = st.session_state.get(selection_key)
if selected_id not in results_by_id:
    selected_id = None
    st.session_state[selection_key] = None
    st.session_state[view_key] = "01 Results"

view = st.session_state.get(view_key, "01 Results")
if view != "01 Results":
    with st.container(key="workspace_navigation", horizontal=True):
        st.button("← Back to results", on_click=st.session_state.update,
                  args=({view_key: "01 Results"},), key=f"{view_key}_back")
        if view == "03 Co-authors":
            st.button("← Back to researcher", on_click=st.session_state.update,
                      args=({view_key: "02 Profile"},), key=f"{view_key}_back_profile")

if view == "01 Results":
    with st.container(key="expert_index", border=True):
        st.markdown(
            f'<div class="compass-eyebrow">Topic results <span>· {escape(search_source)} + '
            f'{escape(authorship_source or "Authorship export")}</span></div>', unsafe_allow_html=True,
        )
        heading, technical = st.columns([3, 1], vertical_alignment="center")
        with heading:
            st.subheader("Matching experts")
        with technical:
            if st.button("Behind the results ↗", key=f"topic_technical_{signature}", width="stretch"):
                show_technical_details(None, topic_articles, query=query, search_source=search_source,
                                       authorship_source=authorship_source)
        st.caption(f"“{query}” · {len(results)} researchers")
        st.caption("Select a researcher to open their profile and explore their publications.")
        result_area = st.container()
        with result_area:
            columns = st.columns(2)
            for position, (researcher_id, name) in enumerate(labels.items()):
                count = len(results_by_id[researcher_id][1])
                initials = "".join(part[0] for part in name.split()[:2] if part).upper()
                card_key = f"expert_card_{sha256(researcher_id.encode()).hexdigest()[:16]}"
                with columns[position % len(columns)], st.container(key=card_key):
                    st.markdown(
                        f'<style>.st-key-{card_key} button::before{{content:{json.dumps(initials)};}}</style>',
                        unsafe_allow_html=True,
                    )
                    safe_name = name.replace("\\", "\\\\").replace("*", "\\*").replace("_", "\\_")
                    st.button(
                        f"**{safe_name}**  \n{count} matching publication{'s' if count != 1 else ''}",
                        key=f"expert_quick_{signature}_{researcher_id}",
                        type="secondary",
                        width="stretch", on_click=st.session_state.update,
                        args=({selection_key: researcher_id, view_key: "02 Profile", "expert_publication_limit": 10},),
                    )

    st.stop()

with st.container():
    with st.container(key="expert_detail", border=True):
        profile, articles = results_by_id[selected_id]
        name = labels[selected_id]
        initials = "".join(part[0] for part in name.split()[:2] if part).upper()
        affiliations = " · ".join((profile or {}).get("affiliations") or [])
        mongo_source = "MongoDB" if load_mongo_catalogue() is not None else "local exports"
        st.markdown(
            f'<div class="compass-eyebrow">Researcher profile <span>· {mongo_source}</span></div>'
            f'<div class="workspace-identity"><span class="workspace-avatar">{escape(initials)}</span>'
            f'<div><h2>{escape(name)}</h2>{f"<p>{escape(affiliations)}</p>" if affiliations else ""}</div></div>',
            unsafe_allow_html=True,
        )
        is_usi = bool(profile and profile.get("is_usi"))
        if is_usi:
            catalogue = load_profile_articles()
            profile_articles = sorted(
                (catalogue[article_id] for article_id in dict.fromkeys(profile.get("article_ids") or []) if article_id in catalogue),
                key=lambda article: (-(article.get("year") or 0), article["title"].casefold()),
            )
        if is_usi:
            st.caption(f"{len(profile_articles):,} publications in the catalogue")
            if profile.get("role"):
                st.markdown(f"**{profile['role']}**")
            with st.container(key="workspace_actions", horizontal=True):
                st.button("Open full researcher profile ↗", key=f"open_profile_{selected_id}",
                          on_click=open_profile, args=(selected_id,), type="primary")
                if view == "02 Profile":
                    st.button("Explore co-authors →", key=f"workspace_coauthors_{selected_id}",
                              on_click=st.session_state.update, args=({view_key: "03 Co-authors"},))
            st.caption("The full profile includes biography, all publications, related articles and the interactive collaboration network.")
        else:
            st.caption("No USI profile is available for this researcher.")

        if view == "03 Co-authors":
            if is_usi:
                coauthors, coauthor_source = profile_coauthors(sources, selected_id)
                with st.container(key="expert_collaborators"):
                    st.subheader("Top co-authors")
                    st.caption(f"Ranked by shared publications · Source: {coauthor_source}")
                    if not coauthors:
                        st.info("No identified co-authors in the current dataset.")
                    for coauthor_id, count in coauthors[:5]:
                        author = sources.researcher_profile(coauthor_id) or {}
                        coauthor_name = author.get("full_name") or coauthor_id
                        coauthor_initials = "".join(part[0] for part in coauthor_name.split()[:2] if part).upper()
                        st.markdown(
                            f'<div class="workspace-coauthor-row"><span class="workspace-avatar">{escape(coauthor_initials)}</span>'
                            f'<strong>{escape(coauthor_name)}</strong><span>{count} shared</span></div>',
                            unsafe_allow_html=True,
                        )
                    if len(coauthors) > 5:
                        st.caption("Open the full researcher profile for the complete collaboration explorer.")
        elif view == "02 Profile":
            with st.container(key="expert_publications"):
                st.markdown(
                    f'<div class="workspace-matches"><strong>Matching publications</strong>'
                    f'<span>{len(articles)} match{"es" if len(articles) != 1 else ""}</span></div>',
                    unsafe_allow_html=True,
                )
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
