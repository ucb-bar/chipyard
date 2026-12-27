"""Run the emitted SKY130 placement Tcl against a small Innovus database stub."""
from pathlib import Path
import runpy
import shutil
import subprocess
from types import SimpleNamespace

import pytest


@pytest.fixture
def driver():
    path = Path(__file__).resolve().parents[2] / "hammer-driver-cadence"
    if not path.exists() or not shutil.which("tclsh"):
        pytest.skip("Requires Chipyard's Cadence driver and tclsh")
    return runpy.run_path(str(path))


def run_tcl(tmp_path, script):
    path = tmp_path / "placement.tcl"
    path.write_text(script)
    return subprocess.run(["tclsh", path], cwd=tmp_path, capture_output=True, text=True)


@pytest.mark.parametrize("width,tap,x", [(3588, 3264, "3281.640"), (10000, 9676, "9693.640")])
def test_die_relative_por(driver, tmp_path, width, tap, x):
    pin = dict(name="foo", instance="iocell_foo", role="gpio", direction="input", io_cell="gpio")
    cfg = {"vlsi.inputs.io_manifest": [{"pins": [pin],
                                       "plan": [{"kind": "filler", "name": "IO_FILLER_POR_TAP"}]}],
           "vlsi.inputs.placement_constraints": [dict(type="toplevel", path="ChipTop", width=width,
                                                      margins=dict(right=350, bottom=400))]}
    tcl = []
    tool = SimpleNamespace(top_module="ChipTop", get_setting=cfg.__getitem__, append=tcl.append)
    assert driver["place_por"](tool)
    script = r"""
proc get_db {object attr} {
    switch -- $object {
        insts {return $attr}
        IO_FILLER_POR_TAP {
            if {$attr eq ".orient"} {return r180}
            return [list [list $::tap 0 [expr {$::tap + 20}] 197.965]]
        }
        por {
            if {$attr eq ".location"} {return [list $::placed]}
            if {$attr eq ".place_status"} {return fixed}
            if {$attr eq ".bbox"} {return {}}
        }
    }
    error "Unexpected database query $object $attr"
}
proc place_inst {inst xy orient status} {
    set ::placed $xy
    puts [format "%s %.3f %.3f %s %s" $inst {*}$xy $orient $status]
}
proc create_place_halo args {}
proc create_route_halo args {}
""" + "\n".join(tcl)
    result = run_tcl(tmp_path, f"set tap {tap}\n" + script)
    assert result.returncode == 0, result.stderr
    assert f"por {x} 245.960 mx -fixed" in result.stdout
    moved = run_tcl(tmp_path, f"set tap {tap + 1}\n" + script)
    assert moved.returncode and "IO_FILLER_POR_TAP" in moved.stderr
    assert "mx -fixed" not in moved.stdout


@pytest.mark.parametrize("cached", [True, False])
@pytest.mark.parametrize("present", [True, False])
def test_sram_placement_guard(driver, tmp_path, cached, present):
    tcl = []
    constraints = [dict(type="hardmacro", path="ChipTop/macro")] if cached else []
    tool = SimpleNamespace(run_dir=tmp_path, top_module="ChipTop", get_setting=lambda _: constraints,
                           append=tcl.append)
    hook = driver["place_sram_macros"]
    hook.__globals__["sram_macro_channel_plan"] = lambda _: dict(
        minimum_x=45, minimum_y=42, halo=8.28, width=1, spacing=1, pair_span=3, pitch=4)
    assert hook(tool)
    if not present:
        for step in ("unplace_std_cells_pre_power_straps", "narrow_sram_pg_blockages",
                     "replace_std_cells_post_power_straps"):
            assert driver[step](tool)
    script = r"""
proc get_db {object args} {
    if {$object eq "insts"} {return $::srams}
    if {$object eq "sram"} {
        switch -- [lindex $args 0] {
            .location {return {{10 20}}}
            .name {return sram}
            .orient {return r0}
            default {return 1}
        }
    }
    return {}
}
proc set_db {objs args} {
    if {![llength $objs]} {error "set_db on empty selection"}
    puts "updated $objs $args"
}
proc place_design args {puts "called place_design"}
proc place_macro_detail args {}
proc set_macro_place_constraint args {}
proc create_route_halo args {}
proc create_place_halo args {}
proc create_route_blockage args {}
proc write_def_by_section args {}
proc check_floorplan args {}
""" + "\n".join(tcl) + '\nputs "continued"\n'
    result = run_tcl(tmp_path, ("set srams sram\n" if present else "set srams {}\n") + script)
    assert result.returncode == 0, result.stderr
    assert "continued" in result.stdout
    assert ("called place_design" in result.stdout) == (present and not cached)
    assert ("updated sram .place_status fixed" in result.stdout) == present
    assert (tmp_path / "sram_macro_placement.yml").exists() == (present and not cached)
