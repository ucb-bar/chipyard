"""The flip-chip loader reads its role maps from an installed Hammer package."""
import json
from pathlib import Path
import sys

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from planner_tech import PlannerError, Tech, load_planner_config, pdk_cells, viewer_settings


@pytest.fixture
def flipchip(tmp_path, monkeypatch, request):
    module = getattr(request, "param", "exampleio")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, module, raising=False)
    monkeypatch.delitem(sys.modules, module + ".io_planner", raising=False)
    plugin = tmp_path / module
    plugin.mkdir()
    (plugin / "__init__.py").write_text("")
    (plugin / "io.lef").write_text("MACRO DEMO\n  SIZE 10 BY 15 ;\nEND DEMO\nMACRO CORNER\n  SIZE 8 BY 8 ;\nEND CORNER\n")
    (plugin / f"{module}.tech.json").write_text(json.dumps({
        "installs": [{"id": "$TEST", "path": f"technology.{module}.install_dir"}],
        "libraries": [{"lef_file": "$TEST/io.lef", "provides": [{"lib_type": "io pad cells"}]}],
        "grid_unit": "0.001",
    }))
    roles = dict(orient="R0", pad="DEMO", vdd="A", vddio="B", poc="C", rte="D", cut="E")
    io = dict(package="flipchip", edges={"left": roles}, corners={"topleft": dict(name="tl", orient="R0")},
              corner="CORNER", filler_prefix="FILL", fillers=["FILL1"], grid=0.05, clamp_interval=4,
              layer="RDL", ring_pins={"A": {"P": "power"}}, power_bumps={"B": {"P": "io"}},
              bump_pins={"DEMO": ["PAD"]}, bump_layers=["RDL"], name_to_cell={"pad_": "DEMO"})
    if module != "exampleio":
        del io["package"], io["layer"]
        (plugin / "io_planner.py").write_text("""
from hammer.vlsi.io_planner import FlipChip

plugin = FlipChip(layer="custom_RDL")
""")
    (plugin / "defaults.yml").write_text(yaml.safe_dump({
        f"technology.{module}": {"install_dir": str(plugin), "io": io, "private_setting": "internal"}}))
    (tmp_path / "base.yml").write_text(f"vlsi.core.technology: {module}\n")
    design = tmp_path / "design.yml"
    design.write_text(f"io-planner.hammer_configs: [base.yml]\ntechnology.{module}.io.grid: 0.1\n")
    return design


def test_flipchip_uses_hammer_roles_and_libraries(flipchip):
    cfg = load_planner_config(flipchip)
    assert pdk_cells(cfg)["edges"]["left"]["pad"] == "DEMO"
    assert cfg["io-planner.io.grid"] == 0.1
    assert Tech(cfg, flipchip.parent).io_lef == flipchip.parent / "exampleio/io.lef"
    public = viewer_settings(cfg)
    assert public["io-planner.route.ring_pins"]["A"] == {"P": "power"}
    assert public["io-planner.io.fillers"] == ["FILL1"]
    assert "technology.exampleio.private_setting" not in public
    assert "internal" not in json.dumps(public)


def test_missing_plugin_role_reports_key(flipchip):
    path = flipchip.parent / "exampleio/defaults.yml"
    defaults = yaml.safe_load(path.read_text())
    del defaults["technology.exampleio"]["io"]["edges"]
    path.write_text(yaml.safe_dump(defaults))
    with pytest.raises(PlannerError, match="technology.exampleio.io.edges"):
        load_planner_config(flipchip)


def test_flipchip_manifest_preserves_supplies_and_moves(flipchip):
    pins = [dict(name=name, instance="cell_" + name, role="gpio", direction=direction)
            for name, direction in (("uart", "output"), ("data[0]", "input"), ("spare", "unused"))]
    manifest = {"pins": pins, "signal_sites": [dict(x=i, y=1) for i in range(1, 5)]}
    source = flipchip.parent / "demo.io.hammer.json"
    source.write_text(json.dumps({"vlsi.inputs.io_manifest": [manifest]}))
    with flipchip.open("a") as stream:
        stream.write("""vlsi.inputs.io_manifest: demo.io.hammer.json
vlsi.inputs.io_manifest_meta: prependlocal
vlsi.inputs.placement_constraints: [{type: toplevel, path: ChipTop, width: 100, height: 100}]
vlsi.inputs.bumps: {x: 4, y: 1, pitch: 10}
vlsi.inputs.bumps.assignments:
  - {x: 1, y: 1, name: vdd}
  - {x: 2, y: 1, no_connect: true}
  - {x: 4, y: 1, name: uart}
""")
    result = load_planner_config(flipchip)["vlsi.inputs.bumps.assignments"]
    assert [(r["x"], r.get("name")) for r in result] == [(1, "vdd"), (2, None), (4, "uart"), (3, "data[0]")]
    # Saved moves override the base layout and can be reverted to the manifest.
    edited = flipchip.parent / "moved.yml"
    with flipchip.open("a") as stream:
        stream.write("io-planner.bumps.edited_file: moved.yml\n")
    result[2]["x"], result[3]["x"] = 3, 4
    edited.write_text(yaml.safe_dump({"vlsi.inputs.bumps.assignments": result}))
    assert load_planner_config(flipchip)["vlsi.inputs.bumps.assignments"][2]["x"] == 3
    assert load_planner_config(flipchip, edited_bumps=False)["vlsi.inputs.bumps.assignments"][2]["x"] == 4
    edited.unlink()
    manifest["signal_sites"] = [dict(x=1, y=1)]
    source.write_text(json.dumps(manifest))
    with pytest.raises(PlannerError, match="No available"):
        load_planner_config(flipchip)


