.. _tutorial:

ASAP7 Tutorial
==============

Use ``make tech_name=asap7`` to run TinyRocketConfig ChipTop through Cadence
Genus and Innovus. This selects ``hammer-driver-asap7``, ``example-tools.yml``
and ``example-asap7.yml``. The default target for ASAP7 ends after place and
route. Omitting ``tech_name=asap7`` selects Sky130.

Setup
-----

Start in the Chipyard root with the Chipyard environment and Hammer installed.
The ASAP7 technology, SRAM compiler, Genus and Innovus plugins are part of
Hammer. Check that the active Python environment points to the expected
plugin and includes ``bsdtar`` and the Hammer GDS scaler.

.. code-block:: shell

    source env.sh
    cd vlsi
    python3 -c 'import hammer.technology.asap7 as tech; print(tech.__file__)'
    command -v bsdtar asap7_gds_scale

The driver uses ``/scratch/asap7`` by default. If you need a new checkout,
download the `ASAP7 PDK and standard cells <https://github.com/The-OpenROAD-Project/asap7>`__.
Hammer uses PDK 1.7 and **version 28** of the 7.5-track cells. Both are
submodules, so a source archive of the parent repository alone is insufficient.

.. code-block:: shell

    git clone --depth 1 https://github.com/The-OpenROAD-Project/asap7.git /scratch/asap7
    git -C /scratch/asap7 submodule update --init --depth 1 asap7_pdk_r1p7 asap7sc7p5t_28

For a checkout elsewhere, set ``ASAP7_ROOT`` to the absolute path containing
both directories. Keep the PDK's symbolic links intact. Check the layer map
and the Cadence extraction file before running synthesis.

.. code-block:: shell

    export ASAP7_ROOT="${ASAP7_ROOT:-/scratch/asap7}"
    test -s "$ASAP7_ROOT/asap7_pdk_r1p7/cdslib/asap7_TechLib/asap7_fromAPR.layermap"
    test -s "$ASAP7_ROOT/asap7sc7p5t_28/qrc/qrcTechFile_typ03_scaled4xV06"

The local Hammer checkout includes the version 28 changes from
`Hammer PR 673 <https://github.com/ucb-bar/hammer/pull/673>`__. Version 28
provides all four standard-cell GDS variants and the clock-gate timing
tables. Make sure the Python path printed above points to this plugin.

The driver uses ``bsdtar`` to convert the upstream ``.lib.7z`` timing libraries
to the ``.lib.gz`` format Hammer expects. It caches them under the object
directory and leaves the checkout untouched. A library installation already
in gzip format also works. Hammer uses ``gdspy`` 1.4 or a compatible ``gdstk``
for standard-cell preparation and final GDS scaling.

Use a valid Genus and Innovus license. Set ``cadence.CDS_LIC_FILE`` in
``env.yml`` or export ``CDS_LIC_FILE`` in your shell. The driver defaults to
``/tools/Cadence/DDI231/bin``. Set ``ASAP7_CADENCE_BIN`` if both executables
are installed elsewhere. For a different release, update the tool versions
in ``example-asap7.yml`` as well.

Running the flow
----------------

From ``vlsi/``, run each stage separately or run the last command to build
all dependencies.

.. code-block:: shell

    make tech_name=asap7 buildfile
    make tech_name=asap7 syn
    make tech_name=asap7 par

To continue an existing version 27 run, add ``ASAP7_SC_VERSION=27`` to
each command. This selects ``asap7sc7p5t_27`` and the original
``build/asap7/`` directory. Keep the two versions in separate object
directories if you override ``VLSI_OBJ_DIR``.

The default ``CONFIG=TinyRocketConfig`` elaborates into ``generated-src/asap7/``.
MacroCompiler uses the ASAP7 SRAM cache and Hammer generates timing and
physical views for the selected memories. The example floorplan places
eight D-cache data macros, two I-cache data macros and one tag macro.
If you change the generator config, update the clock, hierarchy and macro
placements in ``example-asap7.yml`` to match the generated RTL.

Hammer writes ``hammer.d``, ``syn-rundir`` and ``par-rundir`` under
``build/asap7-v28/chipyard.harness.TestHarness.TinyRocketConfig-ChipTop/``.
Use a fresh ``VLSI_OBJ_DIR`` if switching PDK installations. To inspect the
last saved Innovus database after P&R, run

