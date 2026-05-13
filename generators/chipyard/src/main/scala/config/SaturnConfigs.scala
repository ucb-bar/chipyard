package chipyard

import org.chipsalliance.cde.config.{Config}
import saturn.common.{VectorParams}
import freechips.rocketchip.subsystem.{TilesLocated, InSubsystem, RocketTileAttachParams}

// Drop FP64 from the scalar Rocket FPU.  Sets fpu.fLen = 32 so the
// generated ISA string is rv64ima_f_c_... (no "d"); per FPU.scala the
// (minFLen=16, fLen=32) and (minFLen=32, fLen=32) combinations are both
// supported, so this composes cleanly with Saturn's WithRocketVectorUnit
// (which sets minFLen=16 to enable zfh half-precision support).
class WithRocketFPU32 extends freechips.rocketchip.rocket.RocketCoreConfig(
  c => c.copy(fpu = c.fpu.map(_.copy(fLen = 32))))

// Drop both FP32 and FP64 from the scalar Rocket FPU — only FP16 hardware
// remains.  Sets fpu.fLen = 16, fpu.minFLen = 16, a (16, 16) combination
// that REQUIRES patched FPU.scala (`case (16, 16) => h` in the FPUDecoder
// insns table) and a gated `sfma` module (historically FP32 FMA was the
// unconditional precision; we now `if (fLen >= 32) Some(Module(...))`).
// NON-SPEC: RISC-V requires F as a prerequisite for Zfh, but this config
// keeps only Zfh.  Side effects:
//   - misa.F = 0 (CSR.scala gates on fLen >= 32).
//   - misa.D = 0.
//   - DTS isaString drops "f" (BaseTile.scala patched to gate on fLen>=32).
//   - DTS keeps "zfh".
//   - FDecode and DDecode are NOT loaded in RocketCore.scala (gated on
//     fLen >= 32 / fLen >= 64), so FP32/FP64 instructions raise illegal
//     instruction at the main rocket decoder — exactly the trap-on-FP32
//     behaviour we want.
// Toolchains must use a custom `-march` (e.g. rv64imac_zfh) — GCC will
// otherwise reject Zfh-without-F.  Bare-metal targets only.
class WithRocketFPU16 extends freechips.rocketchip.rocket.RocketCoreConfig(
  c => c.copy(fpu = c.fpu.map(_.copy(fLen = 16, minFLen = 16))))

// Drop FP64 from the Saturn vector unit's ISA decode.  WithRocketVectorUnit
// hard-codes vfLen=64; this fragment retroactively sets it back to 32, so
// the ISA reports zve${eLen}f (FP32 vector) instead of zve${eLen}d (FP32 +
// FP64 vector).  Must compose AFTER WithRocketVectorUnit in the chain.
// The matching Saturn HW knob — VectorParams.useElementwiseFP64=false —
// is already the default for refParams/minParams/genParams/dspParams, so
// no separate VectorParams override is needed.
class WithSaturnVfLen32 extends Config((site, here, up) => {
  case TilesLocated(InSubsystem) => up(TilesLocated(InSubsystem), site) map {
    case tp: RocketTileAttachParams if tp.tileParams.core.vector.isDefined =>
      tp.copy(tileParams = tp.tileParams.copy(
        core = tp.tileParams.core.copy(
          vector = tp.tileParams.core.vector.map(_.copy(vfLen = 32))
        )
      ))
    case other => other
  }
})

class REFV256D128QuadTacitRocketConfig extends Config(
  new tacit.WithTraceSinkDMA(1) ++
  new tacit.WithTraceSinkAlways(0) ++
  new chipyard.config.WithTraceArbiterMonitor ++
  new chipyard.config.WithTacitEncoder ++
  new saturn.rocket.WithRocketVectorUnit(256, 128, VectorParams.refParams) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new freechips.rocketchip.rocket.WithNHugeCores(4) ++
  new chipyard.config.AbstractConfig)

