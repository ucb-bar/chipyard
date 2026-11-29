// XPU-RT fidelity-scheduling case study: Saturn + Gemmini SoC family.
// One baseline and single-knob variants around it, so a FireSim image exists for
// every SoC option we may want to schedule across or propose.
// Index + build status: /scratch/dima/fidelity_sched/soc/configs.md, bitstreams.md.
//
// Built from the fixed3 tree (/scratch/dima/modelblaster_rewrite/hw/chipyard: chipyard ed875b9b,
// saturn 4956f75 + RegisterFile sub-byte RMW + ZextImm5 fixes, rocket-chip 692e22580 + MulDiv kill fix).
// Baseline: 1x Rocket (huge) + Saturn V256D128 (refParams, pipelinedVatClear) + Gemmini 16x16 int8
// (DefaultGemminiConfig: 256 KB spad, 64 KB acc, float acc_scale), SBW 128.
// Every variant changes one knob relative to it unless its name says otherwise.
package chipyard

import chisel3._
import org.chipsalliance.cde.config.{Config}
import saturn.common.{VectorParams}
import chisel3.util._
import org.chipsalliance.cde.config.{Parameters}
import freechips.rocketchip.diplomacy.{LazyModule, InModuleBody}
import freechips.rocketchip.tile.{BuildRoCC, OpcodeSet}
import gemmini._

object XpurtFsVec {
  // Same Saturn params as the deployed fixed3 image (REFV256D128DualRocketGemminiConfig).
  val ref = VectorParams.refParams.copy(pipelinedVatClear = true)
  val opu = VectorParams.opuParams.copy(pipelinedVatClear = true)
}

object XpurtFsGemmini {
  val g16 = GemminiConfigs.defaultConfig
  // Every non-baseline variant writes its own gemmini_params_*.h (Gemmini writes the
  // header into gemmini-rocc-tests/include at elaboration; never clobber gemmini_params.h).
  val g8  = GemminiConfigs.defaultConfig.copy(meshRows = 8, meshColumns = 8,
    headerFileName = "gemmini_params_xpurt_g8.h")
  // 32x32: acc 128 KB keeps the acc banks BRAM-shaped (see gemmini Q31Configs
  // q31Ws32x32AccConfig note); 256-bit DMA drains a 32x8b row per beat.
  val g32 = GemminiConfigs.defaultConfig.copy(meshRows = 32, meshColumns = 32,
    dma_buswidth = 256, acc_capacity = CapacityInKilobytes(128),
    headerFileName = "gemmini_params_xpurt_g32.h")
  // 4x scratchpad + 4x accumulator at 16x16.
  val g16BigSpad = GemminiConfigs.defaultConfig.copy(
    sp_capacity = CapacityInKilobytes(1024), acc_capacity = CapacityInKilobytes(256),
    headerFileName = "gemmini_params_xpurt_bigspad.h")
  // Unified (TileLink-exposed) scratchpad/accumulator memory: upstream
  // GemminiCustomConfigs.unifiedMemConfig.
  val g16Unified = GemminiCustomConfigs.unifiedMemConfig.copy(
    headerFileName = "gemmini_params_xpurt_unified.h")
}