.. code-block:: shell

    obj=build/asap7-v28/chipyard.harness.TestHarness.TinyRocketConfig-ChipTop
    "$obj/par-rundir/generated-scripts/open_chip"

Innovus uses 4x dimensions. Hammer's ASAP7 technology hooks adjust routing
tracks, block the top and bottom rows, and scale the merged GDS down to
the final dimensions. Keep ``par.inputs.gds_merge`` enabled. The final
layout is ``$obj/par-rundir/ChipTop.gds``. The supplied SRAMs are abstract
models for evaluation and do not contain manufacturable memory layouts.

Comparing floorplans without rerunning synthesis
-----------------------------------------------

After generating ``par-input.json`` for each cell version, run the following
from ``vlsi/`` to try a 401.76 × 250.56 µm die with wider SRAM channels and
the experimental LEF correction from
`ASAP7 issue 22 <https://github.com/The-OpenROAD-Project/asap7/issues/22>`__.
Each version keeps its original netlist and writes a separate Innovus database.

.. code-block:: shell

    for sc in 27 28; do
        out="$PWD/build/asap7-v${sc}-large-eol"
        make tech_name=asap7 CONFIG=TinyRocketConfig ASAP7_SC_VERSION="$sc" redo-par \
            HAMMER_EXTRA_ARGS="-p example-designs/asap7-large.yml -p example-designs/asap7-eol.yml --par_rundir $out/par-rundir -o $out/output.json" || break
    done

The large floorplan overrides the saved TinyRocketConfig placements.
The EOL override sets ``technology.asap7.fix_v3_v5_eol`` to adjust the V3
ABOVE and V5 end-of-line widths to 0.097 in a cached 4× technology LEF.
The original PDK stays unchanged. To isolate either change, omit the
other ``-p`` argument and choose a different output directory.

The default grid uses horizontal M1 power rails. Vertical M3 straps
connect to them through stacked V2 and V1 vias with local M2 landings.
M4 through M9 alternate horizontal and vertical straps, with pins on M9.

Compare shorts and spacing violations separately from M3 and M5 enclosure
reports. The ASAP7 plugin documents a known Innovus issue with those reports.

Optional tools
--------------

Genus and Innovus do not need Calibre decks. DRC and LVS require separate
Calibre plugins, compatible tool versions and the encrypted decks linked
from the `PDK README <https://github.com/The-OpenROAD-Project/asap7#asap7-pdk>`__.
Leave ``ASAP7_PDK_CalibreDeck.tar`` unextracted in ``ASAP7_ROOT`` for Hammer.
See the `ASAP7 plugin notes <https://github.com/ucb-bar/hammer/tree/master/hammer/technology/asap7>`__
for known limitations. Simulation and power analysis require their own
tool paths and licenses in ``example-tools.yml`` and ``env.yml``.

Simulation
^^^^^^^^^^
Simulation with VCS is supported, and can be run at the RTL- or gate-level (post-synthesis and post-P&R). The simulation infrastructure as included here is intended for running RISC-V binaries on a Chipyard config. For example, for an RTL-level simulation:

.. code-block:: shell

    make tech_name=asap7 sim-rtl BINARY=$RISCV/riscv64-unknown-elf/share/riscv-tests/isa/rv32ui-p-simple

Post-synthesis and post-P&R simulations use the ``sim-syn`` and ``sim-par`` make targets, respectively.

Appending ``-debug`` and ``-debug-timing`` to these make targets will instruct VCS to write a SAIF + FSDB (or VPD if the ``USE_VPD`` flag is set) and do timing-annotated simulations, respectively. See the ``sim.mk`` file for all available targets.

Power/Rail Analysis
^^^^^^^^^^^^^^^^^^^
Post-P&R power and rail (IR drop) analysis is supported with Voltus:

.. code-block:: shell

    make tech_name=asap7 power-par

If you append the ``BINARY`` variable to the command, it will use the activity file generated from a ``sim-<syn/par>-debug`` run and report dynamic power & IR drop from the toggles encoded in the waveform.

To bypass gate-level simulation, you will need to run the power tool manually (see the generated commands in the generated ``hammer.d`` buildfile). Static and active (vectorless) power & IR drop will be reported.
