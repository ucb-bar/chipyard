"""Exercise the real Hammer planner with synthetic geometry and optional local PDKs."""
import json
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from wirebond import Project
from planner_tech import PlannerError
from hammer.config import HammerDatabase, load_config_from_string, load_config_from_defaults


@pytest.fixture
def project(tmp_path):
    (tmp_path / "cells.lef").write_text("""MACRO corner
 SIZE 5 BY 5 ;
END corner
MACRO gpio
 SIZE 10 BY 20 ;
 PIN PAD
  PORT
   LAYER met5 ;
   RECT 1 13 5 17 ;
  END
 END PAD
END gpio
""")
    rows = [dict(name=side.lower(), kind="corner", category="physical", side=side, io_cell="corner")
            for side in ("NW", "NE", "SW", "SE")]
    rows.extend([dict(slot="N1", order=1, pin="foo"), dict(slot="E1", order=1, pin="nc_0"),
                 dict(name="rail", kind="pad", category="power_io", side="S", order=1,
                      slot="S1", io_cell="gpio", direction="power", instance="clamp_0"),
                 dict(slot="W1", order=1, pin="bar")])
    pins = [dict(name=n, instance=i, direction=d, role="gpio", io_cell="gpio")
            for n, i, d in [("foo", "foo_in/iocell", "input"), ("nc_0", "nc_0/iocell", "unused"),
                            ("bar", "iocell_bar/iocell", "output")]]
    manifest = dict(package="wirebond", lefs=[str(tmp_path / "cells.lef")], gpio_cells=["gpio"],
                    bond_layer="met5", bond_pins=["PAD"], pins=pins, sites=rows)
    (tmp_path / "chip.io.hammer.json").write_text(json.dumps({"vlsi.inputs.io_manifest": [manifest]}))
    (tmp_path / "hammer.yml").write_text("""vlsi.core.technology: hammer.technology.sky130
vlsi.inputs.io_manifest: chip.io.hammer.json
vlsi.inputs.io_manifest_meta: prependlocal
vlsi.inputs.placement_constraints:
  - {type: toplevel, path: ChipTop, width: 200, height: 100}
""")
    config = tmp_path / "test.yml"
    config.write_text("io-planner.hammer_configs: [hammer.yml]\n")
    return Project(config, tmp_path / "out")


def test_rotations_and_bond_centers(project):
    view = project.evaluate(build=True)
    assert set(view["files"]) == {"io-design.yml", "ChipTop.refined.io"}
    assert view["signals"] == 2
    assert len(view["cells"]) == 8
    centers = {}
    for cell in view["cells"]:
        if "bond" in cell:
            x0, y0, x1, y1 = cell["bond"]
            centers[cell["slot"]] = ((x0 + x1) / 2, (y0 + y1) / 2)
    assert centers == {"N1": (98, 95), "E1": (195, 52), "S1": (102, 5), "W1": (5, 48)}
    assert not project.edits.exists()
    assert project.evaluate()["built"]
    (project.output / "io-design.yml").write_text("stale")
    assert not project.evaluate()["built"]


def test_ring_follows_io_and_reports_core_overlap(project):
    # This tiny fixture has no room for a closed ring.
    tiny = project.evaluate()["power_ring"]
    assert not tiny["tracks"]
    assert tiny["edges"]["S"]["clearance"] == -54
    path = project.path.parent / "hammer.yml"
    cfg = yaml.safe_load(path.read_text())
    top = cfg["vlsi.inputs.placement_constraints"][0]
    top.update(height=300, margins=dict(left=55, bottom=54, right=53, top=60))
    cfg["vlsi.inputs.supplies.power"] = [dict(name="alias", tie="VP"), dict(name="VP")]
    cfg["vlsi.inputs.supplies.ground"] = [dict(name="VG")]
    path.write_text(yaml.safe_dump(cfg))
    ring = Project(project.path, project.output).evaluate()["power_ring"]
    assert {s: e["clearance"] for s, e in ring["edges"].items()} == dict(W=1, S=0, E=-1, N=6)
    assert [t["net"] for t in ring["tracks"]] == ["VP", "VG"]
    assert ring["tracks"][0]["outer"] == [25, 25, 175, 275]
    assert ring["tracks"][1]["inner"] == [54, 54, 146, 246]
    top["margins"]["left"] = 70
    path.write_text(yaml.safe_dump(cfg))
    wider = Project(project.path, project.output).evaluate()["power_ring"]
    assert wider["tracks"] == ring["tracks"]
    assert wider["edges"]["W"]["clearance"] == 16


def test_ring_uses_placed_and_enabled_fillers_only():
    from hammer.technology.sky130.io_planner import plugin
    from io_planner import power_ring
    view = dict(width=500, height=500, core=[70, 70, 430, 430],
                cells=[dict(side="NE", box=[483, 485, 500, 500]),
                       dict(side="N", box=[140, 475, 145, 500])],
                gaps=[dict(side="S", runs=[dict(depth=30)])],
                preview_gaps=[dict(side="W", runs=[dict(depth=45)])])
    ring = power_ring(view, dict(power="VP", ground="VG"), plugin.ring)
    assert {s: e["depth"] for s, e in ring["edges"].items()} == dict(N=25, E=17, S=30, W=0)
    assert ring["tracks"][1]["inner"] == [34, 64, 449, 441]