// ---------------------------------------------------------------------------
// Baseline
class XpurtFsBaseConfig extends Config(
  new gemmini.DefaultGemminiConfig(XpurtFsGemmini.g16) ++
  new saturn.rocket.WithRocketVectorUnit(256, 128, XpurtFsVec.ref) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

// ---------------------------------------------------------------------------
// Gemmini mesh / scratchpad variants (Saturn V256D128 fixed)
class XpurtFsG8Config extends Config(
  new gemmini.DefaultGemminiConfig(XpurtFsGemmini.g8) ++
  new saturn.rocket.WithRocketVectorUnit(256, 128, XpurtFsVec.ref) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

class XpurtFsG32Config extends Config(
  new gemmini.DefaultGemminiConfig(XpurtFsGemmini.g32) ++
  new saturn.rocket.WithRocketVectorUnit(256, 128, XpurtFsVec.ref) ++
  new chipyard.config.WithSystemBusWidth(256) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

class XpurtFsG16BigSpadConfig extends Config(
  new gemmini.DefaultGemminiConfig(XpurtFsGemmini.g16BigSpad) ++
  new saturn.rocket.WithRocketVectorUnit(256, 128, XpurtFsVec.ref) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

class XpurtFsG16UnifiedMemConfig extends Config(
  new gemmini.DefaultGemminiConfig(XpurtFsGemmini.g16Unified) ++
  new saturn.rocket.WithRocketVectorUnit(256, 128, XpurtFsVec.ref) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

// Mixed precision: int8 Gemmini (chipConfig, 16x16 WS) + bf16 Gemmini (8x8)
// sharing one scratchpad. Copy of upstream gemmini.DualGemminiConfig (opcodes custom3 /
// custom2) with clock_gate off (FPGA) and its own header names.
class WithXpurtFsDualGemmini extends Config((site, here, up) => {
  case BuildRoCC => {
    var int_gemmini: Gemmini[_,_,_] = null
    var fp_gemmini: Gemmini[_,_,_] = null
    val int_fn = (p: Parameters) => {
      implicit val q = p
      int_gemmini = LazyModule(new Gemmini(GemminiConfigs.chipConfig.copy(
        opcodes = OpcodeSet.custom3,
        use_shared_ext_mem = true,
        headerFileName = "gemmini_params_xpurt_dual_int8.h"
      )))
      int_gemmini
    }
    val fp_fn = (p: Parameters) => {
      implicit val q = p
      fp_gemmini = LazyModule(new Gemmini(GemminiFPConfigs.BF16DefaultConfig.copy(
        opcodes = OpcodeSet.custom2,
        sp_capacity=CapacityInKilobytes(64), acc_capacity=CapacityInKilobytes(32),
        tileColumns = 1, tileRows = 1,
        meshColumns = 8, meshRows = 8,
        acc_singleported = true, acc_banks = 2, acc_sub_banks = 2,
        use_shared_ext_mem = true,
        ex_read_from_acc=false,
        ex_write_to_spad=false,
        hardcode_d_to_garbage_addr = true,
        headerFileName = "gemmini_params_xpurt_dual_bf16.h",
        acc_latency = 3,
        dataflow = Dataflow.WS,
        mesh_output_delay = 3
      )))
      InModuleBody {
        val spad_mask_len = int_gemmini.spad.module.spad_mems(0).mask_len
        val spad_data_len = int_gemmini.spad.module.spad_mems(0).mask_elem.getWidth
        val acc_mask_len = int_gemmini.spad.module.acc_mems(0).mask_len
        val acc_data_len = int_gemmini.spad.module.acc_mems(0).mask_elem.getWidth
        val shared_mem = Module(new SharedExtMem(
          int_gemmini.config.sp_banks, int_gemmini.config.acc_banks, int_gemmini.config.acc_sub_banks,
          int_gemmini.config.sp_bank_entries, spad_mask_len, spad_data_len,
          int_gemmini.config.acc_bank_entries / int_gemmini.config.acc_sub_banks, acc_mask_len, acc_data_len
        ))
        shared_mem.io.in(0) <> int_gemmini.module.ext_mem_io.get
        shared_mem.io.in(1) <> fp_gemmini.module.ext_mem_io.get
      }
      fp_gemmini
    }
    up(BuildRoCC) ++ Seq(int_fn, fp_fn)
  }
})

class XpurtFsDualGemminiInt8Bf16Config extends Config(
  new WithXpurtFsDualGemmini ++
  new saturn.rocket.WithRocketVectorUnit(256, 128, XpurtFsVec.ref) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

// ---------------------------------------------------------------------------
// Saturn VLEN / DLEN variants (Gemmini 16x16 fixed). SBW = max(128, DLEN).
class XpurtFsV256D256Config extends Config(
  new gemmini.DefaultGemminiConfig(XpurtFsGemmini.g16) ++
  new saturn.rocket.WithRocketVectorUnit(256, 256, XpurtFsVec.ref) ++
  new chipyard.config.WithSystemBusWidth(256) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

class XpurtFsV512D128Config extends Config(
  new gemmini.DefaultGemminiConfig(XpurtFsGemmini.g16) ++
  new saturn.rocket.WithRocketVectorUnit(512, 128, XpurtFsVec.ref) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

class XpurtFsV512D256Config extends Config(
  new gemmini.DefaultGemminiConfig(XpurtFsGemmini.g16) ++
  new saturn.rocket.WithRocketVectorUnit(512, 256, XpurtFsVec.ref) ++
  new chipyard.config.WithSystemBusWidth(256) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

class XpurtFsV1024D256Config extends Config(
  new gemmini.DefaultGemminiConfig(XpurtFsGemmini.g16) ++
  new saturn.rocket.WithRocketVectorUnit(1024, 256, XpurtFsVec.ref) ++
  new chipyard.config.WithSystemBusWidth(256) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

// Saturn with its integrated int8 outer-product unit (opu-fp8 Saturn branch),
// as an alternative matrix engine next to Gemmini.
class XpurtFsV256D128OpuConfig extends Config(
  new gemmini.DefaultGemminiConfig(XpurtFsGemmini.g16) ++
  new saturn.rocket.WithRocketVectorUnit(256, 128, XpurtFsVec.opu) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new freechips.rocketchip.rocket.WithNHugeCores(1) ++
  new chipyard.config.AbstractConfig)

// ---------------------------------------------------------------------------
// Shuttle host + Saturn + 256 KB TCM + Gemmini. On Shuttle the RoCC (Gemmini DMA)
// master port goes through the TCM adjuster, so Saturn and Gemmini share the TCM.
class XpurtFsShuttleTcmConfig extends Config(
  new gemmini.DefaultGemminiConfig(XpurtFsGemmini.g16) ++
  new saturn.shuttle.WithShuttleVectorUnit(256, 128, XpurtFsVec.ref) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new shuttle.common.WithTCM(size = 256L << 10) ++
  new shuttle.common.WithShuttleTileBeatBytes(16) ++
  new shuttle.common.WithNShuttleCores(1) ++
  new chipyard.config.AbstractConfig)

// ---------------------------------------------------------------------------
// Multi-unit hosts
// Heterogeneous: hart 0 = Rocket + Saturn V256D128, hart 1 = Rocket + Gemmini 16x16.
class XpurtFsHeteroConfig extends Config(
  new chipyard.config.WithMultiRoCC ++
  new chipyard.config.WithMultiRoCCGemmini(1)(XpurtFsGemmini.g16) ++
  new saturn.rocket.WithRocketVectorUnit(256, 128, XpurtFsVec.ref, cores = Some(Seq(0))) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new freechips.rocketchip.rocket.WithNHugeCores(2) ++
  new chipyard.config.AbstractConfig)

// Two Saturn tiles, one Gemmini (on hart 0): three schedulable units.
class XpurtFsDualSaturnOneGemminiConfig extends Config(
  new chipyard.config.WithMultiRoCC ++
  new chipyard.config.WithMultiRoCCGemmini(0)(XpurtFsGemmini.g16) ++
  new saturn.rocket.WithRocketVectorUnit(256, 128, XpurtFsVec.ref) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new freechips.rocketchip.rocket.WithNHugeCores(2) ++
  new chipyard.config.AbstractConfig)

// Two tiles, each Saturn V256D128 + Gemmini 16x16 (same SoC as the deployed
// REFV256D128DualRocketGemminiConfig fixed3 image).
class XpurtFsDualConfig extends Config(
  new gemmini.DefaultGemminiConfig(XpurtFsGemmini.g16) ++
  new saturn.rocket.WithRocketVectorUnit(256, 128, XpurtFsVec.ref) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new freechips.rocketchip.rocket.WithNHugeCores(2) ++
  new chipyard.config.AbstractConfig)
