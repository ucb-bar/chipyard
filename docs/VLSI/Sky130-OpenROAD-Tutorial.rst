.. _sky130-openroad-tutorial:

Sky130 + OpenROAD Tutorial
==========================
The ``vlsi`` folder of this repository contains an example Hammer flow with the TinyRocketConfig from Chipyard. This example tutorial uses the built-in Sky130 technology plugin and OpenROAD tool plugin.

Project Structure
-----------------

This example gives a suggested file structure and build system. The ``vlsi/`` folder will eventually contain the following files and folders:

* ``Makefile``, ``sim.mk``, ``power.mk``

  * Integration of Hammer's build system into Chipyard and abstracts away some Hammer commands.

* ``build``

  * Hammer output directory. Can be changed with the ``OBJ_DIR`` variable.
  * Will contain subdirectories such as ``syn-rundir`` and ``par-rundir`` and the ``inputs.yml`` denoting the top module and input Verilog files.

* ``env.yml``

  * This file is not used in this tutorial, but is required for the commercial tool flow. A template file for tool environment configuration. Fill in the install and license server paths for your environment. For SLICE and BWRC affiliates, example environment configs are found `here <https://github.com/ucb-bar/hammer/tree/master/e2e/env>`__.

* ``hammer-driver-openroad``

  * Entry point to Hammer. Contains example placeholders for hooks.

* ``example-sky130-openroad.yml``, ``example-openroad.yml``, ``example-designs/sky130-openroad.yml``

  * Hammer IR for this tutorial. For SLICE and BWRC affiliates, an example Sky130 config is found `here <https://github.com/ucb-bar/hammer/tree/master/e2e/pdks>`__.

* ``example-design.yml``, ``example-asap7.yml``, ``example-tech.yml``

  * Hammer IR not used for this tutorial but provided as templates.

* ``generated-src``

  * All of the elaborated Chisel and FIRRTL.

* ``hammer-<vendor>-plugins``

  * Tool plugin repositories not used for this tutorial (they are provided in the hammer-vlsi package).

Prerequisites
-------------

* Python 3.9+
* OpenROAD flow tools (NOTE: tutorial may break with different tool versions):

  * **Yosys 0.72** (synthesis), from `conda-forge <https://anaconda.org/conda-forge/yosys>`__
  * **OpenROAD 26Q1** (place-and-route), from the `jimfangx channel <https://anaconda.org/jimfangx/openroad>`__
    (`feedstock <https://github.com/jimfangx/openroad-feedstock>`__; command-line build without the GUI).
    Hammer's OpenROAD plugin is tested with this release.
  * **KLayout 0.30.14** (DEF to GDSII conversion, DRC), from the `jimfangx channel <https://anaconda.org/jimfangx/klayout>`__
    (`feedstock <https://github.com/jimfangx/klayout-feedstock>`__). This build includes Ruby, which KLayout DRC decks need;
    conda-forge's ``klayout`` is built without it.
  * **Magic 8.3.678** (DRC, and layout extraction for LVS), from `conda-forge <https://anaconda.org/conda-forge/magic>`__
  * **Netgen 1.5.336** (LVS), from `conda-forge <https://anaconda.org/conda-forge/netgen-lvs>`__ (package ``netgen-lvs``)

* Sky130A PDK, open_pdks 1.0.617, installed with `ciel <https://github.com/fossi-foundation/ciel>`__.
  Newer open_pdks builds require a newer Magic than conda-forge provides.
* `Sram22 Sky130 SRAM macros  <https://github.com/rahulk29/sram22_sky130_macros>`__

  * These SRAM macros were generated using the `Sram22 SRAM generator  <https://github.com/rahulk29/sram22>`__ (still very heavily under development)

Quick Prerequisite Setup
^^^^^^^^^^^^^^^^^^^^^^^^
The tools are installed as conda packages, each in its own environment inside the ``vlsi`` directory because some of them have conflicting dependencies.
``example-openroad.yml`` already points Hammer at these environments.

