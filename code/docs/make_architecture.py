"""Draw docs/architecture.svg and docs/architecture.png: agents, their tools and the data they read.

Run from code/:   python docs/make_architecture.py
It needs only Python and a local Chrome (set CHROME_PATH if Chrome is not in its usual place).
This script is the diagram source. Its node list is compared with the compiled LangGraph graph, both here and in
tests/unit/test_diagram.py, so the picture cannot name a node that does not exist or leave one out.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from html import escape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.graph import build_graph  # noqa: E402

DOCS = Path(__file__).resolve().parent
W, H = 1920, 910
AMBER = ("#fde68a", "#b45309")   # Gemini nodes
GREY = ("#f1f5f9", "#475569")    # code-only nodes
BLUE = ("#dbeafe", "#1d4ed8")    # tools
GREEN = ("#dcfce7", "#15803d")   # data and files

# name: (centre x, top y, width, height, title, extra lines, colours)
NODES = {
    "intake": (605, 78, 260, 54, "intake", ["loads everything through tools"], GREY),
    "orchestrator": (605, 160, 340, 70, "orchestrator", ["rule-based plan: run or skip each check,", "with a reason; logged"], GREY),
    "duplicate": (135, 280, 230, 84, "duplicate", ["tool: find_same_vendor_same_total"], GREY),
    "vendor_risk": (370, 280, 230, 84, "vendor_risk", ["no tool: uses intake data"], GREY),
    "quantity": (605, 280, 230, 84, "quantity", ["no tool: uses intake data"], GREY),
    "price": (840, 280, 230, 84, "price", ["tool: get_po_lines"], GREY),
    "gst": (1075, 280, 230, 84, "gst", ["tool: get_item"], GREY),
    "decide": (605, 415, 300, 56, "decide", ["Policy 7.1 priority, needs_human"], GREY),
    "plan_followup": (605, 505, 300, 56, "plan_followup", ["email_reader? draft email?"], GREY),
    "email_reader": (370, 600, 260, 78, "email_reader", ["GEMINI, structured output", "price variance + vendor email only"], AMBER),
    "draft_vendor_email": (840, 600, 260, 78, "draft_vendor_email", ["GEMINI, structured output", "holds only"], AMBER),
    "validate_result": (605, 725, 320, 56, "validate_result", ["Pydantic + checked against tool data"], GREY),
    "write_outputs": (605, 810, 360, 56, "write_outputs", ["tools: write_vendor_email, write_erp_status"], GREY),
}
# (from, to, label, dashed)
EDGES = [
    ("intake", "orchestrator", "", False),
    *[("orchestrator", n, "", False) for n in ("duplicate", "vendor_risk", "quantity", "price", "gst")],
    *[(n, "decide", "", False) for n in ("duplicate", "vendor_risk", "quantity", "price", "gst")],
    ("decide", "plan_followup", "", False),
    ("plan_followup", "email_reader", "price variance", False),
    ("plan_followup", "draft_vendor_email", "hold", False),
    ("plan_followup", "validate_result", "otherwise", False),
    ("email_reader", "draft_vendor_email", "", False),
    ("email_reader", "validate_result", "", False),
    ("draft_vendor_email", "validate_result", "", False),
    ("validate_result", "write_outputs", "", False),
]
# Boxes outside the graph: (x, top y, width, height, title, lines, colours)
SIDE = {
    "t_docs": (1215, 40, 300, 66, "Tools used by intake", ["get_agreements, get_vendor_email"], BLUE),
    "t_intake": (1215, 125, 300, 100, "Tools used by intake", ["get_invoice, get_invoice_lines, get_po,", "get_grn, get_grn_lines, get_vendor"], BLUE),
    "t_spec": (1215, 290, 300, 100, "Tools used by the checks", ["find_same_vendor_same_total (duplicate)", "get_po_lines (price), get_item (gst)"], BLUE),
    "t_write": (1215, 780, 300, 80, "Write tools (last step)", ["write_vendor_email, write_erp_status"], BLUE),
    "d_mail": (1560, 40, 340, 66, "docs/vendor_emails/", ["covering emails (treated as data)"], GREEN),
    "d_agr": (1560, 120, 340, 66, "docs/vendor_agreements/", ["signed price agreements"], GREEN),
    "d_sql": (1560, 215, 340, 100, "data/ap.sqlite (read-only)", ["invoices, lines, POs, GRNs,", "vendors, items, payments"], GREEN),
    "o_log": (1560, 590, 340, 90, "logs/llm_calls.jsonl", ["every Gemini call and every plan,", "with trace_id"], GREEN),
    "o_erp": (1560, 740, 340, 66, "mock_system/erp_payment_status.jsonl", ["one line per invoice"], GREEN),
    "o_mail": (1560, 825, 340, 60, "mock_system/outbox/<invoice>.md", ["holds only"], GREEN),
}
# Dashed arrows from a node to a side box, or between side boxes
LINKS = [("intake", "t_docs"), ("intake", "t_intake"), ("t_docs", "d_mail"), ("t_docs", "d_agr"), ("t_intake", "d_sql"),
         ("gst", "t_spec"), ("t_spec", "d_sql"), ("write_outputs", "t_write"), ("t_write", "o_erp"),
         ("t_write", "o_mail"), ("draft_vendor_email", "o_log")]


def graph_nodes() -> set[str]:
    return set(build_graph(model=object()).get_graph().nodes) - {"__start__", "__end__"}


def box(x, y, w, h, title, lines, colours, node=False):
    fill, stroke = colours
    out = [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{fill}" stroke="{stroke}" stroke-width="2"/>']
    ty = y + 24
    out.append(f'<text x="{x + w / 2}" y="{ty}" text-anchor="middle" font-size="{18 if node else 16}" font-weight="700" fill="#111">{escape(title)}</text>')
    for line in lines:
        ty += 20
        out.append(f'<text x="{x + w / 2}" y="{ty}" text-anchor="middle" font-size="14" fill="#222">{escape(line)}</text>')
    return "\n".join(out)


def geometry():
    g = {n: (cx - w / 2, y, w, h) for n, (cx, y, w, h, *_rest) in NODES.items()}
    g.update({n: (x, y, w, h) for n, (x, y, w, h, *_rest) in SIDE.items()})
    return g


def arrow(a, b, label="", dashed=False, sideways=False):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    acx, bcx = ax + aw / 2, bx + bw / 2
    if sideways or abs(ay - by) < 10:   # same row or a side box: right edge to left edge
        x1, y1, x2, y2 = ax + aw, ay + ah / 2, bx, by + bh / 2
    else:                   # target is below: bottom centre to top centre
        x1, y1, x2, y2 = acx, ay + ah, bcx, by
    dash = ' stroke-dasharray="6 5"' if dashed else ""
    s = f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="#334155" stroke-width="2"{dash} marker-end="url(#arr)"/>'
    if label:
        t = 0.3 if x1 == x2 else 0.5    # a straight vertical arrow: label near its top, clear of the arrows it crosses
        mx, my = x1 + (x2 - x1) * t, y1 + (y2 - y1) * t
        if x1 == x2:
            mx += 40
        s += (f'<text x="{mx}" y="{my - 4}" text-anchor="middle" font-size="13" fill="#0f172a" stroke="white" '
              f'stroke-width="4" paint-order="stroke">{escape(label)}</text>')
    return s


def svg() -> str:
    assert set(NODES) == graph_nodes(), f"diagram nodes differ from the graph: {set(NODES) ^ graph_nodes()}"
    g = geometry()
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" font-family="Arial, Helvetica, sans-serif">',
             '<defs><marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto">'
             '<path d="M0,0 L10,5 L0,10 z" fill="#334155"/></marker></defs>',
             f'<rect width="{W}" height="{H}" fill="white"/>',
             '<text x="30" y="34" font-size="22" font-weight="700" fill="#111">Invoice exception desk: LangGraph graph, tools and data</text>',
             '<text x="30" y="56" font-size="14" fill="#444">Amber = Gemini call. Grey = plain code. Blue = tools. Green = data and files. Solid arrows = graph edges; '
             'the plan decides which checks run.</text>']
    parts += [arrow(g[a], g[b], label) for a, b, label, _ in EDGES]
    parts += [arrow(g[a], g[b], "", True, True) for a, b in LINKS]
    parts += [box(g[n][0], g[n][1], g[n][2], g[n][3], t, ls, c, node=True) for n, (_, _, _, _, t, ls, c) in NODES.items()]
    parts += [box(x, y, w, h, t, ls, c) for (x, y, w, h, t, ls, c) in SIDE.values()]
    parts.append("</svg>")
    return "\n".join(parts)


def chrome() -> str:
    for p in [os.environ.get("CHROME_PATH"), r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              shutil.which("google-chrome") or "", shutil.which("chromium") or ""]:
        if p and Path(p).exists():
            return p
    sys.exit("Chrome not found; set CHROME_PATH")


def main() -> None:
    text = svg()
    (DOCS / "architecture.svg").write_text(text, encoding="utf-8", newline="\n")
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp, "page.html")
        page.write_text(f'<!doctype html><body style="margin:0">{text}</body>', encoding="utf-8")
        subprocess.run([chrome(), "--headless", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1",
                        f"--window-size={W},{H}", f"--screenshot={DOCS / 'architecture.png'}", page.as_uri()],
                       check=True, capture_output=True)
    print("wrote", DOCS / "architecture.svg", "and", DOCS / "architecture.png")


if __name__ == "__main__":
    main()
