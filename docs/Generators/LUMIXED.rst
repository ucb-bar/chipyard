LUMIXED
-------

LUMIXED is an optional matrix multiplication accelerator attached to a Rocket
core through RoCC. Its V1 configuration uses FP32 activations, signed packed
INT8, INT4 or INT2 weights, and FP32 outputs. The default configuration uses
exact accumulation and deferred FP16 group scaling. The software supplies the
weight precision and group size at runtime.

Chipyard pins the external `LUMIXED v1.0.1 release
<https://github.com/IoannouKon/LUMIXED/releases/tag/v1.0.1>`_ at commit
``c293ae351d4c2a69b01d9633f362525d2971e0a5``. The patch carries V1 licensing and
attribution updates and preserves all production RTL from v1.0.0. This
integration uses the default Chisel 6 build. ``LUMIXEDRocketConfig`` is available only when the
submodule is initialized and ``USE_CHISEL7`` is unset. It uses the release's
existing RoCC opcode assignment and should be used with LUMIXED as the only
RoCC accelerator. ``LUMIXEDRocketConfig`` disables TileLink protocol monitors
throughout this SoC configuration. Its smoke test checks GEMM results with
that protocol assertion coverage disabled. Other Chipyard configurations
retain their own monitor settings.

Licensing and attribution
~~~~~~~~~~~~~~~~~~~~~~~~~

The release includes Apache-2.0 for the owner-confirmed original RTL,
software, verification sources, cycle model and diagrams. See the upstream
`licensing and attribution record
<https://github.com/IoannouKon/LUMIXED/blob/c293ae351d4c2a69b01d9633f362525d2971e0a5/docs/licensing.md>`_
for the scope of the grant. These texts also accompany this integration:

- :download:`Apache License 2.0 <lumixed-licenses/Apache-2.0.txt>` for the
  original works identified in the grant.
- :download:`Boston University terms <lumixed-licenses/rocket-rocc-examples-Boston-University.txt>`
  and :download:`UC Regents terms <lumixed-licenses/chipyard-Regents.txt>`
  for the bundled RoCC test header. The header derives from Chipyard's test
  code, based on work by Schuyler Eldridge, copyright (c) Boston University.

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
on success. The runner generates test files and updates parameter definitions
in the tracked ``lumixed_matmul_test.c`` file inside the submodule checkout.
Use a scratch checkout if you need to keep your working copy clean. The
runner prints the log location. See the pinned release's
`bare-metal test documentation
<https://github.com/IoannouKon/LUMIXED/tree/v1.0.1/software/tests>`_ for the
buffer layouts and test options.