def test_anchor_site_uses_plan_and_lef(project):
    directory = project.path.parent
    lef = directory / "cells.lef"
    with lef.open("a") as stream:
        for master, width in (("slice_a", 7), ("slice_b", 7), ("small", 2)):
            stream.write(f"MACRO {master}\n SIZE {width} BY 20 ;\nEND {master}\n")
    manifest = project.adapter.manifest
    manifest["fillers"] = [dict(name="slice_a"), dict(name="slice_b", connected=True),
                           dict(name="small")]
    manifest["sites"].extend([
        dict(name="ref_point", kind="anchor", category="physical", side="N", offset_um=15),
        dict(name="tap", kind="filler", category="physical", side="N", io_cell="slice_a",
             instance="tap_cell", anchor="ref_point", placement="after")])
    project.adapter.source.write_text(json.dumps(manifest))
    project = Project(project.path, project.output)
    view = project.evaluate()
    key = "ref_point:after"
    assert set(k for k, s in view["filler_sites"].items() if "slot" not in s) == {"automatic", key}
    assert view["filler_sites"][key]["label"] == "ref_point · after"
    assert view["filler_sites"]["automatic"]["default"] == ["slice_a", "small"]
    assert view["preview_gaps"] is None
    assert {r["master"] for g in view["gaps"] for r in g["runs"]} == {"slice_a", "small"}
    assert view["filler_widths"] == {"slice_a": 7, "slice_b": 7, "small": 2}
    off = project.evaluate(fillers={"automatic": []})
    assert all(not gap["runs"] for gap in off["gaps"])
    assert off["preview_gaps"] == view["gaps"]
    automatic = project.evaluate(fillers={"automatic": ["slice_b"]})
    assert automatic["preview_gaps"] is None
    assert {r["master"] for g in automatic["gaps"] for r in g["runs"]} == {"slice_b"}
    changed = project.evaluate(fillers={key: ["slice_b"]})
    tap = next(c for c in changed["cells"] if c["instance"] == "tap_cell")
    assert tap["side"] == "N" and tap["master"] == "slice_b" and tap["box"][0] == 15
    assert project.evaluate(fillers={key: ["small"]})
    assert project.evaluate(fillers={key: []})


def test_only_gap_exceptions_are_exported(project):
    manifest = project.adapter.manifest
    manifest["fillers"] = [dict(name="unit"), dict(name="bus", connected=True), dict(name="wide")]
    with (project.path.parent / "cells.lef").open("a") as stream:
        for master, width in (("unit", 1), ("bus", 10), ("wide", 10)):
            stream.write(f"MACRO {master}\n SIZE {width} BY 20 ;\nEND {master}\n")
    project.adapter.source.write_text(json.dumps(manifest))
    project = Project(project.path, project.output)
    base = project.evaluate(build=True)
    io = project.output / "ChipTop.refined.io"
    plain = io.read_bytes()
    assert base["filler_sites"]["automatic"]["default"] == ["wide", "unit"]
    assert not base["fixed_fillers"] and not base["fillers"]

    def row(i, x, master="wide", flag="yes"):
        return dict(instance=f"IO_FILLER_SPLIT_{i}", side="N", offset_um=str(x), master=master, in_gap=flag)

    # The first gap spans [5, 95). A custom master splits it in two.
    edits = [row(i, 5+10*i, "bus" if i == 3 else "wide") for i in range(9)]
    changed = project.evaluate(fillers={"fixed": edits}, build=True)
    assert changed["fixed_fillers"] == [edits[3]]
    assert io.read_bytes().count(b"IO_FILLER_SPLIT_") == 1
    assert project.saved()["fillers"]["fixed"] == [edits[3]]
    assert Project(project.path, project.output).evaluate()["built"]
    restored = project.evaluate(fillers={"fixed": [row(3, 35)]}, build=True)
    assert restored["cells"] == base["cells"] and io.read_bytes() == plain
    assert not restored["fillers"] and not project.saved()

    # Keep a manual pin, a named tap and non-default geometry. Do not
    # release a matching master shifted off the estimated start.
    keep = [row(1, 6), row(2, 35, flag="fixed"), dict(row(3, 55), instance="TAP")]
    assert project.evaluate(fillers={"fixed": keep})["fixed_fillers"] == keep
    split = [row(i, 5+i, "unit") for i in range(10)]
    assert project.evaluate(fillers={"fixed": split})["fixed_fillers"] == split
    off = project.evaluate(fillers={"fixed": edits, "automatic": []}, build=True)
    assert off["fixed_fillers"] == edits and off["preview_gaps"]
    assert Project(project.path, project.output).evaluate()["built"]
    assert yaml.safe_load((project.output / "io-design.yml").read_text())["vlsi.inputs.io_manifest"][0]["automatic"] == []


def test_swap_preserves_slots_and_round_trips(project):
    source = project.adapter.source.read_bytes()
    swap = {"N1": "nc_0", "E1": "foo"}
    view = project.evaluate(swap)
    assert not project.output.exists() and not project.edits.exists()
    assert next(c for c in view["cells"] if c["slot"] == "E1")["instance"] == "foo_in/iocell"
    project.evaluate(swap, build=True)
    assert Project(project.path, project.output).evaluate()["assignments"] == swap
    assert project.adapter.source.read_bytes() == source
    text = (project.output / "ChipTop.refined.io").read_text()
    assert 'name = "foo_in/iocell" orientation = R270' in text
    assert 'name = "nc_0/iocell" orientation = R0' in text
    project.evaluate({}, build=True)
    assert project.saved() == {}
    assert project.adapter.plan.render() == (project.output / "ChipTop.refined.io").read_text()


def test_make_handoff_tracks_only_published_plan(project, tmp_path, monkeypatch):
    import wirebond
    from stage_io import planner_config, stage

    monkeypatch.setattr(wirebond, "ROOT", tmp_path)
    source = project.adapter.source
    monkeypatch.setenv("HAMMER_IO_MANIFEST", str(source))
    direct = Project(tmp_path / "hammer.yml")
    assert direct.output == tmp_path / "out/chip.hammer.200x100"
    assert Project(project.path).output == tmp_path / "out/test"
    target = tmp_path / "build/io-planner.json"

    def refresh():
        stage(target, planner_config(direct.path, source))
        return json.loads(target.read_text())["vlsi.inputs.io_manifest"][0]

    assert "plan" not in refresh()
    direct.evaluate(build=True)
    assert "technology.sky130.use_io_cells" not in yaml.safe_load(
        (direct.output / "io-design.yml").read_text())
    saved = refresh()
    assert saved["plan"]
    timestamp = target.stat().st_mtime_ns
    swap = {"N1": "nc_0", "E1": "foo"}
    direct.evaluate(swap)
    assert refresh() == saved and target.stat().st_mtime_ns == timestamp
    direct.evaluate(swap, build=True)
    assert refresh()["plan"] != saved["plan"]

    changed = json.loads(source.read_text())
    changed["vlsi.inputs.io_manifest"][0]["pins"][0]["instance"] = "new/iocell"
    source.write_text(json.dumps(changed))
    with pytest.raises(ValueError, match="different pins"):
        refresh()
    (direct.output / "io-design.yml").unlink()
    assert "plan" not in refresh()


