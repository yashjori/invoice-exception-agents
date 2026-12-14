"""Write docs/graph.md from the compiled LangGraph graph, so the picture cannot drift from the code.

Run from code/:   python docs/make_diagram.py          (rewrites docs/graph.md)
A unit test (tests/unit/test_diagram.py) fails if docs/graph.md is out of date.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.graph import build_graph  # noqa: E402

HEADER = """# Graph diagram

Generated from the compiled LangGraph graph by `docs/make_diagram.py`. Do not edit by hand.
Solid arrows are fixed edges; dotted arrows are conditional edges that follow the orchestrator's plan.

"""


def mermaid() -> str:
    return build_graph(model=object()).get_graph().draw_mermaid()


def render() -> str:
    return HEADER + "```mermaid\n" + mermaid().strip() + "\n```\n"


if __name__ == "__main__":
    out = Path(__file__).with_name("graph.md")
    out.write_text(render(), encoding="utf-8", newline="\n")
    print("wrote", out)
