from __future__ import annotations

from pathlib import Path
import html
import cairosvg

OUT = Path(__file__).resolve().parent
W, H = 2600, 1600

# Transparent canvas with dark, translucent node panels for use in the dark Streamlit UI.
BG = "none"
TEXT = "#F2F7FF"
MUTED = "#B9C9E2"
COLORS = {
    "cyan": "#39DDF5",
    "blue": "#70A9FF",
    "green": "#52E5B5",
    "gold": "#FFD166",
    "purple": "#C39BFF",
    "coral": "#FF9F91",
}

parts: list[str] = []
parts.append(f'''<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">
<defs>
  <marker id="arrow-cyan" markerWidth="10" markerHeight="10" refX="8" refY="5" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="{COLORS['cyan']}"/></marker>
  <marker id="arrow-blue" markerWidth="10" markerHeight="10" refX="8" refY="5" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="{COLORS['blue']}"/></marker>
  <marker id="arrow-green" markerWidth="10" markerHeight="10" refX="8" refY="5" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="{COLORS['green']}"/></marker>
  <marker id="arrow-gold" markerWidth="10" markerHeight="10" refX="8" refY="5" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="{COLORS['gold']}"/></marker>
  <marker id="arrow-purple" markerWidth="10" markerHeight="10" refX="8" refY="5" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="{COLORS['purple']}"/></marker>
  <marker id="arrow-coral" markerWidth="10" markerHeight="10" refX="8" refY="5" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="{COLORS['coral']}"/></marker>
  <style>
    .title {{ font: 800 30px 'DejaVu Sans', Arial, sans-serif; fill: {TEXT}; letter-spacing: 1.8px; }}
    .subtitle {{ font: 500 15px 'DejaVu Sans', Arial, sans-serif; fill: {MUTED}; }}
    .band {{ font: 800 18px 'DejaVu Sans', Arial, sans-serif; letter-spacing: 1.4px; }}
    .nodehead {{ font: 800 18px 'DejaVu Sans', Arial, sans-serif; fill: {TEXT}; }}
    .nodebody {{ font: 500 15px 'DejaVu Sans', Arial, sans-serif; fill: {MUTED}; }}
    .edge-label {{ font: 700 13px 'DejaVu Sans', Arial, sans-serif; }}
    .note {{ font: 600 14px 'DejaVu Sans', Arial, sans-serif; fill: {MUTED}; }}
  </style>
</defs>
<rect x="0" y="0" width="{W}" height="{H}" fill="none"/>
''')


def txt(x: float, y: float, text: str, cls: str, fill: str | None = None, anchor: str = "start") -> None:
    f = f' fill="{fill}"' if fill else ""
    parts.append(f'<text x="{x}" y="{y}" class="{cls}" text-anchor="{anchor}"{f}>{html.escape(text)}</text>')


def section_label(x: int, y: int, label: str, color: str, width: int) -> None:
    parts.append(f'<path d="M{x} {y+12} H{x+width}" stroke="{color}" stroke-width="2" opacity=".65"/>')
    txt(x, y, label, "band", color)


def node(x: int, y: int, w: int, h: int, title: str, lines: list[str], color: str, fill: str = "#0D192B", radius: int = 18) -> None:
    parts.append(
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{radius}" '
        f'fill="{fill}" fill-opacity=".92" stroke="{color}" stroke-width="2"/>'
    )
    # A short bright accent rule distinguishes the node without adding clutter.
    parts.append(f'<path d="M{x+18} {y+16} H{x+w-18}" stroke="{color}" stroke-width="2" opacity=".9"/>')
    txt(x + w/2, y + 49, title, "nodehead", anchor="middle")
    start_y = y + 82
    for i, line in enumerate(lines):
        txt(x + w/2, start_y + i*24, line, "nodebody", anchor="middle")


def edge(points: list[tuple[int, int]], color: str, marker: str, dashed: bool = False, label: str | None = None,
         label_pos: tuple[int, int] | None = None, width: float = 2.0) -> None:
    d = "M " + " L ".join(f"{x} {y}" for x, y in points)
    dash = ' stroke-dasharray="8 7"' if dashed else ""
    parts.append(
        f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}" '
        f'stroke-linecap="round" stroke-linejoin="round"{dash} marker-end="url(#{marker})"/>'
    )
    if label and label_pos:
        lx, ly = label_pos
        # Slightly opaque dark label chip maintains readability on the transparent canvas.
        label_w = max(100, len(label) * 8 + 24)
        parts.append(f'<rect x="{lx-label_w/2}" y="{ly-19}" width="{label_w}" height="25" rx="7" fill="#0B1422" fill-opacity=".92"/>')
        txt(lx, ly, label, "edge-label", color, "middle")


