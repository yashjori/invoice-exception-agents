"""docs/graph.md must match the compiled graph (regenerate with: python docs/make_diagram.py)."""
import importlib.util
from pathlib import Path

DOCS = Path(__file__).resolve().parents[2] / "docs"


def test_diagram_matches_compiled_graph():
    spec = importlib.util.spec_from_file_location("make_diagram", DOCS / "make_diagram.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert (DOCS / "graph.md").read_text(encoding="utf-8") == mod.render()


def test_architecture_diagram_names_exactly_the_graph_nodes_and_svg_is_current():
    spec = importlib.util.spec_from_file_location("make_architecture", DOCS / "make_architecture.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert set(mod.NODES) == mod.graph_nodes()
    assert (DOCS / "architecture.svg").read_text(encoding="utf-8") == mod.svg()
    assert (DOCS / "architecture.png").stat().st_size > 10_000