class REFV256D128QuadRocketConfig extends Config(
  new saturn.rocket.WithRocketVectorUnit(256, 128, VectorParams.refParams) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new freechips.rocketchip.rocket.WithNHugeCores(4) ++
  new chipyard.config.AbstractConfig)

class REFV256D128DualRocketGemminiConfig extends Config(
  new gemmini.DefaultGemminiConfig ++
  new saturn.rocket.WithRocketVectorUnit(256, 128, VectorParams.refParams) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new freechips.rocketchip.rocket.WithNHugeCores(2) ++
  new chipyard.config.AbstractConfig)

// Same SoC as REFV256D128DualRocketGemminiConfig but uses the Q0.31 int
// acc_scale gemmini variant — bit-exact mvout requantize on Saturn instead
// of the f32 mvout that drifts ~1 LSB per layer. Validated bit-exact in
// chipyard verilator (see Q31GemminiRocketConfig). Bitstream rebuild required.
class REFV256D128DualRocketGemminiQ31Config extends Config(
  new gemmini.Q31GemminiConfig ++
  new saturn.rocket.WithRocketVectorUnit(256, 128, VectorParams.refParams) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new freechips.rocketchip.rocket.WithNHugeCores(2) ++
  new chipyard.config.AbstractConfig)

// Iso-area Saturn-vs-Gemmini variant: V512D256 doubles VLEN/DLEN over the
// dual-rocket-Q31 default so Saturn's per-tile LUTs (~191K) ~match Gemmini
// Q31's (~182K) instead of the V256D128 default's ~100K vs 182K asymmetry.
// Synthesis budget: per-tile ~412K LUTs * 2 = ~824K + ~214K non-tile ≈
// 1.04M LUTs (~60% of U250) — comfortable. SystemBusWidth bumped to 256 to
// match D256 datapath (same pattern as REFV512D256RocketConfig).
class REFV512D256DualRocketGemminiQ31Config extends Config(
  new gemmini.Q31GemminiConfig ++
  new saturn.rocket.WithRocketVectorUnit(512, 256, VectorParams.refParams) ++
  new chipyard.config.WithSystemBusWidth(256) ++
  new freechips.rocketchip.rocket.WithNHugeCores(2) ++
  new chipyard.config.AbstractConfig)

// Quad-core variant of the dual-rocket-Q31 default. Stays at V256D128
// because V512D256 + Q31 + 4 tiles overflows the U250 LUT budget
// (~108%). At V256D128 the math is per-tile ~321K * 4 = ~1.28M + ~214K
// non-tile ≈ 1.50M LUTs (~87% of U250) — fits with margin.
class REFV256D128QuadRocketGemminiQ31Config extends Config(
  new gemmini.Q31GemminiConfig ++
  new saturn.rocket.WithRocketVectorUnit(256, 128, VectorParams.refParams) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new freechips.rocketchip.rocket.WithNHugeCores(4) ++
  new chipyard.config.AbstractConfig)