.. code-block:: shell

    cd ~chipyard/vlsi

    # Sky130A PDK (open_pdks 1.0.617)
    pip install ciel
    ciel enable --pdk-family sky130 --pdk-root ~/sky130-pdk bd4da56c564e6d57794cd4cf4f8cbf807230f608
    # Magic and Netgen locate the PDK's tech files through PDK_ROOT
    export PDK_ROOT=~/sky130-pdk

    # clone the SRAM22 Sky130 SRAM macros
    git clone https://github.com/rahulk29/sram22_sky130_macros ~/sram22_sky130_macros

    # install all VLSI tools
    conda create -y --prefix ./.conda-yosys    -c conda-forge yosys=0.72
    conda create -y --prefix ./.conda-openroad -c jimfangx -c conda-forge jimfangx::openroad=26Q1
    conda create -y --prefix ./.conda-klayout  -c jimfangx -c conda-forge jimfangx::klayout=0.30.14
    conda create -y --prefix ./.conda-signoff  -c conda-forge magic=8.3.678 netgen-lvs=1.5.336

If conda is not an option for OpenROAD, ``vlsi/openroad-container`` runs the same OpenROAD release line from an
`OpenROAD-flow-scripts <https://hub.docker.com/r/openroad/orfs>`__ docker/podman image; set ``par.openroad.openroad_bin`` to it.

Initial Setup
-------------
In the Chipyard root, ensure that you have the Chipyard conda environment activated. Then, run:

.. code-block:: shell

    ./scripts/init-vlsi.sh sky130 openroad

to pull and install the plugin submodules. Note that for technologies other than ``sky130`` or ``asap7``, the tech submodule is cloned in the ``vlsi`` folder,
and for the commercial tool flow (set up by omitting the ``openroad`` argument), the tool plugin submodules are cloned into the ``vlsi`` folder.

Now navigate to the ``vlsi`` directory. The remainder of the tutorial will assume you are in this directory.
We will summarize a few files in this directory that will be important for the rest of the tutorial.

.. code-block:: shell

    cd ~chipyard/vlsi


hammer-driver-openroad
^^^^^^^^^^^^^^^^^^^^^^
This is the entry script for the open-source flow, with placeholders for hooks. (The Cadence flow uses ``hammer-driver-cadence`` instead; its hooks target Cadence tool steps.) In the ``ExampleDriver`` class, a list of hooks is passed in the ``get_extra_par_hooks``. Hooks are additional snippets of python and TCL (via ``x.append()``) to extend the Hammer APIs. Hooks can be inserted using the ``make_pre/post/replacement_hook`` methods as shown in this example. Refer to the Hammer documentation on hooks for a detailed description of how these are injected into the VLSI flow.


example-sky130-openroad.yml
^^^^^^^^^^^^^^^^^^^^^^^^^^^
This contains the Hammer configuration for this example project. Example clock constraints, power straps definitions, placement constraints, and pin constraints are given. Additional configuration for the extra libraries and tools are at the bottom.

Set the following YAML keys at the top of this file to the locations of the Sky130A PDK and SRAM macros.

.. code-block:: yaml

    # all ~ should be replaced with absolute paths to these directories
    # technology paths
    technology.sky130.sky130A: ~/sky130-pdk/sky130A
    technology.sky130.sram22_sky130_macros: ~/sram22_sky130_macros

example-openroad.yml
^^^^^^^^^^^^^^^^^^^^
This contains the Hammer configuration for the OpenROAD tool flow.
It selects tools for synthesis (Yosys), place and route (OpenROAD), DRC (KLayout or Magic), and LVS (NetGen).

The tool binary paths at the bottom of this file point at the conda environments created in the ``vlsi`` directory above.
If you installed the tools elsewhere, change these keys:

.. code-block:: yaml

    synthesis.yosys.yosys_bin: .conda-yosys/bin/yosys
    par.openroad.openroad_bin: .conda-openroad/bin/openroad
    par.openroad.klayout_bin: .conda-klayout/bin/klayout  # binary that OpenROAD calls for final GDS writeout
    drc.klayout.klayout_bin: .conda-klayout/bin/klayout   # binary that runs for DRC step
    drc.magic.magic_bin: .conda-signoff/bin/magic
    lvs.netgen.netgen_bin: .conda-signoff/bin/netgen


Building the Design
--------------------

To elaborate the ``TinyRocketConfig`` and set up all prerequisites for the build system to push the design and SRAM macros through the flow:

.. code-block:: shell

    export CONFIG=TinyRocketConfig
    export HAMMER_EXEC=./hammer-driver-openroad
    export INPUT_CONFS="example-openroad.yml example-sky130-openroad.yml example-designs/sky130-openroad.yml"
    export ENABLE_YOSYS_FLOW=1
    make buildfile

