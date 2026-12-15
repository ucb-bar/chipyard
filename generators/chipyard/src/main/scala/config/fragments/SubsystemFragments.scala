package chipyard.config

import org.chipsalliance.cde.config.{Config}
import freechips.rocketchip.subsystem._
import freechips.rocketchip.resources.{DTSTimebase}
import sifive.blocks.inclusivecache.{InclusiveCachePortParameters}

// Replaces the L2 with a broadcast manager for maintaining coherence
class WithBroadcastManager extends Config((site, here, up) => {
  case SubsystemBankedCoherenceKey => up(SubsystemBankedCoherenceKey, site).copy(coherenceManager = CoherenceManagerWrapper.broadcastManager)
})

class WithBroadcastParams(params: BroadcastParams) extends Config((site, here, up) => {
  case BroadcastKey => params
})

class WithSystemBusWidth(bitWidth: Int) extends Config((site, here, up) => {
  case SystemBusKey => up(SystemBusKey, site).copy(beatBytes=bitWidth/8)
})

class WithInclusiveCacheWriteBytes(b: Int) extends Config((site, here, up) => {
  case InclusiveCacheKey => up(InclusiveCacheKey).copy(writeBytes = b)
})

// LowLatencyMissPath (struct design, memory_system): a shorter L1D miss round trip, as one mixin for the BOOM tile and
// the L2 (it lives here because the BOOM generator cannot see InclusiveCacheKey).
//  - BOOM MSHRs (BoomCoreParams mshr* flags): Acquire in the allocation cycle, early restart from the grant beat, flow
//    response queue, fast drain of a parked next-line prefetch (which re-arms the next-line prefetcher).
//  - Tile<->sbus crossing: registered 2-entry queues (BufferParams.default; timing: the flow queues put the L1D MSHR
//    Acquire, the sbus, the D queue and the LSU load wakeup in one path into the issue queues). Cost: 1 cycle each way
//    on every L1I / L1D miss, prefetch and MMIO access.
//  - L2 memory-side (outer, interior) buffers: registered A and D (BufferParams.default; timing: a flow A ran the bank
//    scheduler's MSHR select through SourceA, the cork, the mbus, TLToAXI4 and the AXI4 ID pool in one cycle; with no D
//    buffer the memory port ran combinationally into SinkD / SourceD), flow E, none on B/C. flowAE is the documented
//    minimum for the outer port (SourceA/SourceE take the channel ready).
// Must sit LEFT of WithNMegaBoomsBigCaches (maps over its tiles) and of WithInclusiveCache (builds InclusiveCacheKey
// without `up`), and RIGHT of WithTileBusTracer (whose instret mode checks the final crossing is a SynchronousCrossing).
// Fallbacks, each cut separately: acquireOnAlloc / earlyRestart / flowResp / fastPrefetchHit = false,
// l2OuterBuffer = InclusiveCachePortParameters.full. Lower latency, longer paths: crossingBuffer = BufferParams(2, true,
// false) (flow queues), l2OuterBuffer = InclusiveCachePortParameters.flowAE (flow A, no D buffer).
// A flow tile crossing (latency 0 each way) must not leave a combinational A->D round trip from the tile to the
// zero-latency (concurrency-0) register devices behind the control bus (CLINT, debug, boot/clock/reset regs, the
// tile's BOOM MMIO devices), whose sbus->cbus crossing is NoCrossing by default: the BOOM I-cache requires
// minLatency > 0 (it latches its victim way when the Get fires) and BoomIOMSHR only accepts its ack after the
// request cycle. So the control bus gets a registered crossing (cbusCrossing): MMIO latency is the parent's, while
// L1 misses to the L2 (minLatency 2) keep the flow crossing.
class WithBoomLowLatencyMissPath(
  acquireOnAlloc: Boolean = true,
  earlyRestart: Boolean = true,
  flowResp: Boolean = true,
  fastPrefetchHit: Boolean = true,
  crossingBuffer: freechips.rocketchip.diplomacy.BufferParams = freechips.rocketchip.diplomacy.BufferParams.default,
  // MiracleGro registers the L2 outer A/D (flowAE with registered A and D). That is part of their L2 tuning, which this
  // setup does not take: None leaves the cache's outer buffers unchanged.
  l2OuterBuffer: Option[InclusiveCachePortParameters] = None,
  cbusCrossing: freechips.rocketchip.prci.ClockCrossingType = freechips.rocketchip.prci.SynchronousCrossing()
) extends Config((site, here, up) => {
  case TilesLocated(InSubsystem) => up(TilesLocated(InSubsystem), site) map {
    case tp: boom.v5.common.BoomTileAttachParams => tp.copy(
      tileParams = tp.tileParams.copy(core = tp.tileParams.core.copy(
        mshrAcquireOnAlloc  = acquireOnAlloc,
        mshrEarlyRestart    = earlyRestart,
        mshrFlowResp        = flowResp,
        mshrFastPrefetchHit = fastPrefetchHit)),
      crossingParams = tp.crossingParams.copy(
        crossingType = freechips.rocketchip.prci.SynchronousCrossing(crossingBuffer)))
    case other => other
  }
  case InclusiveCacheKey if l2OuterBuffer.isDefined => up(InclusiveCacheKey).copy(bufOuterInterior = l2OuterBuffer.get)
  case SbusToCbusXTypeKey => cbusCrossing
})

