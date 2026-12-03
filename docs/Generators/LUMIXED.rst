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

The V1 tag predates the standalone licensing commit. The project owner grants
Apache-2.0 for the original LUMIXED RTL, including the byte-identical RTL at
the pinned revision. See the separate `license text
<https://github.com/IoannouKon/LUMIXED/blob/6747030354169db0460d6e092ddd9c5af6841197/LICENSE>`_
and `scope and attribution
<https://github.com/IoannouKon/LUMIXED/blob/6747030354169db0460d6e092ddd9c5af6841197/docs/licensing.md>`_.
The bare-metal ``rocc.h`` is derived from Chipyard's test header, which credits
Schuyler Eldridge and Boston University. Its redistribution terms and the
Regents terms are preserved in that later licensing commit. The frozen gitlink
continues to select V1 for both the accelerator and the smoke-test sources.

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