def test_sky130_reuse_plan_from_hammer_yaml(project, tmp_path, monkeypatch):
    import wirebond
    from stage_io import planner_config

    monkeypatch.setattr(wirebond, "ROOT", tmp_path)
    project.evaluate(build=True)
    shared = project.output / "io-design.yml"
    source = tmp_path / "other.io.hammer.json"
    source.write_bytes(project.adapter.source.read_bytes())
    monkeypatch.setenv("HAMMER_IO_MANIFEST", str(source))
    base = tmp_path / "hammer.yml"
    override = tmp_path / "override.yml"
    configs = [base, override]

    def selected(design=None):
        return planner_config(base, source, design, configs)["vlsi.inputs.io_manifest"][0]

    override.write_text("technology.sky130:\n  io_design: out/io-design.yml\n"
                        "  io_design_meta: prependlocal\n")
    assert selected()["plan"] == yaml.safe_load(shared.read_text())["vlsi.inputs.io_manifest"][0]["plan"]

    # A stale explicit path must fail even when the current CONFIG has its own plan.
    local = Project(base)
    local.evaluate({"N1": "nc_0", "E1": "foo"}, build=True)
    override.write_text("technology.sky130.io_design: missing-design.yml\n")
    with pytest.raises(FileNotFoundError, match="missing-design.yml"):
        selected()
    original = selected(shared)
    for value in ("null", "''"):
        override.write_text(f"technology.sky130.io_design: {value}\n")
        assert selected()["plan"] != original["plan"]

    override.write_text(f"technology.sky130.io_design: {shared}\n")
    changed = json.loads(source.read_text())
    changed["vlsi.inputs.io_manifest"][0]["pins"][0]["name"] = "different_signal"
    source.write_text(json.dumps(changed))
    with pytest.raises(ValueError, match="different pins"):
        selected()


def test_sky130_block_skips_planner_and_replaces_stale_plan(project, tmp_path):
    from stage_io import planner_config

    source = project.adapter.source
    cfg = json.loads(source.read_text())
    pins = cfg["vlsi.inputs.io_manifest"][0]["pins"]
    del pins[0]["io_cell"]
    source.write_text(json.dumps(cfg))
    with pytest.raises(ValueError, match="Mixed physical and generic"):
        planner_config(project.path, source)

    for pin in pins:
        pin.pop("io_cell", None)
    source.write_text(json.dumps(cfg))
    missing = tmp_path / "missing.yml"
    assert planner_config(missing, source) == cfg
    assert planner_config(missing, source, missing) == cfg
    with pytest.raises(ValueError, match="no physical pads"):
        Project(project.path)


def test_sky130_cadence_hooks_follow_inventory(project):
    driver = ROOT.parent / "hammer-driver-cadence"
    if not driver.exists():
        pytest.skip("Requires adjacent Chipyard Cadence driver")
    hooks = runpy.run_path(str(driver))
    cfg = json.loads(project.adapter.source.read_text())
    pins = cfg["vlsi.inputs.io_manifest"][0]["pins"]
    cfg["technology.sky130.use_io_cells"] = False
    tcl = []
    tool = SimpleNamespace(get_setting=cfg.__getitem__, append=tcl.append)
    assert hooks["donttouch_iocells"](tool) and tcl
    with pytest.raises(ValueError, match="explicit IO plan"):
        hooks["chiptop_io_plan"](tool)

    del pins[0]["io_cell"]
    with pytest.raises(ValueError, match="Mixed physical and generic"):
        hooks["use_io_cells"](SimpleNamespace(get_setting=cfg.__getitem__))
    for pin in pins:
        pin.pop("io_cell", None)
    cfg["technology.sky130.use_io_cells"] = True
    tcl.clear()
    block = SimpleNamespace(get_setting=cfg.__getitem__, append=tcl.append,
                            logger=SimpleNamespace(info=lambda _: None),
                            place_pins=lambda: tcl.append("place_pins") or True)
    assert hooks["donttouch_iocells"](block)
    assert hooks["efabless_ring_io"](block)
    assert hooks["assign_chiptop_io_pins"](block)
    assert tcl == ["place_pins"]


@pytest.mark.parametrize("bad", [{"S1": "foo"}, {"N1": "bar"}, {"N2": "foo"}, {"E1": []}])
def test_invalid_edits_never_publish(project, bad):
    project.evaluate(build=True)
    files = {p: p.read_bytes() for p in project.output.iterdir()}
    with pytest.raises(ValueError):
        project.evaluate(bad, build=True)
    assert not project.edits.exists()
    assert all(p.read_bytes() == data for p, data in files.items())


def test_adapter_and_manifest_errors(project):
    project.adapter.source.write_text(json.dumps([{"name": "other"}]))
    with pytest.raises(PlannerError, match="io_manifest"):
        Project(project.path)
    project.path.write_text("vlsi.core.technology: hammer.technology.missing_example_plugin\n")
    with pytest.raises(PlannerError, match="Cannot load Hammer technology"):
        Project(project.path)