# Header
txt(W/2, 62, "NIMBUSDESK  |  ADVANCED RAG ARCHITECTURE", "title", anchor="middle")
txt(W/2, 94, "Governed ingestion  •  dual-store persistence  •  metadata-prefiltered hybrid retrieval  •  measured evidence ranking", "subtitle", anchor="middle")

# Band 01 — ingestion
section_label(65, 145, "01  INGESTION & GOVERNANCE", COLORS["cyan"], 2470)
node(65, 180, 390, 160, "SOURCE CORPUS", ["PDF  •  DOCX  •  TXT  •  Web/HTML", "30 source files"], COLORS["cyan"])
node(545, 180, 390, 160, "CORPUS PREFLIGHT", ["Manifest • trust status • quarantine", "27 approved  |  3 quarantined"], COLORS["green"])
node(1025, 180, 390, 160, "PARSING & NORMALIZATION", ["PyMuPDF • python-docx", "BeautifulSoup • text extraction"], COLORS["blue"])
node(1505, 180, 440, 160, "METADATA ENRICHMENT", ["Type • year • region • plan", "Product • version • error code • trust"], COLORS["purple"])
node(2035, 180, 500, 160, "HIERARCHICAL CHUNKING", ["319 logical parents  |  661 child chunks", "Parent target 512  •  child target 128", "Overlap target 20 tokens"], COLORS["purple"])
edge([(455,260),(545,260)], COLORS["cyan"], "arrow-cyan")
edge([(935,260),(1025,260)], COLORS["cyan"], "arrow-cyan")
edge([(1415,260),(1505,260)], COLORS["cyan"], "arrow-cyan")
edge([(1945,260),(2035,260)], COLORS["cyan"], "arrow-cyan")

# Band 02 — persistence/indexing
section_label(65, 435, "02  PERSISTENCE & INDEXING", COLORS["green"], 2470)
node(265, 475, 650, 205, "POSTGRESQL 17  |  CANONICAL STORE", ["Schema: nimbusdesk  •  9 tables", "Documents • metadata • parents • children", "Parent-section expansion at retrieval time", "NimbusDesk port 5433"], COLORS["green"], fill="#0B211F")
node(1030, 475, 590, 205, "EMBEDDING GENERATION", ["Dense: MiniLM sentence-transformer", "384 dimensions  •  Cosine", "Sparse: FastEmbed Qdrant/BM25", "Exact codes • terms • commands"], COLORS["blue"])
node(1735, 475, 800, 205, "QDRANT  |  DERIVED RETRIEVAL INDEX", ["Collection: nimbusdesk_chunks  •  661 points", "Named vectors: dense (384-D) + bm25 (IDF)", "Filterable payload: source scope + parent linkage", "NimbusDesk port 6335"], COLORS["cyan"], fill="#0B2029")
# Ingestion to persistent stores
edge([(2185,340),(2185,405),(590,405),(590,475)], COLORS["green"], "arrow-green", label="canonical relational records", label_pos=(1080,405))
edge([(2285,340),(2285,435),(1325,435),(1325,475)], COLORS["blue"], "arrow-blue", label="child search_text", label_pos=(1785,435))
edge([(1620,575),(1735,575)], COLORS["blue"], "arrow-blue", label="dense + sparse vectors", label_pos=(1675,548))

