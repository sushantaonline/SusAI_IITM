from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
STAGE09_PATH = ROOT / "scripts" / "09_retrieval_baseline.py"
MANIFEST_PATH = ROOT / "processing_manifest.json"
QUESTIONS_PATH = ROOT / "data" / "evaluation" / "sample_questions.json"
REPORT_DIR = ROOT / "data" / "evaluation" / "retrieval"
FINAL_BENCHMARK_PATTERN = "Final_stage09_hybrid_rrf_*.json"
METRICS_IMAGE_PATH = ROOT / "docs" / "metrics" / "NimbusDesk_Stage09_Benchmark_Metrics.png"
SCORECARD_IMAGE_PATH = ROOT / "docs" / "metrics" / "NimbusDesk_Stage09_Question_Level_Scorecard.png"
FAMILY_IMAGE_PATH = ROOT / "docs" / "metrics" / "NimbusDesk_Stage09_Source_Family_Recall.png"
DFD_IMAGE_PATH = ROOT / "docs" / "architecture" / "data_flow.png"
FULL_ARCH_IMAGE_PATH = ROOT / "docs" / "architecture" / "full_rag_architecture_transparent.png"
FULL_ARCH_SOURCE_PATH = ROOT / "docs" / "architecture" / "create_full_architecture.py"
CFD_IMAGE_PATH = ROOT / "docs" / "architecture" / "control_flow.png"
DFD_SOURCE_PATH = ROOT / "docs" / "architecture" / "data_flow.dot"
CFD_SOURCE_PATH = ROOT / "docs" / "architecture" / "control_flow.dot"
PG_SCHEMA = "nimbusdesk"
COLLECTION = "nimbusdesk_chunks"