@pytest.fixture(params=["example-sky130-cadence.yml", "example-sky130-larger-cadence.yml"])
def local_project(tmp_path, monkeypatch, request):
    vlsi = ROOT.parent
    driver = vlsi / "hammer-driver-cadence"
    config = vlsi / request.param
    if not driver.exists() or not config.exists():
        pytest.skip("Requires adjacent Chipyard Cadence driver and floorplan")
    design = "chipyard.harness.TestHarness.Sky130ShuttleConfig"
    manifest = vlsi / "generated-src" / design / (design + ".io.hammer.json")
    if not manifest.exists():
        pytest.skip("Run make CONFIG=Sky130ShuttleConfig io-config for the local PDK test")
    monkeypatch.chdir(vlsi)  # The Cadence configs transclude ./sky130.cpf
    monkeypatch.setenv("HAMMER_IO_MANIFEST", str(manifest))
    try:
        project = Project(config, tmp_path / "out")
    except FileNotFoundError as e:
        if str(e.filename).endswith(".lef"):
            pytest.skip(f"Requires local PDK file {e.filename}")
        raise
    return project, driver


def test_local_cadence_driver(local_project):
    project, driver = local_project
    base = project.evaluate()
    die = next(c for c in project.adapter.cfg["vlsi.inputs.placement_constraints"] if c["type"] == "toplevel")
    assert (base["width"], base["height"]) == (die["width"], die["height"])
    pads = len(project.adapter.manifest["pins"])
    assert len(base["cells"]) == pads + 4 + 1  # corners and POR tap
    ring = base["power_ring"]
    assert [t["net"] for t in ring["tracks"]] == ["VDD", "VSS"]
    assert {s: e["clearance"] for s, e in ring["edges"].items()} == dict(
        N=7.115, S=7.115, E=4.815, W=4.815)
    assert "guard_side" not in base["supply_fields"]
    assert all("guard_side" not in m for m in base["supply_masters"])
    assert sum(c["kind"] == "pad" for c in base["cells"]) == pads
    footprints = {m["name"] for m in base["supply_masters"] if "bond" not in m}
    assert all(("bond" in c) == (c["master"] not in footprints) for c in base["cells"] if c["kind"] == "pad")
    assert not next(c for c in base["cells"] if c["name"] == "reset")["movable"]
    a = next(c for c in base["cells"] if c["movable"] and c["direction"] == "output")
    b = next(c for c in base["cells"] if c["movable"] and c["direction"] == "unused"
             and c["side"] != a["side"])
    regular, ten, five, one, tie = base["filler_catalog"]
    tap = next(c for c in base["cells"] if c["instance"] == "IO_FILLER_POR_TAP")
    assert tap["master"] == regular
    edits = {"fixed": [dict(base["fixed_fillers"][0], master=tie)],
             "E2:before": [regular, tie, five], "W2:after": [regular, ten],
             "automatic": [ten, tie, five, one]}
    swaps = {a["slot"]: b["name"], b["slot"]: a["name"]}
    updated = project.evaluate(swaps, build=True, fillers=edits)
    for view in (base, updated):
        assert all(g["end"] - g["start"] >= 1 and g["remaining"] == 0 for g in view["gaps"])
    new_tap = next(c for c in updated["cells"] if c["instance"] == "IO_FILLER_POR_TAP")
    assert new_tap["box"] == tap["box"] and new_tap["master"] == edits["fixed"][0]["master"]
    reopened = Project(project.path, project.output).evaluate()
    assert reopened["built"] and reopened["fillers"] == edits and reopened["assignments"] == swaps
    db = HammerDatabase()
    db.update_technology(*load_config_from_defaults("hammer.technology.sky130", types=True))
    overlay = project.output / "io-design.yml"
    db.update_project([load_config_from_string(p.read_text(), True, str(p.parent))
                       for p in [project.path, overlay]])
    assert "plan" in db.get_setting("vlsi.inputs.io_manifest")[0]
    assert db.get_setting("vlsi.inputs.bumps_mode") == "empty"
    tool = SimpleNamespace(top_module="ChipTop", get_setting=db.get_setting,
                           technology=SimpleNamespace(read_libs=lambda *_: project.adapter.ctx.lef_files))
    hooks = runpy.run_path(str(driver))
    assert hooks["chiptop_io_fillers"](tool) == edits["automatic"]
    assert base["filler_sites"]["automatic"]["default"] == [regular, ten, five, one]
    plan = hooks["chiptop_io_plan"](tool)
    assert plan.render() == (project.output / "ChipTop.refined.io").read_text()
    assert plan.render() != project.adapter.plan.render()
    assert set(plan.signal_nets()) == set(project.adapter.plan.signal_nets())
    assert len(plan.signal_nets()) == 18

    # The east offsets decrease away from the pad. The west offsets increase.
    slots = {e.data["slot"]: e for e in plan.entries if e.data["slot"]}
    anchored = {e.data["anchor"]: e for e in plan.entries if e.kind == "filler"}
    for key in ("E2:before", "W2:after"):
        anchor, direction = key.split(":")
        previous = slots[anchor]
        for master in edits[key]:
            item = anchored[anchor]
            assert item.data["io_cell"] == master
            if direction == "before":
                assert item.offset + item.width == previous.offset
            else:
                assert item.offset == previous.offset + previous.width
            anchor, previous = item.name, item


def test_designer_controls_filler_choices(local_project):
    project, _ = local_project
    regular, ten, five, one, tie = project.evaluate()["filler_catalog"]
    # Attach a filler, then ensure bad edits cannot overwrite the result.
    view = project.evaluate(fillers={"S4:before": [tie]}, build=True)
    assert any(c.get("filler_site") == "S4:before" for c in view["cells"])
    for site in ("E2:before", "W2:after"):
        for choice in ([], [tie]):
            changed = project.evaluate(fillers={site: choice})
            assert changed["supply_warnings"] == view["supply_warnings"]
    changes = {"fixed": [], "automatic": [], "S2:after": []}
    edited = project.evaluate(fillers=changes)
    assert not any(c["instance"] in {"IO_FILLER_POR_TAP", "IO_FILLER_RESET_TAP"} for c in edited["cells"])
    assert all(not g["runs"] for g in edited["gaps"])
    for bad in ({"fixed": [{}]}, {"automatic": [tie, tie]},
                {"W2:after": ["unknown"]}, {"unknown:before": [five]}):
        with pytest.raises(ValueError):
            project.evaluate(fillers=bad, build=True)
    saved = project.evaluate()
    assert saved["built"] and saved["fillers"] == {"S4:before": [tie]}
    restored = project.evaluate({}, fillers={}, build=True)
    assert not restored["fillers"]
    assert (project.output / "ChipTop.refined.io").read_text() == project.adapter.plan.render()


