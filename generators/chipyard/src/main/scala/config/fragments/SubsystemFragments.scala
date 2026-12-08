package chipyard.config

import org.chipsalliance.cde.config.{Config}
import freechips.rocketchip.subsystem._
import freechips.rocketchip.resources.{DTSTimebase}
import sifive.blocks.inclusivecache.{InclusiveCachePortParameters, L2EarlyAcquireParams, L2RripParams, L2PageAheadParams}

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
  l2OuterBuffer: InclusiveCachePortParameters = InclusiveCachePortParameters.flowAE.copy(
    a = freechips.rocketchip.diplomacy.BufferParams.default,
    d = freechips.rocketchip.diplomacy.BufferParams.default),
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
  case InclusiveCacheKey => up(InclusiveCacheKey).copy(bufOuterInterior = l2OuterBuffer)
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

// L2EarlyAcquire8: reserve two incoming Grant lines per bank before overlapping a victim probe.
class WithBoomL2EarlyAcquire(holdSlots: Int = 2) extends Config((site, here, up) => {
  case InclusiveCacheKey => up(InclusiveCacheKey).copy(
    earlyAcquire = Some(L2EarlyAcquireParams(holdSlots)))
})

// L2HintDuelRRIP (struct design, l2): 2-bit SRRIP replacement for the L2 (per-line RRPV, a stored per-set victim read
// alongside the directory, rows owned by the set's ABC MSHR and written back a cycle after it finishes), with prefetch-
// Hint fills inserted at RRPV 2 or 3 by a per-bank set duel (16 near / 16 far leader sets, a 10-bit PSEL). Core and
// L1D-prefetch fills insert at 2; core hits go to 0, L1D-prefetch hits to min(age, 1). Must sit LEFT of
// WithInclusiveCache (which builds InclusiveCacheKey without `up`). hintDuel = false: every Hint fill at 3;
// (enable = false) builds the parent's LFSR replacement.
class WithBoomL2HintDuelRRIP(enable: Boolean = true, hintDuel: Boolean = true) extends Config((site, here, up) => {
  case InclusiveCacheKey => up(InclusiveCacheKey).copy(rrip = if (enable) Some(L2RripParams(hintDuel)) else None)
})

// L2ResponseBypass (struct design, l2): fastHit -- a clean A-channel hit (AcquireBlock NtoB/NtoT, Get; no probe, no
// directory write bypass on the set, quiet SourceD) has its D sent to SourceD by the bank scheduler in the
// directory-result cycle (hit A->D 4 -> 3); fillForward -- a full-block GrantData / AccessAckData refill that is not
// parked or replayed by L2EarlyAcquire8 is forwarded beat by beat to the inner D the cycle after it arrives (DRAM refill
// A->D -2), as iter_10's L2FillForward. Must sit LEFT of WithInclusiveCache (which builds InclusiveCacheKey without up).
class WithBoomL2ResponseBypass(fastHit: Boolean = true, fillForward: Boolean = true) extends Config((site, here, up) => {
  case InclusiveCacheKey => up(InclusiveCacheKey).copy(fastHit = fastHit, fillForward = fillForward)
})

// L2PageAhead (struct design, l2): an L2-internal, page-bounded, tagged next-N-line prefetcher (one engine per L2,
// shared by the banks; L2PageAhead.scala). A bank's core / L1D-prefetch Acquire or Get miss, or the first use of a line
// the engine prefetched, at offset o of a 4 KiB page lets it prefetch up to line min(o + N, 63) of that page (a 16-entry
// LRU page table of seen / next / limit). Prefetches are internal Hint PREFETCH_READs through each bank's SinkX (own
// 1-entry queue behind a 4-entry engine queue): no D, no probe, no Grant hold, nothing on a hit, a Hint fill (TIP, no
// clients) on a miss; presented only when SinkA was idle the cycle before, >= 8 of the 20 ABC MSHRs are free and < 4
// hold internal prefetches. Degree N in {0, 1, 2, 4, 8} (start 8): halves / doubles every 256 internal fills by their
// first-use rate (< 30% / >= 60%); N = 0 re-probes at 1 after 1,024 training events. Must sit LEFT of
// WithInclusiveCache (which builds InclusiveCacheKey without `up`). (enable = false) builds the parent.
class WithBoomL2PageAhead(enable: Boolean = true, degree: Int = 8, pages: Int = 16) extends Config((site, here, up) => {
  case InclusiveCacheKey => up(InclusiveCacheKey).copy(pageAhead = if (enable) Some(L2PageAheadParams(degree, pages)) else None)
})

// WithMiracleGro: the L2 and memory-system optimizations found by the MiracleGro design-space exploration (the BOOM
// core half is boom.v5.common.WithMiracleGro). Must sit RIGHT of WithTileBusTracer (WithBoomLowLatencyMissPath sets
// the tile crossing the tracer's instret mode checks, and the tracer must be left of WithBoomStreamAheadL2Prefetch's
// prefetchers to trace their Hints) and LEFT of WithNMegaBoomsBigCaches and WithInclusiveCache.
class WithMiracleGro extends Config(
  new WithBoomMemIdPool ++                      // MemIdPool (memory_system): unique AXI ID per outstanding DRAM read (16-ID pool, port unchanged)
  new WithBoomL2ResponseBypass ++               // L2ResponseBypass (l2): clean-hit D from the directory-result cycle; refill beats forwarded to the inner D
  new WithBoomL2PageAhead ++                    // L2PageAhead (l2): L2-internal page-bounded tagged next-8-line prefetcher, 16-page LRU table, accuracy-throttled degree
  new WithBoomL2HintDuelRRIP ++                 // L2HintDuelRRIP (l2): 2-bit SRRIP L2 replacement, set-dueled RRPV 2/3 insertion of Hint fills
  new WithBoomL2EarlyAcquire(holdSlots = 2) ++  // L2EarlyAcquire8 (l2)
  new WithBoomLowLatencyMissPath ++             // LowLatencyMissPath (memory_system): MSHRs + registered tile crossing + L2 outer A/D registered, E flow
  new WithBoomStreamAheadL2Prefetch             // memory_system: StreamAhead (right of WithTileBusTracer, left of WithInclusiveCache)
)