@pytest.mark.parametrize("flipchip", ["fixture_flipchip_a", "fixture_flipchip_b", "fixture_flipchip_c"], indirect=True)
def test_installed_flipchip_entry_point(flipchip):
    """Synthetic libraries exercise plugin discovery."""
    cfg = load_planner_config(flipchip)
    assert cfg["vlsi.inputs.io_manifest"]["package"] == "flipchip"
    assert cfg["io-planner.route.layer"] == "custom_RDL"
    from io_planner import FlipChipPlanner, open_planner
    cfg["vlsi.inputs.placement_constraints"] = [dict(type="toplevel", width=100, height=120)]
    cfg.update({"vlsi.inputs.bumps.x": 3, "vlsi.inputs.bumps.y": 2, "vlsi.inputs.bumps.pitch": 10,
                "vlsi.inputs.bumps.assignments": [dict(name="data", x=2, y=1)]})
    planner = open_planner(cfg)
    assert isinstance(planner, FlipChipPlanner)
    assert planner.bump_map()["bumps"][0]["name"] == "data"
    shapes = planner.geometry(flipchip.parent)
    assert shapes["io"]["corner_size"] == 8 and shapes["io"]["cell_depth"] == 15
    assert shapes["macros"]["DEMO"]["size"] == [10, 15]
    assert Tech(cfg, flipchip.parent).io_lef == flipchip.parent / cfg["vlsi.core.technology"] / "io.lef"
    with flipchip.open("a") as stream:
        stream.write("vlsi.inputs.io_manifest: [{package: wirebond, pins: []}]\n")
    with pytest.raises(PlannerError, match="incompatible with package"):
        load_planner_config(flipchip)


def test_broken_plugin_does_not_fall_back_to_settings(flipchip):
    (flipchip.parent / "exampleio/io_planner.py").write_text("import missing_fixture_dependency\n")
    with pytest.raises(PlannerError, match="missing_fixture_dependency"):
        load_planner_config(flipchip)


def test_custom_flipchip_server_project(flipchip, monkeypatch):
    import subprocess
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    import server
    monkeypatch.setattr(server, "PROJECT_FILE", flipchip.parent / "unselected.yml", raising=False)
    monkeypatch.setattr(sys, "argv", ["server.py", "--project", str(flipchip), "--build"])
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 7, "", "ring failed")

    monkeypatch.setattr(server.subprocess, "run", run)
    assert server.main() == 7
    assert calls[-1][-2:] == ["--config", str(flipchip)]
    assert server.padring_path() == flipchip.parent / "padring.yml"
    server.run_io_ring("--config", "draft.yml", "--dry-run")
    assert calls[-1].count("--config") == 1 and calls[-1][-2] == "draft.yml"