The command ``make buildfile`` generates a set of Make targets in ``build/hammer.d``.
It needs to be re-run if environment variables are changed.

The ``buildfile`` make target has dependencies on both (1) the Verilog that is elaborated from all Chisel sources
and (2) the mapping of memory instances in the design to SRAM macros;
all files related to these two steps reside in the ``generated-src/chipyard.harness.TestHarness.TinyRocketConfig-ChipTop`` directory.
Note that the files in ``generated-src`` vary for each tool/technology flow.
This especially applies to the Sky130 Commercial vs OpenROAD tutorial flows, so these flows should be run in separate
chipyard installations. If the wrong sources are generated, simply run ``make buildfile -B`` to rebuild all targets correctly.


The variables above select what the flow runs on. They may be exported in your shell as shown, passed on each ``make`` command line, or set as the defaults near the top of ``vlsi/Makefile``. They must be the same for every ``make`` invocation below:

* ``CONFIG=TinyRocketConfig`` selects the target generator config in the same manner as the rest of the Chipyard framework. This elaborates a stripped-down Rocket Chip in the interest of minimizing tool runtime.
* ``VLSI_TOP`` is by default ``ChipTop``, which is the name of the top-level Verilog module generated in the Chipyard SoC configs. By instead setting ``VLSI_TOP=Rocket``, we can use the Rocket core as the top-level module for the VLSI flow, which consists only of a single RISC-V core (and no caches, peripherals, buses, etc). This is useful to run through this tutorial quickly, and does not rely on any SRAMs. To do so, also append ``example-designs/sky130-rocket.yml`` to ``INPUT_CONFS``.
* ``INPUT_CONFS`` lists the Hammer IR passed to Hammer, in order of increasing precedence: the tool configuration (``example-openroad.yml``), the technology configuration (``example-sky130-openroad.yml``), both described above, and design-specific overrides from ``example-designs/``. Append your own YAML files (e.g. tool/PDK install paths) to the end of this list.
* ``HAMMER_EXEC=./hammer-driver-openroad`` selects the open-source flow's Hammer driver; the ``Makefile`` defaults to the Cadence flow's ``hammer-driver-cadence``. The ``Makefile`` also has a commented-out open-source block that sets ``HAMMER_EXEC``, ``TECH_CONF``, ``TOOLS_CONF`` and ``ENABLE_YOSYS_FLOW`` for you.
* ``ENABLE_YOSYS_FLOW=1`` adjusts the Verilog emitted by CIRCT so that it can be read by Yosys.
* ``tech_name`` defaults to ``sky130`` in the ``Makefile``, which selects the appropriate Hammer technology plugin. ``VLSI_OBJ_DIR`` (default ``build``) may be set to give the build directory a unique name, allowing multiple flows to run in the same repo.

Running the VLSI Flow
---------------------

Synthesis
^^^^^^^^^

.. code-block:: shell

    make syn

Post-synthesis logs and collateral are in ``build/syn-rundir``.

.. The raw quality of results data is available at ``build/syn-rundir/reports``, and methods to extract this information for design space exploration are a work in progress.

Place-and-Route
^^^^^^^^^^^^^^^
.. code-block:: shell

    make par

After completion, the final database can be opened in an interactive OpenROAD session.
Hammer generates a convenient script to launch these sessions

.. code-block:: shell

    cd ./build/chipyard.harness.TestHarness.TinyRocketConfig-ChipTop/par-rundir
    ./generated-scripts/open_chip

Note that the conda OpenROAD package was compiled with the GUI disabled, so in order to view the layout,
you will need to install OpenROAD from source.

Below is the post-PnR layout for the TinyRocketConfig in Sky130 generated by OpenROAD.

.. image:: ../_static/images/vlsi-openroad-par-tinyrocketconfig.png

Intermediate databases are written in ``build/par-rundir`` between each step of the ``par`` action,
These databases can be restored using the same ``open_chip`` script for debugging purposes.

