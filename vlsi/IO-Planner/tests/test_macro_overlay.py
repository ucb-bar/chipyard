"""The macro overlay is independent of the selected wirebond PDK."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from macro_overlay import macro_overlay


def test_overlay_sources_and_units(tmp_path):
    lef = tmp_path / "mixed.lef"
    lef.write_text("""MACRO pll
 CLASS BLOCK ;
 SIZE 30.5 BY 15 ;
END pll
MACRO inv
 CLASS CORE ;
 SIZE 1 BY 2 ;
END inv
""")
    top = dict(type="toplevel", path="MyChip", width=300, height=200)
    cfg = {"vlsi.inputs.placement_constraints": [top],
           "vlsi.core.technology": "example.test",
           "vlsi.technology.extra_libraries": [{"library": {"lef_file": str(lef)}}]}
    (tmp_path / "MyChip.def").write_text("""DESIGN MyChip ;
UNITS DISTANCE MICRONS 2000 ;
DIEAREA ( 0 0 ) ( 600000 400000 ) ;
COMPONENTS 3 ;
- top/a pll
 + FIXED ( 4000 14000 ) FW ;
- top/b pll + UNPLACED ;
- top/c inv + PLACED ( 0 0 ) N ;
END COMPONENTS
""")
    blocks = macro_overlay(cfg, tmp_path)
    assert len(blocks) == 1
    assert blocks[0]["box"] == [2, 7, 17, 37.5]
    assert blocks[0]["instance"] == "top/a"
    cfg["vlsi.inputs.placement_constraints"].append(
        dict(type="hardmacro", path="MyChip/top/a", orientation="r0", x=12, y=21))
    assert macro_overlay(cfg, tmp_path)[0]["box"] == [12, 21, 42.5, 36]
    top["width"] = 301
    assert macro_overlay(cfg, tmp_path) == []


def test_hammer_only_macros():
    cfg = {"vlsi.inputs.placement_constraints": [
        dict(type="toplevel", path="Other", width=500, height=350),
        dict(type="hardmacro", path="Other/ram", master="ram8", orientation="r90", x=40, y=50),
        dict(type="hardmacro", path="Other/ip", width=21, height=10, x=200, y=220)],
        "vlsi.technology.extra_macro_sizes": [dict(name="ram8", width=77, height=33)]}
    assert [m["box"] for m in macro_overlay(cfg, None)] == [[40, 50, 73, 127], [200, 220, 221, 230]]