# Band 03 — query / hybrid retrieval
section_label(65, 770, "03  METADATA-PREFILTERED HYBRID RETRIEVAL", COLORS["purple"], 2470)
node(65, 810, 330, 175, "USER QUESTION", ["Question + effective year", "Region / plan / product", "Version / error code"], COLORS["purple"])
node(465, 810, 420, 175, "SOURCE-FAMILY PREFILTERS", ["Access policy: region + plan + year", "SLA: region + plan + year", "Guide: product + version + code + year"], COLORS["purple"])
node(955, 795, 410, 110, "DENSE QUERY PATH", ["MiniLM query embedding"], COLORS["blue"])
node(955, 930, 410, 110, "SPARSE QUERY PATH", ["FastEmbed query_embed()"], COLORS["gold"])
node(1435, 810, 390, 175, "QDRANT PREFETCH", ["Filtered dense + BM25 queries", "25 candidates per retriever", "Per source-family filter"], COLORS["cyan"])
node(1895, 810, 330, 175, "QDRANT RRF FUSION", ["Reciprocal Rank Fusion", "Top-15 per branch", "Composite pool up to 30"], COLORS["purple"], fill="#201733")
node(2290, 810, 245, 175, "PARENT EXPANSION", ["Resolve parent_id", "Load section + pages"], COLORS["green"], fill="#0B211F")
edge([(395,897),(465,897)], COLORS["purple"], "arrow-purple")
edge([(885,897),(920,897),(920,850),(955,850)], COLORS["blue"], "arrow-blue")
edge([(920,897),(920,985),(955,985)], COLORS["gold"], "arrow-gold")
edge([(1365,850),(1400,850),(1400,870),(1435,870)], COLORS["blue"], "arrow-blue")
edge([(1365,985),(1400,985),(1400,925),(1435,925)], COLORS["gold"], "arrow-gold")
edge([(1825,897),(1895,897)], COLORS["purple"], "arrow-purple")
edge([(2225,897),(2290,897)], COLORS["green"], "arrow-green")
# Store reads to query-time operations
edge([(2135,680),(2135,735),(1630,735),(1630,810)], COLORS["cyan"], "arrow-cyan", dashed=True, label="dense + BM25 search", label_pos=(1880,735))
edge([(590,680),(590,720),(2410,720),(2410,810)], COLORS["green"], "arrow-green", dashed=True, label="parent_id lookup", label_pos=(930,720))

# Band 04 — rerank, evidence and measurement
section_label(65, 1090, "04  CONTEXT, RERANKING & EVALUATION", COLORS["gold"], 2470)
node(235, 1130, 480, 180, "BGE CROSS-ENCODER RERANKER", ["BAAI/bge-reranker-base  •  CPU", "Family-focused query relevance", "Maximum sequence length: 384"], COLORS["coral"])
node(835, 1130, 470, 180, "SOURCE-DIVERSE FINAL EVIDENCE", ["Final Top-5 child passages", "Expanded parent context", "Source • page • scope metadata"], COLORS["green"], fill="#0B211F")
node(1425, 1130, 450, 180, "STAGE 09 EVALUATION", ["Child and parent-context recall", "Recall@pool • Recall@5", "Retrieval / reranking / total latency"], COLORS["gold"])
node(1995, 1130, 540, 180, "STREAMLIT CONTROL ROOM", ["Overview • Ask & Retrieve • Evaluation", "Live PostgreSQL and Qdrant inspection", "Architecture • infrastructure snapshot"], COLORS["blue"])
# RRF + parent context into reranker; the long line routes below the query band.
edge([(2410,985),(2410,1060),(475,1060),(475,1130)], COLORS["green"], "arrow-green", label="child + expanded parent context", label_pos=(1450,1060))
edge([(715,1220),(835,1220)], COLORS["coral"], "arrow-coral")
edge([(1305,1220),(1425,1220)], COLORS["green"], "arrow-green")
edge([(1875,1220),(1995,1220)], COLORS["blue"], "arrow-blue")

# Implementation boundary note
parts.append('<rect x="65" y="1380" width="2470" height="95" rx="14" fill="#0B1422" fill-opacity=".76" stroke="#7890B5" stroke-width="1.5"/>')
txt(92, 1418, "IMPLEMENTATION BOUNDARY", "nodehead", "#D9E7FF")
txt(92, 1450, "The verified Stage 09 system retrieves, ranks and evaluates evidence. LLM answer generation is not part of the current implementation.", "note")
txt(2528, 1530, "CONNECTORS: 2 px  •  TRANSPARENT CANVAS  •  BRIGHT FLOW COLORS", "note", anchor="end")

parts.append('</svg>')
svg = "".join(parts)
svg_path = OUT / "full_rag_architecture_transparent.svg"
png_path = OUT / "full_rag_architecture_transparent.png"
svg_path.write_text(svg, encoding="utf-8")
cairosvg.svg2png(bytestring=svg.encode("utf-8"), write_to=str(png_path), output_width=W, output_height=H)
print(f"Created {svg_path}")
print(f"Created {png_path}")