st.set_page_config(
    page_title="NimbusDesk | Advanced RAG Control Room",
    page_icon="🧭",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
    :root {
      color-scheme: dark;
      --bg: #080d18;
      --bg-soft: #0b1322;
      --sidebar: #090f1c;
      --panel: #101a2b;
      --panel-raised: #142139;
      --panel-hover: #192945;
      --line: #263751;
      --text: #edf3ff;
      --muted: #a7b6cc;
      --subtle: #8192ad;
      --blue: #7ea6ff;
      --cyan: #5bd5e8;
      --green: #4ed5a4;
      --amber: #f4c46b;
      --red: #ff8585;
    }

    html, body, [class*="css"] { color-scheme: dark; }
    .stApp {
      color: var(--text) !important;
      background:
        radial-gradient(ellipse at 85% -10%, rgba(54, 91, 160, .20), transparent 38%),
        radial-gradient(ellipse at 10% 15%, rgba(30, 91, 117, .12), transparent 32%),
        linear-gradient(180deg, #080d18 0%, #0a1220 55%, #080d18 100%) !important;
    }
    [data-testid="stAppViewContainer"], [data-testid="stMain"],
    [data-testid="stMainBlockContainer"], section.main {
      background: transparent !important;
      color: var(--text) !important;
    }
    [data-testid="stHeader"] {
      background: rgba(8, 13, 24, .96) !important;
      border-bottom: 1px solid rgba(75, 101, 142, .25);
    }
    [data-testid="stToolbar"] { right: 1rem; }
    .block-container {
      padding-top: 1.35rem;
      padding-bottom: 3rem;
      max-width: 1540px;
    }

    /* Global text contrast */
    .stApp, .stApp p, .stApp li, .stApp label, .stApp span,
    .stApp small, .stApp strong, .stApp em,
    [data-testid="stMarkdownContainer"],
    [data-testid="stMarkdownContainer"] p,
    [data-testid="stMarkdownContainer"] li,
    [data-testid="stMarkdownContainer"] span,
    [data-testid="stWidgetLabel"] p,
    [data-testid="stCaptionContainer"] {
      color: var(--text);
    }
    h1, h2, h3, h4, h5, h6,
    [data-testid="stMarkdownContainer"] h1,
    [data-testid="stMarkdownContainer"] h2,
    [data-testid="stMarkdownContainer"] h3,
    [data-testid="stMarkdownContainer"] h4 {
      color: #f4f7ff !important;
      letter-spacing: -.018em;
    }
    .stCaption, [data-testid="stCaptionContainer"],
    [data-testid="stCaptionContainer"] p { color: var(--muted) !important; }
    a, a:visited { color: #8db8ff !important; }
    hr { border-color: var(--line) !important; }

    /* Sidebar */
    [data-testid="stSidebar"] {
      background: linear-gradient(180deg, #0b1423 0%, #080f1b 100%) !important;
      border-right: 1px solid #25344c;
    }
    [data-testid="stSidebar"] > div:first-child { background: transparent !important; }
    [data-testid="stSidebar"] * { color: #e6eefc !important; }
    [data-testid="stSidebar"] [data-testid="stCaptionContainer"] * { color: #9bacc4 !important; }
    [data-testid="stSidebar"] hr { border-color: #293952 !important; }

    /* Compact full-width dashboard header */
.hero {
    padding: .60rem 1.15rem; border-radius: 16px; color: #f7faff !important; 
    background: linear-gradient(112deg, #101d35 0%, #18345d 58%, #263e72 100% );    
    border: 1px solid rgba(126, 166, 255, .32); box-shadow: 0 10px 28px rgba(0, 0, 0, .28); margin-bottom: .40rem;
}

.hero * { color: #f7faff !important; }

.hero-kicker { font-size: .64rem; letter-spacing: .14em; text-transform: uppercase; opacity: .82; font-weight: 800; }

.hero-title { font-size: 1.48rem; font-weight: 850; letter-spacing: -.035em; margin: .12rem 0 .20rem; line-height: 1.15;}

.hero-sub { color: #c7d7f2 !important; font-size: .84rem; line-height: 1.2; }

.metric-card {
    background: linear-gradient(145deg, #14223a 0%, #101a2b 100%); border: 1px solid #2a3e5e; border-radius: 13px;
    padding: .42rem .68rem; box-shadow: 0 5px 16px rgba(0, 0, 0, .20); min-height: 76px;
}

.metric-label { color: #a9bddc !important; font-size: .68rem; font-weight: 750; text-transform: uppercase; letter-spacing: .065em; }

.metric-value { color: #f3f7ff !important; font-size: 1.45rem; font-weight: 850; line-height: 1.15; margin-top: .18rem; }

.metric-help { color: #93a8c7 !important; font-size: .70rem; margin-top: .10rem; line-height: 1.15;}
    
    .section-kicker { color: #8eb8e8 !important; font-size: .72rem; font-weight: 800; letter-spacing: .13em; text-transform: uppercase; }
    .source-chip {
      display: inline-block; border: 1px solid #405777; background: #172943;
      border-radius: 30px; padding: .18rem .55rem; color: #d7e7ff !important;
      font-size: .72rem; margin-right: .25rem;
    }
    .evidence { border: 1px solid #2c405f; border-radius: 14px; background: #101b2d; padding: 1rem 1.05rem; margin: .45rem 0; }
    .evidence-title { font-weight: 780; color: #f0f5ff !important; }
    .evidence-meta { color: #a5b6d0 !important; font-size: .78rem; margin: .2rem 0 .5rem; }
    .small-note { color: #a0b1ca !important; font-size: .82rem; }

    /* Tabs */
    div[data-testid="stTabs"] [data-baseweb="tab-list"] {
      gap: .35rem; background: #0e192a; padding: .38rem .42rem;
      border: 1px solid #293c58; border-radius: 12px;
    }
    div[data-testid="stTabs"] button[role="tab"] {
      color: #b9c9e0 !important; border-radius: 8px; font-weight: 750;
      background: transparent !important; padding: .55rem .9rem;
    }
    div[data-testid="stTabs"] button[role="tab"] p { color: inherit !important; }
    div[data-testid="stTabs"] button[role="tab"][aria-selected="true"] {
      background: #20385d !important; color: #ffffff !important;
      box-shadow: inset 0 0 0 1px #4a6b9c;
    }
    div[data-testid="stTabs"] [data-baseweb="tab-highlight"] { background: #75a5ff !important; }
    div[data-testid="stTabs"] [data-baseweb="tab-border"] { background: #2b3e5b !important; }

    /* Inputs and select widgets */
    [data-testid="stTextInput"] input,
    [data-testid="stTextArea"] textarea,
    [data-testid="stNumberInput"] input,
    [data-baseweb="input"] input,
    [data-baseweb="textarea"] textarea {
      color: #f0f5ff !important; background: #0d1727 !important;
      border: 1px solid #354b6b !important; border-radius: 9px !important;
      caret-color: #8eb8ff !important;
    }
    [data-testid="stTextInput"] input::placeholder,
    [data-testid="stTextArea"] textarea::placeholder { color: #8296b4 !important; }
    [data-baseweb="select"] > div {
      background: #0d1727 !important; color: #edf3ff !important;
      border-color: #354b6b !important; border-radius: 9px !important;
    }
    [data-baseweb="select"] *, [role="listbox"] *, [role="option"] {
      color: #edf3ff !important;
    }
    [role="listbox"], [data-baseweb="popover"] > div {
      background: #142139 !important; border: 1px solid #354b6b !important;
    }
    [role="option"]:hover { background: #263d60 !important; }
    [data-testid="stCheckbox"] label, [data-testid="stRadio"] label { color: #e4edfc !important; }

    /* Buttons */
    .stButton > button, .stDownloadButton > button {
      color: #edf4ff !important; background: #172944 !important;
      border: 1px solid #49658d !important; border-radius: 10px !important;
      font-weight: 750 !important; transition: all .15s ease;
    }
    .stButton > button:hover, .stDownloadButton > button:hover {
      color: #ffffff !important; background: #23416d !important;
      border-color: #7da8ed !important;
    }
    .stButton > button[kind="primary"], .stButton > button[data-testid="baseButton-primary"] {
      background: linear-gradient(110deg, #28549a, #386bb9) !important;
      border-color: #6795d6 !important; color: white !important;
    }
    button:disabled { opacity: .48 !important; }

    /* Expanders, alerts, code and dataframes */
    [data-testid="stExpander"] {
      background: #101a2b !important; border: 1px solid #293c58 !important;
      border-radius: 12px !important;
    }
    [data-testid="stExpander"] summary,
    [data-testid="stExpander"] summary p { color: #e8f0ff !important; }
    [data-testid="stAlert"] {
      background: #14243a !important; border: 1px solid #365276 !important;
      color: #e8f1ff !important; border-radius: 10px !important;
    }
    [data-testid="stAlert"] * { color: #e8f1ff !important; }
    [data-testid="stDataFrame"], [data-testid="stTable"] {
      background: #101a2b !important; border: 1px solid #2b3e5b !important;
      border-radius: 10px !important;
    }
    [data-testid="stMetric"] {
      background: #111e31; border: 1px solid #2d4262;
      border-radius: 12px; padding: .75rem .9rem;
    }
    [data-testid="stMetricLabel"] *, [data-testid="stMetricValue"] *,
    [data-testid="stMetricDelta"] * { color: #edf3ff !important; }
    pre, code, [data-testid="stCode"] {
      color: #dceaff !important; background: #0a1322 !important;
      border: 1px solid #2a3e5b !important; border-radius: 9px;
    }
    [data-testid="stProgressBar"] > div > div { background: #6f9fff !important; }
    [data-testid="stStatusWidget"] { background: #101a2b !important; }

    @media (max-width: 900px) {
      .block-container { padding-left: 1rem; padding-right: 1rem; }
      .hero-title { font-size: 1.65rem; }
      div[data-testid="stTabs"] [data-baseweb="tab-list"] { flex-wrap: wrap; }
    }
    </style>
    """,
    unsafe_allow_html=True,
)


def metric_card(label: str, value: str, help_text: str = "") -> None:
    st.markdown(
        f'<div class="metric-card"><div class="metric-label">{label}</div>'
        f'<div class="metric-value">{value}</div><div class="metric-help">{help_text}</div></div>',
        unsafe_allow_html=True,
    )


def load_project_env() -> dict[str, Any]:
    load_dotenv(ROOT / ".env", override=False)
    if not MANIFEST_PATH.exists():
        return {}
    try:
        return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def import_stage09():
    if not STAGE09_PATH.exists():
        raise FileNotFoundError(f"Stage 09 script not found: {STAGE09_PATH}")
    sys.path.insert(0, str(ROOT / "src"))
    spec = importlib.util.spec_from_file_location("nimbusdesk_stage09_runtime", STAGE09_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("Could not load the Stage 09 retrieval module.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def get_pg_status() -> dict[str, Any]:
    stage = import_stage09()
    stage.load_env()
    manifest = stage.load_json(MANIFEST_PATH)
    from sqlalchemy import MetaData, create_engine, inspect, select, func, Table

    url = stage.pg_url(manifest)
    engine = create_engine(url, pool_pre_ping=True, connect_args={"connect_timeout": 4})
    try:
        with engine.connect() as connection:
            version = str(connection.exec_driver_sql("SELECT version()").scalar_one())
        inspector = inspect(engine)
        tables = inspector.get_table_names(schema=PG_SCHEMA)
        counts: dict[str, int] = {}
        metadata = MetaData(schema=PG_SCHEMA)
        for table_name in tables:
            table = Table(table_name, metadata, schema=PG_SCHEMA, autoload_with=engine)
            with engine.connect() as connection:
                counts[table_name] = int(connection.execute(select(func.count()).select_from(table)).scalar_one())
        return {
            "connected": True,
            "version": version,
            "schema": PG_SCHEMA,
            "tables": tables,
            "row_counts": counts,
            "host": os.getenv("NIMBUS_PG_HOST", "127.0.0.1"),
            "port": int(os.getenv("NIMBUS_PG_PORT", "5433")),
            "database": os.getenv("NIMBUS_PG_DB", "(configured)"),
        }
    finally:
        engine.dispose()


def get_qdrant_status() -> tuple[dict[str, Any], Any]:
    stage = import_stage09()
    stage.load_env()
    manifest = stage.load_json(MANIFEST_PATH)
    client = stage.qdrant_client(manifest)
    from qdrant_client import models

    info = client.get_collection(COLLECTION)
    count = client.count(collection_name=COLLECTION, exact=True).count
    vectors_cfg = info.config.params.vectors
    dense_cfg = vectors_cfg.get("dense") if isinstance(vectors_cfg, dict) else vectors_cfg
    sparse_cfg = getattr(info.config.params, "sparse_vectors", None) or {}
    sparse_names = list(sparse_cfg.keys()) if isinstance(sparse_cfg, dict) else []
    url = os.getenv("NIMBUS_QDRANT_URL") or os.getenv("QDRANT_URL") or manifest.get("qdrant", {}).get("url", "http://127.0.0.1:6335")
    parsed = urlparse(url)
    status = {
        "connected": True,
        "collection": COLLECTION,
        "points": int(count),
        "dense_size": int(getattr(dense_cfg, "size", 0) or 0),
        "dense_distance": str(getattr(dense_cfg, "distance", "")).split(".")[-1],
        "sparse_names": sparse_names,
        "sparse_modifiers": {
            name: str(getattr(cfg, "modifier", "")).split(".")[-1]
            for name, cfg in sparse_cfg.items()
        } if isinstance(sparse_cfg, dict) else {},
        "payload_indexes": sorted(list((getattr(info, "payload_schema", {}) or {}).keys())),
        "url": f"{parsed.scheme}://{parsed.hostname}:{parsed.port or (443 if parsed.scheme == 'https' else 6333)}",
        "status": str(getattr(info, "status", "unknown")),
    }
    return status, client


def latest_report() -> tuple[dict[str, Any] | None, Path | None]:
    """Load only the archived full 50-question benchmark; never run it or use a single-test report."""
    if not REPORT_DIR.exists():
        return None, None

    final_paths = sorted(
        REPORT_DIR.glob(FINAL_BENCHMARK_PATTERN),
        key=lambda item: item.stat().st_mtime,
        reverse=True,
    )
    for path in final_paths:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            questions = payload.get("questions", []) if isinstance(payload, dict) else []
            summary = payload.get("summary", {}) if isinstance(payload, dict) else {}
            # Reject partial or single-question reports so the Evaluation tab always
            # reflects the completed benchmark and cannot be overwritten by diagnostics.
            if (
                len(questions) == 50
                and int(summary.get("question_count", 0)) == 50
                and int(summary.get("evidence_total", 0)) == 86
            ):
                return payload, path
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            continue
    return None, None


def get_questions() -> list[dict[str, Any]]:
    if not QUESTIONS_PATH.exists():
        return []
    payload = json.loads(QUESTIONS_PATH.read_text(encoding="utf-8"))
    return payload.get("questions", []) if isinstance(payload, dict) else []


def run_command(command: list[str], expected_questions: int | None = None) -> tuple[int, list[str]]:
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    output_lines: list[str] = []
    progress = st.progress(0.0)
    status = st.empty()
    process = subprocess.Popen(
        command,
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    current = 0
    assert process.stdout is not None
    for line in process.stdout:
        clean = line.rstrip()
        output_lines.append(clean)
        match = re.search(r"\bQ(\d{2})\s+\|", clean)
        if match:
            current += 1
            if expected_questions:
                progress.progress(min(current / expected_questions, 1.0))
                status.info(f"Benchmark progress: {current}/{expected_questions} questions")
        elif clean:
            status.caption(clean[-180:])
    return_code = process.wait()
    progress.progress(1.0 if return_code == 0 else min(current / max(expected_questions or 1, 1), 1.0))
    if return_code == 0:
        status.success("Execution completed.")
    else:
        status.error(f"Process exited with status {return_code}.")
    return return_code, output_lines


@st.cache_resource(show_spinner=False)
def get_query_runtime():
    """Load and cache the existing Stage 09 retrieval runtime for interactive queries."""
    stage = import_stage09()
    stage.load_env()
    manifest = stage.load_json(MANIFEST_PATH)
    from sentence_transformers import CrossEncoder, SentenceTransformer
    from fastembed import SparseTextEmbedding
    from sqlalchemy import MetaData, create_engine

    dense = SentenceTransformer(stage.DENSE_MODEL_NAME, device="cpu")
    sparse = SparseTextEmbedding(model_name=stage.SPARSE_MODEL_NAME)
    reranker = CrossEncoder(stage.RERANKER_NAME, device="cpu")
    reranker.max_length = stage.RERANK_MAX_LENGTH
    client = stage.qdrant_client(manifest)
    engine = create_engine(stage.pg_url(manifest), pool_pre_ping=True, connect_args={"connect_timeout": 4})
    metadata = MetaData(schema=stage.PG_SCHEMA)
    metadata.reflect(bind=engine, schema=stage.PG_SCHEMA, only=["parents"])
    parent_table = metadata.tables.get(f"{stage.PG_SCHEMA}.parents")
    return stage, dense, sparse, reranker, client, engine, parent_table


def run_live_query(question: str, context: dict[str, Any]) -> list[dict[str, Any]]:
    stage, dense, sparse, reranker, client, engine, parent_table = get_query_runtime()
    runs = stage.run_query(question, context, None, dense, sparse, reranker, client, engine, parent_table)
    return [hit for run in runs for hit in run.get("hits", [])]


def safe_value(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, (list, tuple)):
        return [safe_value(item) for item in value[:20]]
    if isinstance(value, dict):
        return {str(k): safe_value(v) for k, v in list(value.items())[:30] if not re.search(r"password|secret|token|credential", str(k), re.I)}
    return str(value)


def build_snapshot() -> dict[str, Any]:
    snapshot: dict[str, Any] = {
        "captured_at_utc": datetime.now(timezone.utc).isoformat(),
        "project": "NimbusDesk Advanced RAG",
        "collection": COLLECTION,
        "postgresql": {"connected": False},
        "qdrant": {"connected": False},
        "note": "Read-only live connection snapshot; credentials are deliberately excluded.",
    }
    try:
        snapshot["postgresql"] = get_pg_status()
    except Exception as exc:
        snapshot["postgresql"] = {"connected": False, "error": str(exc)}
    try:
        qstatus, client = get_qdrant_status()
        snapshot["qdrant"] = qstatus
        client.close()
    except Exception as exc:
        snapshot["qdrant"] = {"connected": False, "error": str(exc)}
    return snapshot


# Compact header: hero + KPI cards occupy approximately 60% of the main canvas.
# The tabs and all working content below remain full width.
#_header_col, _header_space = st.columns([0.60, 0.40], gap="small")
_header_col = st.container()
with _header_col:
    st.markdown(
        """
        <div class="hero">
          <div class="hero-kicker">Advanced Retrieval-Augmented Generation · Engineering Console</div>
          <div class="hero-title">NimbusDesk Control Room</div>
          <div class="hero-sub">Hybrid retrieval · metadata prefilters · Qdrant RRF · parent context · BGE reranking · live storage evidence</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

manifest = load_project_env()
with st.sidebar:
    st.markdown("### Project workspace")
    st.caption("NimbusDesk · Local WSL environment")
    st.markdown("**Runtime**  \nPython: current virtual environment  \nPostgreSQL: Nimbus-only port 5433  \nQdrant: port 6335")
    st.divider()
    st.markdown("**Retrieval stack**")
    st.markdown("- MiniLM · 384-D dense\n- FastEmbed · BM25\n- Qdrant · RRF fusion\n- BGE Cross-Encoder\n- PostgreSQL parent context")
    st.divider()
    st.caption("The dashboard connects read-only to storage. Retrieval runs use the existing Stage 09 engine.")

# Lightweight status cards
pg_status: dict[str, Any] | None = None
qd_status: dict[str, Any] | None = None
status_errors: list[str] = []
with st.spinner("Checking PostgreSQL and Qdrant connections..."):
    try:
        pg_status = get_pg_status()
    except Exception as exc:
        status_errors.append(f"PostgreSQL: {exc}")
    try:
        qd_status, qclient = get_qdrant_status()
        qclient.close()
    except Exception as exc:
        status_errors.append(f"Qdrant: {exc}")

with _header_col:
    c1, c2, c3, c4 = st.columns(4, gap="small")
    with c1:
        metric_card("Approved documents", "27", "3 quarantined sources excluded")
    with c2:
        metric_card("Parent sections", "319", "Logical sections across page boundaries")
    with c3:
        metric_card("Child chunks", "661", "Structure-aware retrieval passages")
    with c4:
        metric_card("Qdrant points", f"{qd_status['points']:,}" if qd_status else "Unavailable", "Live exact count" if qd_status else "Connection not established")

if status_errors:
    with st.expander("Connection diagnostics", expanded=True):
        for message in status_errors:
            st.error(message)

# Main tabs
tabs = st.tabs(["Overview", "Ask & Retrieve", "Evaluation", "PostgreSQL", "Qdrant", "Architecture"])

with tabs[0]:
    left, right = st.columns([1.25, 1])
    with left:
        st.markdown('<div class="section-kicker">System health</div>', unsafe_allow_html=True)
        s1, s2 = st.columns(2)
        with s1:
            if pg_status:
                st.success("PostgreSQL connected")
                st.write(f"**Schema:** `{pg_status['schema']}`")
                st.write(f"**Tables:** {len(pg_status['tables'])}/9 discovered")
                st.caption(f"{pg_status['host']}:{pg_status['port']} · {pg_status['database']}")
            else:
                st.error("PostgreSQL unavailable")
        with s2:
            if qd_status:
                st.success("Qdrant connected")
                st.write(f"**Collection:** `{qd_status['collection']}`")
                st.write(f"**Dense:** {qd_status['dense_size']} dimensions · {qd_status['dense_distance']}")
                st.write(f"**Sparse:** {', '.join(qd_status['sparse_names']) or 'not detected'}")
            else:
                st.error("Qdrant unavailable")
    with right:
        st.markdown('<div class="section-kicker">Latest benchmark report</div>', unsafe_allow_html=True)
        report, report_path = latest_report()
        if report and report.get("summary"):
            summary = report["summary"]
            st.write(f"**Questions evaluated:** {summary.get('question_count', 0)}")
            st.write(f"**Fusion:** {summary.get('fusion', report.get('fusion', 'Qdrant RRF'))}")
            st.write(f"**Final parent-context Recall@5:** {summary.get('reranked_parent_context_recall_at_5', 0):.1%}")
            st.caption(f"Report: `{report_path.name}`")
        else:
            st.info("No saved Stage 09 JSON report found. Place the completed Final_stage09_hybrid_rrf_*.json file in data/evaluation/retrieval/.")
    st.divider()
    st.markdown("### Retrieval architecture at a glance")
    flow_cols = st.columns(6)
    flow = [
        ("01", "Metadata", "Source-family prefilter"),
        ("02", "Dense", "MiniLM vectors"),
        ("03", "Sparse", "BM25 vectors"),
        ("04", "Fusion", "Qdrant RRF"),
        ("05", "Rerank", "BGE Cross-Encoder"),
        ("06", "Evidence", "Final Top-5 + parent context"),
    ]
    for column, (num, title, detail) in zip(flow_cols, flow):
        with column:
            st.markdown(f"**{num} · {title}**")
            st.caption(detail)
    st.info("Current scope: evidence retrieval and ranking. An LLM answer-generation layer is not yet part of the Stage 09 pipeline; this console exposes retrieved evidence and source context rather than inventing generated answers.")

with tabs[1]:
    st.markdown("### Retrieval workbench")
    st.caption("Submit a question to the live Stage 09 Dense + BM25 + Qdrant RRF + BGE retrieval path.")
    question_text = st.text_area("Question", height=115, placeholder="Ask a question about access policy, SLA commitments, or product support procedures…")
    with st.expander("Optional metadata filters", expanded=True):
        f1, f2, f3 = st.columns(3)
        with f1:
            region = st.selectbox("Subscription region", ["(not set)", "APAC", "EMEA", "NA", "LATAM"])
            plan = st.selectbox("Subscription plan", ["(not set)", "Standard", "Premium", "Enterprise", "Trial"])
        with f2:
            product = st.text_input("Product", placeholder="SyncBridge")
            product_version = st.text_input("Product version", placeholder="v2.1")
        with f3:
            error_code = st.text_input("Error code", placeholder="E03")
            year = st.selectbox("Effective year", ["(not set)", 2025, 2026])
    context: dict[str, Any] = {}
    if region != "(not set)": context["region"] = region
    if plan != "(not set)": context["plan"] = plan
    if product.strip(): context["product"] = product.strip()
    if product_version.strip(): context["product_version"] = product_version.strip()
    if error_code.strip(): context["error_code"] = error_code.strip()
    if year != "(not set)": context["effective_year"] = int(year)

    if st.button("Run hybrid retrieval", type="primary", disabled=not question_text.strip()):
        try:
            with st.spinner("Loading retrieval models and running Dense + BM25 + RRF + reranking…"):
                hits = run_live_query(question_text.strip(), context)
            st.session_state["last_query"] = question_text.strip()
            st.session_state["last_hits"] = hits
            st.session_state["last_context"] = context
        except Exception as exc:
            st.error(f"Retrieval failed: {exc}")
    if st.session_state.get("last_hits") is not None:
        st.markdown("#### Ranked evidence")
        st.caption(f"Question: {st.session_state.get('last_query', '')}")
        for index, hit in enumerate(st.session_state["last_hits"], start=1):
            title = f"{index}. {hit.get('source_file')} · page {hit.get('page')} · {hit.get('section') or 'Section not labelled'}"
            with st.expander(title, expanded=(index == 1)):
                st.markdown(f"<span class='source-chip'>{hit.get('retrieval_branch', 'combined')}</span> <span class='source-chip'>RRF rank {hit.get('rrf_rank', '-')}</span> <span class='source-chip'>BGE rank {hit.get('branch_rerank_rank', '-')}</span>", unsafe_allow_html=True)
                st.write(f"**RRF score:** {hit.get('rrf_score', 0):.5f}  ·  **Reranker score:** {hit.get('rerank_score', 0):.5f}")
                st.markdown("**Retrieved child passage**")
                st.write(hit.get("original_text") or hit.get("search_text") or "(No text payload)")
                if hit.get("parent_text"):
                    st.markdown("**Logical parent context (PostgreSQL)**")
                    st.write(str(hit["parent_text"])[:3500])
                st.caption(f"Chunk: {hit.get('chunk_id')} · Parent: {hit.get('parent_id')} · Trust: {hit.get('trust_status')}")

with tabs[2]:
    st.markdown("### Evaluation & benchmark")
    report, report_path = latest_report()
    questions = get_questions()
    b1, b2 = st.columns([1, 2])
    with b1:
        st.metric("Reference questions", len(questions) if questions else 50)
        st.caption("The complete evaluation uses the bundled sample_questions.json dataset.")
        run_selected = st.selectbox("Single-question test", [item.get("id") for item in questions] or ["Q50"])
        st.info(
            "The completed 50-question benchmark is read from its saved JSON report. "
            "This dashboard does not rerun the full benchmark. Only the single-question "
            "diagnostic below executes Stage 09."
        )
        if st.button("Run selected question", type="primary"):
            code, logs = run_command(
                [sys.executable, str(STAGE09_PATH), "--question", str(run_selected)]
            )
            st.session_state["single_test_result"] = {
                "question": str(run_selected),
                "return_code": code,
                "logs": logs[-80:],
                "completed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            }
        single_result = st.session_state.get("single_test_result")
        if single_result:
            with st.expander(
                f"Single-question run · {single_result['question']} · "
                f"{'PASS' if single_result['return_code'] == 0 else 'CHECK LOG'}",
                expanded=single_result["return_code"] != 0,
            ):
                st.caption(f"Completed: {single_result['completed_at']}")
                st.code("\n".join(single_result.get("logs", [])) or "No log output")
    with b2:
        if report and report.get("summary"):
            summary = report["summary"]
            generated_local = report.get("generated_at_local", "timestamp not recorded")
            st.caption(f"Saved benchmark: {report_path.name if report_path else 'unknown'} · Generated: {generated_local}")
            st.caption("This is the archived full 50-question result. A single-question diagnostic does not replace it.")
            metric_cols = st.columns(4)
            metric_data = [
                ("Hybrid child Recall@pool", summary.get("hybrid_child_recall_at_pool")),
                ("Hybrid context Recall@pool", summary.get("hybrid_parent_context_recall_at_pool")),
                ("Final child Recall@5", summary.get("reranked_child_recall_at_5")),
                ("Final context Recall@5", summary.get("reranked_parent_context_recall_at_5")),
            ]
            for col, (label, value) in zip(metric_cols, metric_data):
                with col:
                    st.metric(label, f"{value:.1%}" if value is not None else "—")
            st.write(f"**Latency:** retrieval {summary.get('mean_retrieval_latency_ms', 0):,.0f} ms · reranking {summary.get('mean_rerank_latency_ms', 0):,.0f} ms · total {summary.get('mean_total_latency_ms', 0):,.0f} ms · P95 {summary.get('p95_total_latency_ms', 0):,.0f} ms")
            if METRICS_IMAGE_PATH.exists():
                st.image(str(METRICS_IMAGE_PATH), caption="Final Stage 09 benchmark metrics · calculated from the archived JSON report", use_container_width=True)
            hybrid_hits = int(summary.get("hybrid_parent_context_evidence_hits", 0) or 0)
            final_hits = int(summary.get("reranked_parent_context_evidence_hits", 0) or 0)
            evidence_total = int(summary.get("evidence_total", 0) or 0)
            with st.expander("Interpretation and learning from the benchmark", expanded=True):
                gap = hybrid_hits - final_hits
                gap_pp = 100 * (float(summary.get("hybrid_parent_context_recall_at_pool", 0) or 0) - float(summary.get("reranked_parent_context_recall_at_5", 0) or 0))
                st.write(
                    f"Hybrid candidate retrieval exposed **{hybrid_hits}/{evidence_total}** expected references "
                    f"({100*hybrid_hits/evidence_total:.2f}%) when parent context is included. The final Top-5 "
                    f"retained **{final_hits}/{evidence_total}** ({100*final_hits/evidence_total:.2f}%). "
                    f"That is a candidate-to-final difference of **{gap} references / {gap_pp:.2f} percentage points**."
                )
                st.write(
                    "This is evidence recall, not answer-generation accuracy. The gap shows that finding a "
                    "relevant candidate and promoting it into a five-item final result are distinct tasks."
                )
            if FAMILY_IMAGE_PATH.exists():
                with st.expander("Compare evidence recall by source family", expanded=False):
                    st.image(str(FAMILY_IMAGE_PATH), caption="Parent-context recall by source family; derived from the 86 annotated references", use_container_width=True)
            if SCORECARD_IMAGE_PATH.exists():
                with st.expander("Open complete 50-question scorecard"):
                    st.image(str(SCORECARD_IMAGE_PATH), caption="Question-by-question evidence coverage and latency", use_container_width=True)
            # Aggregate per-source-family coverage from the archived annotations.
            family_groups: dict[str, list[dict[str, Any]]] = {}
            for question in report.get("questions", []):
                for evidence in question.get("evidence_checks", []):
                    source_path = str(evidence.get("source_file") or "unknown")
                    family = source_path.replace("\\", "/").split("/")[0]
                    family_groups.setdefault(family, []).append(evidence)
            family_labels = {
                "access_policies": "Access policies",
                "service_agreements": "Service agreements / SLA",
                "support_guides": "Product support guides",
                "internal_memos": "Internal memos",
            }
            family_rows = []
            for family, evidence_items in sorted(family_groups.items(), key=lambda item: len(item[1]), reverse=True):
                total = len(evidence_items)
                hybrid = sum(bool(item.get("hybrid_parent_context_recall_at_pool")) for item in evidence_items)
                final = sum(bool(item.get("reranked_parent_context_recall_at_5")) for item in evidence_items)
                family_rows.append({
                    "Source family": family_labels.get(family, family),
                    "References": total,
                    "Hybrid parent context": f"{hybrid}/{total} ({100*hybrid/total:.1f}%)",
                    "Final Top-5 parent context": f"{final}/{total} ({100*final/total:.1f}%)",
                })
            st.markdown("#### Recall by source family")
            st.dataframe(pd.DataFrame(family_rows), use_container_width=True, hide_index=True)
            question_rows = []
            for q in report.get("questions", []):
                checks = q.get("evidence_checks", [])
                n = len(checks)
                question_rows.append({
                    "Question": q.get("id"),
                    "Hybrid child": f"{sum(bool(x.get('hybrid_child_recall_at_pool')) for x in checks)}/{n}",
                    "Hybrid context": f"{sum(bool(x.get('hybrid_parent_context_recall_at_pool')) for x in checks)}/{n}",
                    "Final child": f"{sum(bool(x.get('reranked_child_recall_at_5')) for x in checks)}/{n}",
                    "Final context": f"{sum(bool(x.get('reranked_parent_context_recall_at_5')) for x in checks)}/{n}",
                    "Total ms": q.get("total_latency_ms"),
                })
            st.dataframe(pd.DataFrame(question_rows), use_container_width=True, hide_index=True)
            st.download_button("Download latest evaluation JSON", data=json.dumps(report, ensure_ascii=False, indent=2), file_name=report_path.name if report_path else "stage09_report.json", mime="application/json")
        else:
            st.warning(
                "The completed 50-question benchmark JSON was not found. Copy the archived "
                "Final_stage09_hybrid_rrf_*.json report into data/evaluation/retrieval/. "
                "Single-question diagnostic reports are deliberately ignored here."
            )

with tabs[3]:
    st.markdown("### PostgreSQL · canonical relational store")
    if pg_status:
        st.success("Live read-only connection verified")
        st.caption(pg_status["version"])
        st.write(f"Host `{pg_status['host']}` · Port `{pg_status['port']}` · Database `{pg_status['database']}` · Schema `{PG_SCHEMA}`")
        counts_df = pd.DataFrame([{"Table": name, "Rows": count} for name, count in pg_status["row_counts"].items()])
        st.dataframe(counts_df, use_container_width=True, hide_index=True)
        table_names = pg_status["tables"]
        if table_names:
            selected_table = st.selectbox("Inspect table (read-only)", table_names)
            try:
                from sqlalchemy import MetaData, Table, create_engine, select
                stage = import_stage09()
                stage.load_env()
                manifest_data = stage.load_json(MANIFEST_PATH)
                engine = create_engine(stage.pg_url(manifest_data), pool_pre_ping=True, connect_args={"connect_timeout": 4})
                try:
                    table_meta = MetaData(schema=PG_SCHEMA)
                    table = Table(selected_table, table_meta, schema=PG_SCHEMA, autoload_with=engine)
                    with engine.connect() as connection:
                        rows = connection.execute(select(table).limit(15)).mappings().all()
                    visible_rows = []
                    for row in rows:
                        visible_rows.append({key: safe_value(value) for key, value in row.items() if not re.search(r"password|secret|token|credential", key, re.I)})
                    st.dataframe(pd.DataFrame(visible_rows), use_container_width=True, hide_index=True)
                finally:
                    engine.dispose()
            except Exception as exc:
                st.warning(f"Could not display sample rows: {exc}")
    else:
        st.error("PostgreSQL is not reachable. Check .env, Docker service and port 5433.")

with tabs[4]:
    st.markdown("### Qdrant · hybrid vector index")
    if qd_status:
        st.success("Live Qdrant collection verified")
        q1, q2, q3, q4 = st.columns(4)
        with q1: st.metric("Points", f"{qd_status['points']:,}")
        with q2: st.metric("Dense dimensions", qd_status["dense_size"])
        with q3: st.metric("Distance", qd_status["dense_distance"])
        with q4: st.metric("Sparse vectors", len(qd_status["sparse_names"]))
        st.write(f"**Endpoint:** `{qd_status['url']}`  ·  **Collection:** `{qd_status['collection']}`  ·  **Status:** `{qd_status['status']}`")
        st.write(f"**Sparse names:** `{qd_status['sparse_names']}`  ·  **Modifiers:** `{qd_status['sparse_modifiers']}`")
        st.write("**Filterable payload indexes**")
        st.code(", ".join(qd_status["payload_indexes"]) or "No payload indexes reported")
        try:
            _, qclient = get_qdrant_status()
            points, _ = qclient.scroll(collection_name=COLLECTION, limit=5, with_payload=True, with_vectors=False)
            sample = []
            for point in points:
                payload = point.payload or {}
                sample.append({
                    "point_id": str(point.id),
                    "chunk_id": payload.get("chunk_id"),
                    "document_type": payload.get("document_type"),
                    "source_file": payload.get("source_file"),
                    "region": payload.get("region"),
                    "plan": payload.get("plan"),
                    "product": payload.get("product"),
                    "error_code": payload.get("error_code"),
                    "trust_status": payload.get("trust_status"),
                    "search_text_preview": str(payload.get("search_text") or "")[:360],
                })
            st.markdown("**Sample indexed payloads (not vector values)**")
            st.dataframe(pd.DataFrame(sample), use_container_width=True, hide_index=True)
            qclient.close()
        except Exception as exc:
            st.warning(f"Could not load Qdrant sample payloads: {exc}")
    else:
        st.error("Qdrant is not reachable. Check Docker service and port 6335.")

with tabs[5]:
    st.markdown("### Full RAG architecture")
    st.caption("End-to-end view of governed ingestion, PostgreSQL/Qdrant persistence, Dense + BM25 + RRF retrieval, parent expansion, reranking and evidence evaluation.")
    if FULL_ARCH_IMAGE_PATH.is_file():
        st.image(
            str(FULL_ARCH_IMAGE_PATH),
            caption="NimbusDesk Advanced RAG — transparent architecture diagram; bright 2 px connector lines",
            use_container_width=True,
        )
    else:
        st.error(f"Full architecture diagram not found: {FULL_ARCH_IMAGE_PATH}")

    if FULL_ARCH_SOURCE_PATH.is_file():
        with st.expander("Full architecture diagram source"):
            st.code(FULL_ARCH_SOURCE_PATH.read_text(encoding="utf-8"), language="python")
            st.download_button(
                "Download full architecture source",
                data=FULL_ARCH_SOURCE_PATH.read_bytes(),
                file_name="create_full_architecture.py",
                mime="text/x-python",
                key="download_full_arch_source",
            )

    st.divider()
    st.markdown("### Detailed flow diagrams")
    st.caption("Compact DFD and CFD views are displayed side by side below the end-to-end architecture.")
    dfd_col, cfd_col = st.columns(2, gap="large", vertical_alignment="top")

    with dfd_col:
        with st.container(border=True):
            st.markdown("#### Data Flow Diagram (DFD)")
            if DFD_IMAGE_PATH.is_file():
                st.image(
                    str(DFD_IMAGE_PATH),
                    caption="NimbusDesk — Data Flow",
                    width=420,
                )
            else:
                st.error(f"DFD image not found: {DFD_IMAGE_PATH}")
            if DFD_SOURCE_PATH.is_file():
                with st.expander("DFD Graphviz source"):
                    st.code(DFD_SOURCE_PATH.read_text(encoding="utf-8"), language="dot")
                    st.download_button(
                        "Download data_flow.dot",
                        data=DFD_SOURCE_PATH.read_bytes(),
                        file_name="data_flow.dot",
                        mime="text/vnd.graphviz",
                        key="download_dfd_dot",
                    )

    with cfd_col:
        with st.container(border=True):
            st.markdown("#### Control Flow Diagram (CFD)")
            if CFD_IMAGE_PATH.is_file():
                st.image(
                    str(CFD_IMAGE_PATH),
                    caption="NimbusDesk — Control Flow",
                    width=420,
                )
            else:
                st.error(f"CFD image not found: {CFD_IMAGE_PATH}")
            if CFD_SOURCE_PATH.is_file():
                with st.expander("CFD Graphviz source"):
                    st.code(CFD_SOURCE_PATH.read_text(encoding="utf-8"), language="dot")
                    st.download_button(
                        "Download control_flow.dot",
                        data=CFD_SOURCE_PATH.read_bytes(),
                        file_name="control_flow.dot",
                        mime="text/vnd.graphviz",
                        key="download_cfd_dot",
                    )

    st.caption("The complete architecture source is included with the project. The current implementation is evidence retrieval and ranking; it does not include LLM answer generation.")

st.divider()
st.caption("NimbusDesk Advanced RAG · Read-only storage inspection · Retrieval executions use the local Stage 09 implementation · Credentials are never displayed")

# Snapshot at page end
with st.expander("Export live infrastructure snapshot", expanded=False):
    st.write("Create a timestamped JSON proof of live PostgreSQL and Qdrant connectivity, table counts, vector schema and collection points. No credentials or source secrets are exported.")
    if st.button("Capture live snapshot"):
        snapshot = build_snapshot()
        st.session_state["infra_snapshot"] = snapshot
    snapshot = st.session_state.get("infra_snapshot")
    if snapshot:
        st.download_button(
            "Download infrastructure snapshot JSON",
            data=json.dumps(snapshot, ensure_ascii=False, indent=2),
            file_name=f"nimbusdesk_infrastructure_snapshot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json",
            mime="application/json",
        )