// MemIdPool (struct design, memory_system): the AXI4 memory port gives every outstanding DRAM read (and write) an ID
// of its own out of the port's 16 (AXI4IdPool), instead of AXI4IdIndexer's low-4-bit fold. Under the fold, MSHR i of
// every L2 bank reads with ID (2i+1)%16 (TLCacheCork: source<<1|1; mbus bank offsets are multiples of 64), and the
// DRAM model's AXI front end (mm_dramsim2 read_id_busy) serves same-ID reads one at a time.
class WithBoomMemIdPool(enable: Boolean = true) extends Config((site, here, up) => {
  case MemPortIdPool => enable
})

// Adds buffers on the interior of the inclusive LLC, to improve PD
class WithInclusiveCacheInteriorBuffer(buffer: InclusiveCachePortParameters = InclusiveCachePortParameters.full) extends Config((site, here, up) => {
  case InclusiveCacheKey => up(InclusiveCacheKey).copy(bufInnerInterior=buffer, bufOuterInterior=buffer)
})

// Adds buffers on the exterior of the inclusive LLC, to improve PD
class WithInclusiveCacheExteriorBuffer(buffer: InclusiveCachePortParameters = InclusiveCachePortParameters.full) extends Config((site, here, up) => {
  case InclusiveCacheKey => up(InclusiveCacheKey).copy(bufInnerExterior=buffer, bufOuterExterior=buffer)
})

/** Use asynchronous reset for Rocket Chip's Debug Module. */
class WithAsyncResetRocketSubsystem extends Config((_, _, _) => {
  case SubsystemResetSchemeKey => ResetAsynchronous
})

// The MiracleGro L2 fragments (WithBoomL2EarlyAcquire, WithBoomL2HintDuelRRIP, WithBoomL2ResponseBypass,
// WithBoomL2PageAhead) need ucb-bar's rocket-chip-inclusive-cache, which this setup does not use: the cache here is the
// clustered-coherency one (non-last-level probes).

// WithMiracleGro: the memory-system half of the MiracleGro design-space exploration (the BOOM core half is
// boom.v5.common.WithMiracleGro), without its L2 features (see above). Must sit RIGHT of WithTileBusTracer
// (WithBoomLowLatencyMissPath sets the tile crossing the tracer's instret mode checks, and the tracer must be left of
// WithBoomStreamAheadL2Prefetch's prefetchers to trace their Hints) and LEFT of WithNMegaBoomsBigCaches and
// WithInclusiveCache.
class WithMiracleGro extends Config(
  new WithBoomMemIdPool ++                      // MemIdPool (memory_system): unique AXI ID per outstanding DRAM read (16-ID pool, port unchanged)
  new WithBoomLowLatencyMissPath ++             // LowLatencyMissPath (memory_system): BOOM MSHR flags + registered tile crossing (L2 outer buffers unchanged)
  new WithBoomStreamAheadL2Prefetch             // memory_system: StreamAhead (right of WithTileBusTracer, left of WithInclusiveCache)
)