def test_hammer_overlay_controls_bond_discovery(project):
    path = project.path
    manifest = dict(project.adapter.manifest, bond_layer="RDL", bond_pins=["*_WIRE"], gpio_cells=[])
    (path.parent / "overlay.yml").write_text(yaml.safe_dump({"vlsi.inputs.io_manifest": [manifest]}))
    path.write_text("io-planner.hammer_configs: [hammer.yml, overlay.yml]\n")
    with pytest.raises(ValueError, match="expected one RDL bond shape"):
        Project(path)
    lef = path.parent / "cells.lef"
    lef.write_text(lef.read_text().replace("met5", "RDL").replace("PAD", "CUSTOM_WIRE"))
    view = Project(path).evaluate()
    assert view["layer"] == "RDL"
    assert {c["pin"] for c in view["cells"] if "pin" in c} == {"CUSTOM_WIRE"}
    assert not any(c["movable"] for c in view["cells"])


def test_sheet_swaps_and_exports(local_project):
    project, _ = local_project
    ground = dict(name="test_ground", rail="VSS", domain="core", direction="ground",
                  width_um=75, height_um=197.965)
    base = project.evaluate(master_edits=[ground])
    a, b = [c for c in base["cells"] if c["movable"] and c["direction"] == "unused"][:2]
    gpio = a["master"]
    pin = dict(name="led[3]", direction="output", instance="", master=gpio)
    master = next(m for m, d in base["pad_catalog"].items() if d["directions"] == ["ground"])
    pad = dict(name="return_pin", direction="ground", master=master, instance="clamp_test")
    spare = next(c["slot"] for c in base["cells"] if c["movable"] and c not in (a, b))
    rows = {a["slot"]: pin, spare: pad}
    rows["N14"] = dict(pin, name="extra", instance="extra/iocell")
    swap = {a["slot"]: b["name"], b["slot"]: pin["name"]}
    edits = {"automatic": list(base["filler_catalog"])[1:4]}
    view = project.evaluate(swap, fillers=edits, pads=rows, master_edits=[ground], build=True)
    assert view["pads"][a["slot"]]["instance"] == "iocell_led_3/iocell"
    cells = {c["slot"]: c for c in view["cells"] if c["slot"]}
    assert cells[b["slot"]]["name"] == pin["name"]
    assert cells[spare]["master"] == master and not cells[spare]["movable"]
    assert cells[spare]["direction"] == "ground"
    assert cells["N14"]["added"] and "N14:before" in view["filler_sites"]
    for gap in view["gaps"]:
        assert gap["end"] - gap["start"] == pytest.approx(
            gap["remaining"] + sum(r["width"] * r["count"] for r in gap["runs"]))
        assert gap["remaining"] == 0
    reopened = Project(project.path, project.output).evaluate()
    assert reopened["built"] and reopened["cells"] == view["cells"]
    assert reopened["assignments"] == swap and reopened["fillers"] == edits
    manifest = yaml.safe_load((project.output / "io-design.yml").read_text())["vlsi.inputs.io_manifest"][0]
    slots = {row["slot"]: row for row in manifest["plan"] if "slot" in row}
    assert slots[spare]["io_cell"] == master
    assert slots[b["slot"]]["name"] == pin["name"]
    assert 'name = "iocell_led_3/iocell"' in (project.output / "ChipTop.refined.io").read_text()
    reset = next(c["slot"] for c in base["cells"] if c["name"] == "reset")
    for bad in ({reset: pin}, {a["slot"]: dict(pin, master="not_a_pad")},
                {spare: dict(pad, direction="input")}, {a["slot"]: dict(pin, name=b["name"])},
                {a["slot"]: dict(pin, instance=b["instance"])}, {a["slot"]: {}}):
        with pytest.raises(ValueError):
            project.evaluate({}, pads=bad, fillers={}, master_edits=[ground], build=True)
    assert project.evaluate()["built"]
    assert project.evaluate({}, fillers={}, pads={}, build=True)["cells"] == base["cells"]


def test_fixed_pad_sites_reject_additions(project):
    manifest = project.adapter.manifest
    manifest["layout"] = "fixed"
    for row in manifest["sites"]:
        if "slot" in row:
            row["offset_um"] = 20
    project.adapter.source.write_text(json.dumps(manifest))
    fixed = Project(project.path, project.output)
    pin = dict(name="extra", direction="output", instance="", master="gpio")
    with pytest.raises(ValueError, match="fixed"):
        fixed.evaluate(pads={"N2": pin})


def test_sheet_checks_manifest_and_duplicate_names(project):
    pin = dict(name="test", master="gpio", direction="input", instance="")
    view = project.evaluate(pads={"E1": pin})
    assert "nc_0" in view["design_warning"]
    assert not project.edits.exists()
    with pytest.raises(ValueError, match="exactly once"):
        project.evaluate(pads={"E1": dict(pin, name="foo")})


def test_reelaboration_updates_sheet(project):
    m = project.adapter.manifest
    m["pins"][0].update(name="spi[3]", instance="custom/spi_3", direction="output")
    project.adapter.source.write_text(json.dumps(m))
    view = Project(project.path).evaluate()
    cells = {c["slot"]: c for c in view["cells"]}
    assert cells["N1"]["name"] == "spi[3]"
    assert cells["N1"]["instance"] == "custom/spi_3"
    assert cells["N1"]["direction"] == "output"
    assert cells["W1"]["name"] == "bar"
    assert not view["design_warning"]
    m["pins"].append(dict(m["pins"][0], name="extra", instance="custom/extra"))
    project.adapter.source.write_text(json.dumps(m))
    with pytest.raises(ValueError, match="No free gpio site"):
        Project(project.path)
    m["pins"].append(m["pins"][0])
    project.adapter.source.write_text(json.dumps(m))
    with pytest.raises(PlannerError, match="Duplicate IO pin"):
        Project(project.path)