class REFV512D256RocketFPGemminiConfig extends Config(
  new gemmini.GemminiFP32DefaultConfig ++                         // use FP32Gemmini systolic array GEMM accelerator
  new saturn.rocket.WithRocketVectorUnit(512, 256, VectorParams.refParams) ++
  new chipyard.config.WithSystemBusWidth(256) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

// Rocket-integrated configs
class MINV64D64RocketConfig extends Config(
  new saturn.rocket.WithRocketVectorUnit(64, 64, VectorParams.minParams) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

class MINV128D64RocketConfig extends Config(
  new saturn.rocket.WithRocketVectorUnit(128, 64, VectorParams.minParams) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

class MINV256D64RocketConfig extends Config(
  new saturn.rocket.WithRocketVectorUnit(256, 64, VectorParams.minParams) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

class REFV128D128RocketConfig extends Config(
  new saturn.rocket.WithRocketVectorUnit(128, 128, VectorParams.refParams) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

// V128D128 with FP64 hardware removed everywhere — area comparison
// counterpart to REFV128D128RocketConfig.  Composes the same FP64-removal
// knobs as REFV256D128RocketFP32OnlyConfig but at the smaller V128D128
// width so the three (vanilla / no-FP64 / no-FP32) prototype builds
// occupy a comparable footprint on the FPGA.
class REFV128D128RocketNoFP64Config extends Config(
  new chipyard.WithRocketFPU32 ++
  new chipyard.WithSaturnVfLen32 ++
  new saturn.rocket.WithRocketVectorUnit(128, 128,
    VectorParams.refParams.copy(noFP64 = true)) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

// V128D128 with BOTH FP64 and FP32 hardware removed — only FP16 ALUs
// remain.  Counterpart to REFV256D128RocketFP16OnlyConfig at V128D128.
class REFV128D128RocketNoFP32Config extends Config(
  new chipyard.WithRocketFPU16 ++
  new chipyard.WithSaturnVfLen32 ++
  new saturn.rocket.WithRocketVectorUnit(128, 128,
    VectorParams.refParams.copy(noFP64 = true, noFP32 = true)) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

class REFV256D64RocketConfig extends Config(
  new saturn.rocket.WithRocketVectorUnit(256, 64, VectorParams.refParams) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

class REFV256D128RocketConfig extends Config(
  new saturn.rocket.WithRocketVectorUnit(256, 128, VectorParams.refParams) ++
  new chipyard.config.WithSystemBusWidth(256) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

// FP32-only test config: REFV256D128 Saturn vector unit, no FP64 anywhere.
// Three independent FP64-removal knobs:
//   - WithRocketFPU32:  scalar FPU is fpu.fLen=32 (keeps "f" + "zfh", drops "d").
//   - WithSaturnVfLen32: vector ISA reports zve64f (no zve64d).
//   - VectorParams.refParams.copy(noFP64=true): Saturn HW filters SEW=3 ops
//     from every FP factory and gates module-level FP64 hardware
//     (TandemFMAPipe FP64 lanes, FPDivSqrt FType.D, FPCmp eew=3 lane,
//     FPConvBlock D-format paths).  Required because Saturn HW is NOT
//     FP32-only by default — `useElementwiseFP64=false` actually builds
//     *full SIMD* FP64 lanes.
//
// Verify after build:
//   cd $CHIPYARD/sims/verilator && make CONFIG=REFV256D128RocketFP32OnlyConfig
//   grep e11_s53 generated-src/.../gen-collateral/*.sv     # should be empty
class REFV256D128RocketFP32OnlyConfig extends Config(
  new chipyard.WithRocketFPU32 ++
  new chipyard.WithSaturnVfLen32 ++
  new saturn.rocket.WithRocketVectorUnit(256, 128, VectorParams.refParams.copy(noFP64 = true)) ++
  new chipyard.config.WithSystemBusWidth(256) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

// FP16-only test config: REFV256D128 Saturn vector unit, NO FP32 or FP64
// hardware anywhere.  Non-spec.  Three composing knobs:
//   - WithRocketFPU16:    scalar FPU is fpu.fLen=16/minFLen=16 — only the
//     Zfh decoder/datapath is built.  FP32/FP64 ops raise illegal-instr
//     at the main rocket decoder (FDecode/DDecode are not loaded when
//     fLen<32/<64 — see RocketCore.scala).
//   - WithSaturnVfLen32:  vector ISA reports zve64f in the DTS even though
//     vector FP32 hardware is gone.  vfLen<32 is not a spec'd value and
//     BaseTile.scala would crash on it; keep vfLen=32 in the DTS as a
//     cosmetic/lie — runtime traps at Saturn's dispatch-validation level
//     when an FP32 vector op fails to match `supported_insns`.
//   - VectorParams.refParams.copy(noFP64=true, noFP32=true): Saturn HW
//     filters BOTH SEW=2 (FP32) and SEW=3 (FP64) ops from every FP
//     factory's `insns` and gates every FP32/FP64 hardfloat instantiation
//     (TandemFMAPipe S+D lanes, FPDivSqrt S+D, FPCmpPipe SEW=2&3 lanes,
//     FPConvBlock S+D format paths).
//
// Verify after build:
//   cd $CHIPYARD/sims/verilator && make CONFIG=REFV256D128RocketFP16OnlyConfig
//   DIR=generated-src/chipyard.harness.TestHarness.REFV256D128RocketFP16OnlyConfig
//   grep -c "e11_s53\|e8_s24" $DIR/gen-collateral/*.sv | awk -F: '{s+=$2} END {print s}'  # → 0
//   grep "riscv,isa\b" $DIR/*.dts                                                          # → no _f_d_, "zfh" only
class REFV256D128RocketFP16OnlyConfig extends Config(
  new chipyard.WithRocketFPU16 ++
  new chipyard.WithSaturnVfLen32 ++
  new saturn.rocket.WithRocketVectorUnit(256, 128,
    VectorParams.refParams.copy(noFP64 = true, noFP32 = true)) ++
  new chipyard.config.WithSystemBusWidth(256) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

class REFV256D128SmallGemminiRocketConfig extends Config(
  new gemmini.SmallGemminiConfig ++                            // use Gemmini systolic array GEMM accelerator
  new saturn.rocket.WithRocketVectorUnit(256, 128, VectorParams.refParams) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

class REFV256D128M64RocketConfig extends Config(
  new saturn.rocket.WithRocketVectorUnit(256, 128, VectorParams.refParams, mLen = Some(64)) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

class REFV512D128RocketConfig extends Config(
  new saturn.rocket.WithRocketVectorUnit(512, 128, VectorParams.refParams) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

class REFV512D256RocketConfig extends Config(
  new saturn.rocket.WithRocketVectorUnit(512, 256, VectorParams.refParams) ++
  new chipyard.config.WithSystemBusWidth(256) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

class DMAV256D256RocketConfig extends Config(
  new saturn.rocket.WithRocketVectorUnit(256, 256, VectorParams.dmaParams) ++
  new chipyard.config.WithSystemBusWidth(256) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

// Shuttle-integrated configs
class GENV128D128ShuttleConfig extends Config(
  new saturn.shuttle.WithShuttleVectorUnit(128, 128, VectorParams.genParams) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new shuttle.common.WithShuttleTileBeatBytes(16) ++
  new shuttle.common.WithNShuttleCores(1) ++
  new chipyard.config.AbstractConfig)

class REFV256D64ShuttleConfig extends Config(
  new saturn.shuttle.WithShuttleVectorUnit(256, 64, VectorParams.refParams) ++
  new shuttle.common.WithShuttleTileBeatBytes(16) ++
  new shuttle.common.WithNShuttleCores(1) ++
  new chipyard.config.AbstractConfig)

class REFV256D128ShuttleConfig extends Config(
  new saturn.shuttle.WithShuttleVectorUnit(256, 128, VectorParams.refParams) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new shuttle.common.WithShuttleTileBeatBytes(16) ++
  new shuttle.common.WithNShuttleCores(1) ++
  new chipyard.config.AbstractConfig)

class DSPV256D128ShuttleConfig extends Config(
  new saturn.shuttle.WithShuttleVectorUnit(256, 128, VectorParams.dspParams) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new shuttle.common.WithSGTCM(address=0x78000000, size=(8L << 10), banks=16) ++
  new shuttle.common.WithTCM ++
  new shuttle.common.WithShuttleTileBeatBytes(16) ++
  new shuttle.common.WithNShuttleCores(1) ++
  new chipyard.config.AbstractConfig)

class GENV256D128ShuttleConfig extends Config(
  new saturn.shuttle.WithShuttleVectorUnit(256, 128, VectorParams.genParams) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new shuttle.common.WithShuttleTileBeatBytes(16) ++
  new shuttle.common.WithNShuttleCores(1) ++
  new chipyard.config.AbstractConfig)

class REFV512D128ShuttleConfig extends Config(
  new saturn.shuttle.WithShuttleVectorUnit(512, 128, VectorParams.refParams) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new shuttle.common.WithShuttleTileBeatBytes(16) ++
  new shuttle.common.WithNShuttleCores(1) ++
  new chipyard.config.AbstractConfig)

class DSPV512D128ShuttleConfig extends Config(
  new saturn.shuttle.WithShuttleVectorUnit(512, 128, VectorParams.dspParams) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new shuttle.common.WithShuttleTileBeatBytes(16) ++
  new shuttle.common.WithNShuttleCores(1) ++
  new chipyard.config.AbstractConfig)

class GENV512D128ShuttleConfig extends Config(
  new saturn.shuttle.WithShuttleVectorUnit(512, 128, VectorParams.genParams) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new shuttle.common.WithShuttleTileBeatBytes(16) ++
  new shuttle.common.WithNShuttleCores(1) ++
  new chipyard.config.AbstractConfig)

class GENV512D256ShuttleConfig extends Config(
  new saturn.shuttle.WithShuttleVectorUnit(512, 256, VectorParams.genParams) ++
  new chipyard.config.WithSystemBusWidth(256) ++
  new shuttle.common.WithShuttleTileBeatBytes(32) ++
  new shuttle.common.WithNShuttleCores(1) ++
  new chipyard.config.AbstractConfig)

class GENV1024D128ShuttleConfig extends Config(
  new saturn.shuttle.WithShuttleVectorUnit(1024, 128, VectorParams.genParams) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new shuttle.common.WithShuttleTileBeatBytes(16) ++
  new shuttle.common.WithNShuttleCores(1) ++
  new chipyard.config.AbstractConfig)

class REFV256D256ShuttleConfig extends Config(
  new saturn.shuttle.WithShuttleVectorUnit(256, 256, VectorParams.refParams) ++
  new chipyard.config.WithSystemBusWidth(256) ++
  new shuttle.common.WithShuttleTileBeatBytes(32) ++
  new shuttle.common.WithNShuttleCores(1) ++
  new chipyard.config.AbstractConfig)

class REFV512D256M128ShuttleConfig extends Config(
  new saturn.shuttle.WithShuttleVectorUnit(512, 256, VectorParams.refParams, mLen = Some(128)) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new shuttle.common.WithShuttleTileBeatBytes(16) ++
  new shuttle.common.WithNShuttleCores(1) ++
  new chipyard.config.AbstractConfig)

class REFV512D256ShuttleConfig extends Config(
  new saturn.shuttle.WithShuttleVectorUnit(512, 256, VectorParams.refParams) ++
  new chipyard.config.WithSystemBusWidth(256) ++
  new shuttle.common.WithShuttleTileBeatBytes(32) ++
  new shuttle.common.WithNShuttleCores(1) ++
  new chipyard.config.AbstractConfig)

class REFV512D512ShuttleConfig extends Config(
  new saturn.shuttle.WithShuttleVectorUnit(512, 512, VectorParams.refParams) ++
  new chipyard.config.WithSystemBusWidth(256) ++
  new shuttle.common.WithShuttleTileBeatBytes(64) ++
  new shuttle.common.WithNShuttleCores(1) ++
  new chipyard.config.AbstractConfig)


// Cosim configs

class MINV128D64RocketCosimConfig extends Config(
  new chipyard.harness.WithCospike ++
  new chipyard.config.WithTraceIO ++
  new saturn.rocket.WithRocketVectorUnit(128, 64, VectorParams.minParams) ++
  new freechips.rocketchip.rocket.WithCease(false) ++
  new freechips.rocketchip.rocket.WithDebugROB ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

class GENV256D128ShuttleCosimConfig extends Config(
  new chipyard.harness.WithCospike ++
  new chipyard.config.WithTraceIO ++
  new saturn.shuttle.WithShuttleVectorUnit(256, 128, VectorParams.genParams) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new shuttle.common.WithShuttleDebugROB ++
  new shuttle.common.WithShuttleTileBeatBytes(16) ++
  new shuttle.common.WithNShuttleCores(1) ++
  new chipyard.config.AbstractConfig)