.. code-block:: shell

    cd build/chipyard.harness.TestHarness.TinyRocketConfig-ChipTop/par-rundir
    ./generated_scripts/open_chip -h
    "
        Usage: ./generated-scripts/open_chip [-t] [openroad_db_name]

        Options
          openroad_db_name    : Name of database to load (default=latest)
          -t, --timing        : Load timing info (default=disabled because of slow load time)
          -h, --help          : Display this message
    "
    # load pre-global route database without timing information
    ./generated_scripts/open_chip pre_global_route

    # load post-clock tree database with timing inforamtion
    ./generated_scripts/open_chip -t post_clock_tree

Various reports, including timing reports, are found in ``build/par-rundir/reports``.

See the `OpenROAD tool plugin <https://github.com/ucb-bar/hammer/blob/master/hammer/par/openroad>`__ for the full list of OpenROAD tool steps and their implementations.

DRC & LVS
^^^^^^^^^

As a note, this tutorial has been run extensively through commercial signoff tools,
thus the open-source signoff flow is not stable or guaranteed to produce useful results.
We welcome any contributions to improving our  `KLayout tool plugin <https://github.com/ucb-bar/hammer/blob/master/hammer/drc/klayout>`__,
`Magic tool plugin <https://github.com/ucb-bar/hammer/blob/master/hammer/drc/magic>`__,
and `Netgen tool plugin <https://github.com/ucb-bar/hammer/blob/master/hammer/lvs/netgen>`__.

We recommend KLayout for DRC to produce readable results, but Magic may be selected in ``example-openroad.yml``
by uncommenting the line ``vlsi.core.drc_tool: "hammer.drc.magic"``.

To run DRC & LVS and view the results:

.. code-block:: shell

    make drc
    ./build/chipyard.harness.TestHarness.TinyRocketConfig-ChipTop/drc-rundir/generated-scripts/view_drc
    make lvs
    ./build/chipyard.harness.TestHarness.TinyRocketConfig-ChipTop/lvs-rundir/generated-scripts/view_lvs

Note that in ``sky130-openroad.yml`` we have set the following YAML keys:

.. code-block:: yaml

    drc.magic.generate_only: true
    lvs.netgen.generate_only: true

These keys cause the Hammer plugin to only generate all necessary scripts, without executing them with the respective tool.
This is because Magic and Netgen, as of the writing of this tutorial, do not have a database format that may be loaded interactively,
so to view the DRC/LVS results for debugging you must launch the tool interactively, then run DRC/LVS checks,
which is done by the ``generated-scripts/view_[drc|lvs]`` scripts. This is not the case for KLayout, which does have a loadable database format.

Below is the window you should see when loading the KLayout DRC results interactively. Note that most of these DRC errors are
from special rules relating to Sky130 SRAMs, which have been verified separately. In the future the KLayout tool plugin should blackbox these
SRAM macros by default, but this feature does not exist yet.

.. image:: ../_static/images/vlsi-openroad-klayout-drc.png


VLSI Flow Control
^^^^^^^^^^^^^^^^^
First, refer to the :ref:`VLSI/Hammer:VLSI Flow Control` documentation. The below examples use the ``redo-par`` Make target to re-run only place-and-route. ``redo-`` may be prepended to any of the VLSI flow actions to re-run only that action.

.. code-block:: shell

      # the following two commands run the entire flow, using the pre_extraction
      #   database to save and reload a checkpoint of the design
      make par HAMMER_EXTRA_ARGS="--stop_after_step extraction"
      make redo-par HAMMER_EXTRA_ARGS="--start_before_step extraction"

      # the following two commands are equivalent because the extraction
      #   step immediately precedes the write_design step
      make redo-par HAMMER_EXTRA_ARGS="--start_after_step extraction"
      make redo-par HAMMER_EXTRA_ARGS="--start_before_step write_design"

      # example of re-running only floorplanning to test out a new floorplan configuration
      #   the "-p file.yml" causes file.yml to override any previous yaml/json configurations
      make redo-par \
        HAMMER_EXTRA_ARGS="--only_step floorplan_design -p example-designs/sky130-openroad.yml"

Documentation
-------------
For more information about Hammer's underlying implementation, visit the `Hammer documentation website <https://hammer-vlsi.readthedocs.io/en/latest/index.html>`__.

For details about the plugins used in this tutorial, check out the `OpenROAD tool plugin repo + README <https://github.com/ucb-bar/hammer/blob/master/hammer/par/openroad>`__
and `Sky130 tech plugin repo + README <https://github.com/ucb-bar/hammer/blob/master/hammer/technology/sky130>`__.