def test_scl_draft_reserves_por_without_changing_inventory(local_project):
    fresh, driver = local_project
    view = fresh.evaluate()
    inventory = json.loads(fresh.adapter.source.read_text())["vlsi.inputs.io_manifest"][0]
    assert set(inventory) == {"pins"}
    assert {c["instance"] for c in view["cells"] if c["kind"] == "pad"} == {
        pin["instance"] for pin in inventory["pins"]}
    x = view["width"] - 324
    tap, = view["fixed_fillers"]
    assert tap["instance"] == "IO_FILLER_POR_TAP" and tap["side"] == "S"
    assert float(tap["offset_um"]) == x
    cell, = [c for c in view["cells"] if c["kind"] == "filler"]
    assert cell["box"] == [x, 0, x + 20, 197.965] and cell["orient"] == "R180"
    priority = view["filler_sites"]["automatic"]["default"]
    assert [view["filler_codes"][m] for m in priority] == ["20", "10", "5", "1"]
    assert all(gap["runs"] and gap["remaining"] == 0 for gap in view["gaps"])
    hooks = runpy.run_path(str(driver))
    tool = SimpleNamespace(get_setting=lambda _: [inventory])
    assert not hooks["has_io_tap"](tool, "IO_FILLER_POR_TAP")
    with pytest.raises(ValueError, match="explicit IO plan"):
        hooks["chiptop_io_plan"](tool)
    master = next(iter(view["filler_catalog"]))
    fixed = dict(instance="MY_TAP", side="N", offset_um="500", master=master)
    changes = {"fixed": [fixed], "N1:after": [master]}
    # A saved explicit list overrides the default, including deliberately removed taps.
    edited = fresh.evaluate(fillers=changes, build=True)
    assert "IO_FILLER_POR_TAP" in edited["design_warning"]
    assert Project(fresh.path, fresh.output).evaluate()["fillers"] == changes
    snapshot = yaml.safe_load((fresh.output / "io-design.yml").read_text())["vlsi.inputs.io_manifest"][0]
    assert snapshot["automatic"] == priority
    assert "sites" not in snapshot
    with pytest.raises(ValueError, match="different die dimensions"):
        hooks["manifest_plan"](dict(snapshot, die_um=[1, 2]), fresh.adapter.ctx)
    tcl = []
    cfg = {"vlsi.inputs.io_manifest": [snapshot],
           "vlsi.inputs.placement_constraints": [dict(path="ChipTop", type="toplevel",
                                                      width=view["width"], height=view["height"])],
           "technology.sky130.sky130A": ""}
    tool = SimpleNamespace(get_setting=cfg.__getitem__, top_module="ChipTop", append=tcl.append,
                           run_dir=fresh.output, logger=SimpleNamespace(info=lambda _: None),
                           get_independent_power_nets=lambda: [SimpleNamespace(name="VDD")],
                           get_independent_ground_nets=lambda: [SimpleNamespace(name="VSS")],
                           technology=SimpleNamespace(read_libs=lambda *_: fresh.adapter.ctx.lef_files))
    assert hooks["efabless_ring_io"](tool)
    assert "add_rings -follow io -layer met5 -nets { VDD VSS } -offset 5 -width 13 -spacing 3" in " ".join(tcl)
    for hook in ("place_reset_level_shifter", "place_por", "route_por_power", "route_reset_level_shifter_power"):
        assert hooks[hook](tool)
    assert "MY_TAP" in " ".join(tcl)
    assert " ".join(tcl).count("add_io_fillers") == 4
    assert "set io_fillers {" + " ".join(priority) + "}" in tcl
    assert "IO_FILLER_POR_TAP" not in " ".join(tcl)
    assert "IO_FILLER_RESET_TAP" not in " ".join(tcl)
    assert any(r.get("instance") == "MY_TAP" for r in snapshot["plan"])
    tcl.clear()
    snapshot["automatic"] = []
    assert hooks["efabless_ring_io"](tool)
    assert "add_io_fillers" not in " ".join(tcl)
    for bad in [dict(fixed, offset_um="500.5"), dict(fixed, master="unknown"), dict(fixed, side="x")]:
        with pytest.raises(ValueError):
            fresh.evaluate(fillers={"fixed": [bad]})