def test_external_wirebond_library(tmp_path, monkeypatch):
    """A different pitch, bond layer and supply schema need no technology-specific code."""
    from wirebond import Project
    monkeypatch.syspath_prepend(str(tmp_path))
    package = tmp_path / "other_wirebond"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "io_planner.py").write_text("""
from hammer.vlsi.io_planner import Filler, Wirebond

plugin = Wirebond(
    name="Demo", grid=0.01, filler_pitch=0.5,
    lef_root="technology.other_wirebond.root", lefs=("pads.lef",),
    bond_layer="TOP", bond_pins=("BOND",), gpio_cells=("IO",), corner_cell="TURN",
    fillers=(Filler("SLICE"),), supply_domains=("demo",),
)
""")
    (package / "pads.lef").write_text("""MACRO TURN
 SIZE 5 BY 5 ;
END TURN
MACRO SLICE
 SIZE 0.5 BY 20 ;
END SLICE
MACRO IO
 SIZE 10 BY 20 ;
 PIN BOND
  PORT
   LAYER TOP ;
   RECT 1 13 5 17 ;
  END
 END BOND
END IO
""")
    project = tmp_path / "project.yml"
    project.write_text("""vlsi.core.technology: other_wirebond
technology.other_wirebond.root: other_wirebond
technology.other_wirebond.root_meta: prependlocal
vlsi.inputs.io_manifest:
  - pins: [{name: foo, instance: port0, direction: input, role: gpio, io_cell: IO}]
vlsi.inputs.placement_constraints: [{type: toplevel, path: ChipTop, width: 101, height: 90}]
""")
    view = Project(project, tmp_path / "out").evaluate(build=True)
    assert view["technology"] == "other_wirebond" and view["package"] == "wirebond"
    assert view["core"] == (0, 0, 101, 90)
    assert view["supply_domains"] == ("demo",) and view["supply_fields"] == {}
    assert "power_ring" not in view
    pad = next(c for c in view["cells"] if c["kind"] == "pad")
    assert pad["box"] == [45.5, 70, 55.5, 90] and pad["bond"] == [46.5, 83, 50.5, 87]
    assert view["preview_gaps"] is None
    assert view["filler_sites"]["automatic"]["default"] == ["SLICE"]
    assert all(g["remaining"] == 0 for g in view["gaps"])
    assert 'offset = 45.5' in (tmp_path / "out/ChipTop.refined.io").read_text()


def test_flipchip_inline_bumps_and_ring(flipchip, monkeypatch):
    """The CLI and browser start from one project and prefer its saved edits."""
    from types import SimpleNamespace
    import io_ring
    import planner_tech
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    import server

    project = flipchip
    with project.open("a") as stream:
        stream.write("""vlsi.inputs.placement_constraints: [{type: toplevel, width: 200, height: 200}]
vlsi.inputs.bumps.x: 2
vlsi.inputs.bumps.y: 2
vlsi.inputs.bumps.pitch: 10
vlsi.inputs.bumps.assignments: [{name: clk, x: 1, y: 1}]
io-planner.io.snap_edges: [left, right]
io-planner.io.spaces: {<space>: 5}
io-planner.io.padring_file: out/padring.yml
io-planner.io.padring:
  clamp_interval: 4
  left: ["<cut>", "<vdd>", clk]
  top: ["<vdd>"]
  right: ["<vdd>"]
""")
    defaults = flipchip.parent / "exampleio/defaults.yml"
    settings = yaml.safe_load(defaults.read_text())
    io = settings["technology.exampleio"]["io"]
    io["edges"].update({side: dict(io["edges"]["left"]) for side in ("top", "right")})
    io["corners"]["topright"] = dict(name="tr", orient="R0")
    defaults.write_text(yaml.safe_dump(settings))
    with (defaults.parent / "io.lef").open("a") as lef:
        for cell in "ABCDE":
            lef.write(f"MACRO {cell}\n SIZE 5 BY 15 ;\nEND {cell}\n")

    cfg = load_planner_config(project)
    assert not cfg.get(planner_tech.MISSING_CONFIGS_KEY)
    assert [b["name"] for b in planner_tech.bump_grid(cfg)["bumps"]] == ["clk"]
    io_ring.load_config(project)
    assert io_ring.load_padring(project) == project.name
    assert io_ring.CLAMP_INTERVAL == 4
    assert [len(io_ring.EDGE_ORDER[e]) for e in io_ring.RING_EDGES] == [3, 1, 1, 0]
    original = io_ring.build_ring()
    monkeypatch.setattr(server, "PROJECT_FILE", project, raising=False)
    replies = []
    handler = SimpleNamespace(send_json=lambda code, data: replies.append((code, data)))
    server.Handler.get_padring(handler)
    code, response = replies[-1]
    assert code == 200 and response["source"] == project.name
    saved = io_ring.padring_path(cfg, project)
    saved.parent.mkdir(parents=True)
    io_ring.write_padring(response["edges"], saved, 0)
    assert io_ring.load_padring(project) == saved.name
    assert io_ring.CLAMP_INTERVAL == 0
    assert {side: [i.format() for i in cells] for side, cells in original.items()} == {
        side: [i.format() for i in cells] for side, cells in io_ring.build_ring().items()}
    preview = project.parent / "preview.yml"
    io_ring.write_padring(dict(left=[], top=["test_pad"], right=[]), preview, 0)
    assert io_ring.load_padring(project, preview) == preview.name
    assert io_ring.EDGE_ORDER["top"] == ["test_pad"]
