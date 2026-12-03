LUMIXED
-------

LUMIXED is an optional matrix multiplication accelerator attached to a Rocket
core through RoCC. Its V1 configuration uses FP32 activations, signed packed
INT8, INT4 or INT2 weights, and FP32 outputs. The default configuration uses
exact accumulation and deferred FP16 group scaling. The software supplies the
weight precision and group size at runtime.

Chipyard pins the external `LUMIXED v1.0.0 release
<https://github.com/IoannouKon/LUMIXED/tree/v1.0.0>`_ at commit
``7b4c868c6567bc67ab4b83c76dde5b180e172bfb``. This integration uses the
default Chisel 6 build. ``LUMIXEDRocketConfig`` is available only when the
submodule is initialized and ``USE_CHISEL7`` is unset. It uses the release's
existing RoCC opcode assignment and should be used with LUMIXED as the only
RoCC accelerator. This configuration retains the existing integration's
TileLink monitor setting (disabled).

Licensing and attribution
~~~~~~~~~~~~~~~~~~~~~~~~~

The project owner grants Apache-2.0 for the original LUMIXED RTL, the
owner-created editable draw.io diagrams, and their SVG and PNG exports. The
grant covers the byte-identical works at the pinned revision. The frozen tag
predates the `license and attribution record
<https://github.com/IoannouKon/LUMIXED/blob/84d803ac4ca887f46b2fa3366187fac3769923c7/docs/licensing.md>`_.
The following texts accompany the Chipyard integration:

- :download:`Apache License 2.0 <lumixed-licenses/Apache-2.0.txt>` for the
  original works identified in the grant.
- :download:`Boston University terms <lumixed-licenses/rocket-rocc-examples-Boston-University.txt>`
  and :download:`UC Regents terms <lumixed-licenses/chipyard-Regents.txt>`
  for the bundled RoCC test header. The header derives from Chipyard's test
  code, based on work by Schuyler Eldridge, copyright (c) Boston University.
  The LUMIXED version adds assembly memory clobbers.

Retain the applicable notices when packaging the submodule or binaries.
A download of the frozen tag alone omits these accompanying texts. Confirm
that the intended packaging carries the notices and covers the separately
granted works before redistribution. The later LUMIXED licensing branch
removed the unused ``compiler.h``; its provenance remains unverified in
the frozen pin. Other non-RTL files outside the grant require their own
redistribution basis.

From a Chipyard checkout with the usual Verilator and bare-metal RISC-V
toolchain environment loaded (including the ``htif_nano.specs`` GCC specs),
initialize the optional generator and build its Rocket configuration:

.. code-block:: bash

   git submodule update --init generators/LUMIXED
   make -C sims/verilator CONFIG=LUMIXEDRocketConfig verilog
   make -C sims/verilator CONFIG=LUMIXEDRocketConfig

The Chipyard submodule setup script also accepts ``--lumixed`` to initialize
this generator alongside the required submodules.

Run one bare-metal GEMM using the test supplied in the pinned release:

.. code-block:: bash

   cd generators/LUMIXED/software/tests/src
   GROUP_SIZE=128 FAST_VECTORS=1 REBUILD=0 bash ./run_param_test.sh 2 256 4 32 8

The test multiplies a 2-by-256 activation matrix by a 256-by-4 weight matrix,
compares all eight outputs against the reference, and reports ``TEST [PASS]``
on success. The runner writes its generated test files into the submodule
checkout and prints the log location. See the release's
`bare-metal test documentation
<https://github.com/IoannouKon/LUMIXED/tree/v1.0.0/software/tests>`_ for the
buffer layouts and test options.