def test_split_and_regroup_estimated_filler(local_project):
    project, _ = local_project
    base = project.evaluate()
    codes = {code: master for master, code in base["filler_codes"].items()}
    gap = next(g for g in base["gaps"] if g["side"] == "E" and g["runs"][0]["width"] == 20)
    start = int(gap["start"])

    def replace(widths):
        offset, rows = start, []
        for width in widths:
            rows.append(dict(instance=f"slice_{offset}", side="E", offset_um=str(offset),
                             master=codes[str(width)], in_gap="yes"))
            offset += width
        updated = project.evaluate(fillers={"fixed": base["fixed_fillers"] + rows}, build=True)
        original = {c["instance"]: c["box"] for c in base["cells"]}
        assert all(c["box"] == original[c["instance"]] for c in updated["cells"] if c["instance"] in original)
        assert len(updated["cells"]) == len(original) + len(rows)
        assert updated["filler_sites"]["automatic"] == base["filler_sites"]["automatic"]
        assert project.evaluate()["built"]
        snapshot = yaml.safe_load((project.output / "io-design.yml").read_text())["vlsi.inputs.io_manifest"][0]
        from hammer.technology.sky130.io_plan import manifest_plan
        assert manifest_plan(snapshot, project.adapter.ctx).render() == (project.output / "ChipTop.refined.io").read_text()
    replace([1]*20)
    replace([5, 10] + [1]*5)
    with pytest.raises(ValueError, match="overlapping"):
        replace([20] * (int(gap["end"] - start) // 20 + 1))


def test_supply_draft_without_cpf_or_ir_setup(project):
    assert project.evaluate()["supply_rails"] == {}
    masters = [dict(name="vendor__A", rail="VCCD", direction="power", domain="core", clamp="LVC",
                    width_um=10, height_um=20, pin="B", bond=[1, 13, 5, 17]),
               dict(name="returnX", rail="VSSD", direction="ground", domain="core", clamp="HVC",
                    width_um=10, height_um=20)]
    base = project.evaluate(master_edits=masters)
    assert set(base["supply_rails"]) == {"VCCD", "VSSD"}
    assert project.evaluate()["supply_masters"] == []
    assert all(not v["net"] for v in base["supply_rails"].values())
    targets = {"VCCD": dict(count=4, master="vendor__A"),
               "VSSD": dict(peak_ma="37.5", limit_ma="10", master="returnX")}
    request = dict(edges=list("NESW"), pair=True, targets=targets)
    proposal = project.evaluate(supply_request=request, master_edits=masters)
    assert not project.output.exists()
    assert len(proposal["pads"]) == 8
    assert not proposal["fillers"]
    for side in "NESW":
        pair = sorted([c for c in proposal["cells"] if c["side"] == side and c.get("added")],
                      key=lambda c: c["order"])
        assert [c["direction"] for c in pair] == ["power", "ground"]
        assert pair[1]["order"] == pair[0]["order"] + 1
    with pytest.raises(ValueError, match="already met"):
        project.evaluate(pads=proposal["pads"], supply_request=request, master_edits=masters)
    with pytest.raises(ValueError, match="Preview"):
        project.evaluate(supply_request=request, build=True)
    with pytest.raises(ValueError, match="invalid IO cell"):
        project.evaluate(pads=proposal["pads"], master_edits=[])
    updated = project.evaluate(pads=proposal["pads"], build=True, master_edits=masters)
    exported = yaml.safe_load((project.output / "io-design.yml").read_text())["vlsi.inputs.io_manifest"][0]
    assert exported["supply_masters"] == masters
    # Reopen the Hammer snapshot without the sidecar or any supply LEFs.
    overlay = project.output / "io-design.yml"
    config = project.path.parent / "reopened.yml"
    config.write_text(yaml.safe_dump({"io-planner.hammer_configs": ["hammer.yml", str(overlay)]}))
    reopened = Project(config, project.output)
    assert reopened.evaluate()["supply_masters"] == masters
    assert reopened.adapter.plan.render() == (project.output / "ChipTop.refined.io").read_text()
    assert all(("bond" in c) == (c["rail"] == "VCCD") for c in updated["cells"] if c.get("added"))
    assert updated["cells"] == proposal["cells"] == Project(project.path, project.output).evaluate()["cells"]
    original = (project.output / "ChipTop.refined.io").read_bytes()
    assert original.count(b'clamp_') == 9
    changed = {k: dict(v) for k, v in proposal["pads"].items()}
    changed["N3"]["position"] = 3
    manual = project.evaluate(pads=changed)
    assert next(c["order"] for c in manual["cells"] if c["slot"] == "N3") == 3
    assert any("isolated" in s for s in manual["supply_warnings"])
    with pytest.raises(ValueError, match="duplicate position"):
        project.evaluate(pads=dict(changed, N2=dict(changed["N2"], position=3)), build=True)
    assert (project.output / "ChipTop.refined.io").read_bytes() == original
    extra = dict(edges=["W"], pair=False, targets={"VCCD": dict(targets["VCCD"], count=5)})
    addition = project.evaluate(pads=proposal["pads"], supply_request=extra)
    assert set(addition["pads"]) - set(proposal["pads"]) == {"W4"}


def test_sky130_rail_hints():
    from hammer.technology.sky130.io_planner import plugin
    from io_supplies import net_hints
    assert net_hints({"vlsi.inputs.supplies.power": [dict(name="CORE", pins=["VCCD"])]}) == {"VCCD": "CORE"}
    assert net_hints({"vlsi.inputs.power_spec_type": "cpf", "vlsi.inputs.power_spec_contents":
                      "create_global_connection -domain IO -net VSS -pins { VSSIO VSSD }"}, plugin.cpf_io_domain) == {"VSSIO": "VSS", "VSSD": "VSS"}


def test_retired_filler_metadata_is_ignored(project):
    m = dict(name="custom", domain="core", direction="power", rail="VDD", width_um=10, height_um=20)
    old = dict(m, guard_side="right")
    project.edits.write_text(yaml.safe_dump(dict(assignments={}, master_edits=[old])))
    saved = project.evaluate(build=True)
    assert saved["supply_masters"] == [m]
    assert "guard_side" not in project.edits.read_text()
    assert "guard_side" not in (project.output / "io-design.yml").read_text()


@pytest.mark.parametrize("value", [dict(count=-1), dict(count=1.2), dict(peak_ma="10", limit_ma="0"),
                                   dict(peak_ma="NaN", limit_ma="5"), dict(peak_ma="1")])
def test_supply_count_validation(value):
    from supply_plan import target_count
    with pytest.raises(ValueError):
        target_count(value)
    assert target_count(dict(peak_ma="2.1", limit_ma="0.3")) == 7


def test_supply_catalog_validation_and_persistence(project):
    m = dict(name="M", rail="A", domain="core", direction="power", width_um=10, height_um=20)
    for invalid in ([m, m], [dict(m, name="gpio")], [dict(m, name="corner")],
                    [dict(m, width_um="NaN")], [dict(m, width_um=0)], [dict(m, clamp="UNKNOWN")],
                    [dict(m, pin="P", bond=[0, 0, 11, 11])], [dict(m, domain="bad")],
                    [m, dict(m, name="other", direction="ground")]):
        with pytest.raises(ValueError):
            project.evaluate(master_edits=invalid, build=True)
    assert not project.edits.exists()
    variants = [m, dict(m, name="other_pad", clamp="HVC")]
    project.evaluate(master_edits=variants, build=True)
    saved = project.evaluate()
    assert saved["supply_rails"]["A"]["masters"] == ["M", "other_pad"]
    assert saved["supply_masters"] == variants
    project.evaluate(master_edits=[], build=True)
    assert project.evaluate()["supply_masters"] == []


def test_supply_catalog_ignores_library_names_and_sizes(project):
    with (project.path.parent / "cells.lef").open("a") as stream:
        stream.write("MACRO lib__guess_clamped3_pad\n SIZE invalid BY invalid ;\nEND lib__guess_clamped3_pad\n")
    project = Project(project.path, project.output)
    assert project.evaluate()["supply_masters"] == []
    master = dict(name="lib__guess_clamped3_pad", rail="BASE", domain="io", direction="ground",
                  width_um=12, height_um=20)
    row = dict(name="base", master=master["name"], direction="ground", instance="base_pad")
    view = project.evaluate(master_edits=[master], pads={"N2": row})
    pad = next(c for c in view["cells"] if c["instance"] == "base_pad")
    assert pad["rail"] == "BASE" and pad["box"][2] - pad["box"][0] == 12
    assert not pad["variant"] and "guard_side" not in pad


def test_supply_csv_minimal_template_and_export(project):
    from supply_csv import export_masters, import_masters
    adapter = project.adapter
    header = export_masters(adapter, [])
    assert header == "name,rail,domain,direction,width_um,height_um\r\n"
    text = header + "A,VDD,core,power,10,20\r\nB,VSS,core,ground,10,20\r\n"
    masters = import_masters(adapter, text, [])
    masters[0].update(clamp="", variant="")
    assert export_masters(adapter, masters) == text
    masters[1]["clamp"] = "LVC"
    assert export_masters(adapter, masters) == (
        "name,rail,domain,direction,width_um,height_um,clamp\r\n"
        "A,VDD,core,power,10,20,\r\nB,VSS,core,ground,10,20,LVC\r\n")


def test_supply_csv_rail_roles(project):
    from supply_csv import import_masters
    text = """name,rail,domain,direction,width_um,height_um
A,vdd_core,core,power,10,20
B,vdd_io,io,power,10,20
C,vssd,core,ground,10,20
D,vssio,io,ground,10,20
"""
    with pytest.raises(ValueError, match="invalid direction 'inout'.*'power' or 'ground'"):
        import_masters(project.adapter, text.replace(",power,", ",inout,"), [])
    with pytest.raises(ValueError, match="invalid domain 'bad'.*core, io, analog"):
        import_masters(project.adapter, text.replace(",core,", ",bad,"), [])
    masters = import_masters(project.adapter, text, [])
    rails = project.evaluate(master_edits=masters)["supply_rails"]
    assert {name: (r["group"], r["direction"]) for name, r in rails.items()} == {
        "vdd_core": ("core", "power"), "vdd_io": ("io", "power"),
        "vssd": ("core", "ground"), "vssio": ("io", "ground"),
    }


def test_supply_csv_round_trip(project):
    from supply_csv import export_masters, import_masters
    adapter = project.adapter
    header = ("name,rail,domain,direction,width_um,height_um,clamp,variant,pin,"
              "bond_x_min_um,bond_y_min_um,bond_x_max_um,bond_y_max_um\r\n")
    text = (header + 'A,VDD,core,power,10,20,LVC,"A, ""quoted""",P,2,3,6,9\r\n'
            'B,VSS,core,ground,10,20,,,,,,,\r\n')
    masters = import_masters(adapter, "\ufeff" + text + "\r\n", [])
    assert masters[0]["bond"] == ["2", "3", "6", "9"]
    assert masters[0]["variant"] == 'A, "quoted"'
    assert "pin" not in masters[1] and "bond" not in masters[1]
    assert export_masters(adapter, masters) == text
    assert not project.edits.exists()
    assert project.evaluate(master_edits=masters, build=True)["supply_masters"] == masters
    assert export_masters(adapter, project.evaluate()["supply_masters"]) == text


def test_supply_csv_append_is_atomic(project):
    from supply_csv import import_masters
    header = "rail,name,domain,direction,height_um,width_um\n"
    row = "VDD,X,core,power,20,10\n"
    first = import_masters(project.adapter, header + row, [])
    assert first[0]["width_um"] == "10"
    for bad in (header, header + row, header + "VSS,Y,core,ground,20\n",
                header + 'VSS,"unterminated,core,ground,20,10\n',
                header.replace("name", "rail") + row, header.replace("name", "id") + row,
                header + "VSS,Y,core,ground,20,10\nVSS,Z,core,ground,20,0\n",
                header.strip() + ",pin\nVSS,Y,core,ground,20,10,PAD\n"):
        with pytest.raises(ValueError):
            import_masters(project.adapter, bad, first)
    assert len(first) == 1 and not project.edits.exists()


def test_shipped_sky130_plan(local_project, tmp_path):
    fresh, _ = local_project
    large = fresh.path.name == "example-sky130-larger-cadence.yml"
    project = ROOT / "design" / ("sky130-larger.yml" if large else "sky130-caravel.yml")
    config = yaml.safe_load(project.read_text())
    assert (project.parent / config["io-planner.hammer_configs"][0]).resolve() == fresh.path
    # Isolate any local *.slots.yml edits from the shipped plan.
    config["io-planner.hammer_configs"] = [str(fresh.path)]
    path = tmp_path / project.name
    path.write_text(yaml.safe_dump(config))
    preset = Project(path, tmp_path / "preset")
    view = preset.evaluate(build=True)
    assert not view["design_warning"]
    pads = [c for c in view["cells"] if c["kind"] == "pad"]
    assert len(pads) == (166 if large else 63)
    assert set(preset.adapter.plan.signal_nets()) == set(fresh.adapter.plan.signal_nets())
    assert {"IO_FILLER_POR_TAP", "IO_FILLER_RESET_TAP"} <= {c["instance"] for c in view["cells"]}
    if not large:
        sites = {r["slot"]: r["offset_um"] for r in config["io-planner.wirebond"]["sites"] if "slot" in r}
        assert len(sites) == len(pads) and sites["N1"] == "381"
