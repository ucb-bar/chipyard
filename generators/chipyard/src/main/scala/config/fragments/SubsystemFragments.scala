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
//  - Tile<->sbus crossing: flow 2-entry queues (a beat passes in the cycle it arrives when the queue is empty; enqueue
//    ready stays registered, so no ready path crosses the tile boundary).
//  - L2 memory-side (outer, interior) buffers flowAE (flow on A and E, none on B/C/D) instead of `full`: 2 cycles off
//    every L2 miss. flowAE is the documented minimum for the outer port (SourceA/SourceE take the channel ready).
// Must sit LEFT of WithNMegaBoomsBigCaches (maps over its tiles) and of WithInclusiveCache (builds InclusiveCacheKey
// without `up`), and RIGHT of WithTileBusTracer (whose instret mode checks the final crossing is a SynchronousCrossing).
// Fallbacks, each cut separately: acquireOnAlloc / earlyRestart / flowResp / fastPrefetchHit = false,
// crossingBuffer = BufferParams.default, l2OuterBuffer = InclusiveCachePortParameters.full.
// The flow tile crossing (latency 0 each way) must not leave a combinational A->D round trip from the tile to the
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
  crossingBuffer: freechips.rocketchip.diplomacy.BufferParams = freechips.rocketchip.diplomacy.BufferParams(2, true, false),
  l2OuterBuffer: InclusiveCachePortParameters = InclusiveCachePortParameters.flowAE,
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

// TimingL2RequestHead (timing): the L2 scheduler's request ListBuffer keeps a register copy of every queue's head entry
// (InclusiveCacheParams.requestHeadCache -> ListBufferParameters.headCache), so requests.io.data -- the queued request
// the scheduled MSHR reloads -- is one read indexed by that MSHR instead of the chained data(head(index)) reads. All of
// the L2 bank scheduler's worst paths (an MSHR's request_set -> MSHR select -> head read -> data read -> repeat compare
// -> the reloading MSHR's plan registers / L2EarlyAcquire hold registers) went through those two reads. No behavior
// change (the copy follows the head pointer); costs 3 x mshrs queued-request entries of flops per bank.
// Must sit LEFT of WithInclusiveCache (which builds InclusiveCacheKey without `up`). (enable = false) builds the parent.
class WithBoomTimingL2RequestHead(enable: Boolean = true) extends Config((site, here, up) => {
  case InclusiveCacheKey => up(InclusiveCacheKey).copy(requestHeadCache = enable)
})

// TimingL2OuterD (timing): the L2's outer (memory-side) D channel gets its registered 2-entry buffer back (SinkD's
// outerBuf.d: BufferParams.default) while A / E stay flow as LowLatencyMissPath set them. With flowAE's d = none, the
// memory port's AXI4 yank queue, TLToAXI4, the mbus crossbar and the cork ran combinationally into each bank's SinkD,
// its BankedStore write arbitration and SourceD's s3 bypass compare / data registers. Valid / data and ready are all
// registered; cost: 1 cycle on every L2 refill from memory.
// Must sit LEFT of WithBoomLowLatencyMissPath (it edits the outer buffers that fragment sets) and of WithInclusiveCache.
// WithBoomTimingL2OuterD(BufferParams.none) builds the parent.
class WithBoomTimingL2OuterD(
  d: freechips.rocketchip.diplomacy.BufferParams = freechips.rocketchip.diplomacy.BufferParams.default
) extends Config((site, here, up) => {
  case InclusiveCacheKey => up(InclusiveCacheKey).copy(bufOuterInterior = up(InclusiveCacheKey).bufOuterInterior.copy(d = d))
})

// TimingL2FastPop (timing): the L2 bank scheduler's MSHR refill path off the MSHR arbiter and off the inner A channel.
//  - The request ListBuffer is a ListBufferFastPop: one-hot pop / push selects; a copy of each entry's successor, so a
//    pop's new head entry is nextData(head) (one read after the head read, not data(next(head))); whether a pop empties
//    its queue comes from registers (a push into a queue the pop empties is a push into an empty queue).
//  - Each MSHR's refill (its highest-priority queue head) and that refill's tag compare are preselected from the queue
//    head / valid registers, so the reloading MSHR's allocate bits, repeat compare and the directory-lookup decision no
//    longer follow the arbiter -> encoded pop index -> head read chain.
//  - No new request bypasses the queues into the MSHR that reloads in its cycle: it waits a cycle (the MSHR is then
//    free, or busy with its refill), so the MSHR plan registers (repeat reload: a clean scheduler strobe) no longer
//    depend on the inner A channel's set match. Cost: a cycle for a request that meets its set's MSHR in that MSHR's
//    last schedule cycle with an empty class queue (rare; a same-line request then takes a fresh directory lookup).
// The DigitalTop's L2 walls this targets: mshrs_N/request_set -> select -> head / next / data reads -> requests/
// headData (114 paths), -> requests.io.data -> repeat compare -> MSHR plan registers (26), and the tile's inner A ->
// sbus xbar -> set match -> bypass -> MSHR plan registers (8). Needs WithBoomTimingL2RequestHead (requestHeadCache).
// DSE iter 29 adds three bit-identical rewrites under the same flag (Scheduler.scala, SourceD.scala): the tracker's
// repeat check from the per-MSHR lb_refill_tag_mismatch, the prefetch-use counters' late increment selecting ctr + k
// from separate incrementer instances, and SourceD's s3 bypass registers fed by a Shannon split on bs_wadr.ready.
// Must sit LEFT of WithInclusiveCache (which builds InclusiveCacheKey without `up`). (enable = false) builds the parent.
class WithBoomTimingL2FastPop(enable: Boolean = true) extends Config((site, here, up) => {
  case InclusiveCacheKey => up(InclusiveCacheKey).copy(requestFastPop = enable)
})

// TimingL2InnerA (timing, optional): a registered 2-entry queue on each L2 bank's inner A channel, inside SinkA
// (bufInnerInterior.a = BufferParams.default; the exterior flowAD buffer stays). The tile's registered crossing ->
// sbus xbar -> flow buffer path no longer runs into the bank scheduler's set match / MSHR allocation / request
// ListBuffer push / directory read, and those paths become reg2reg inside InclusiveCacheBankScheduler. Cost: one
// cycle on every A-channel request (Acquire / Get / Put / Hint) into the L2. Must sit LEFT of WithInclusiveCache.
// WithBoomTimingL2InnerA(BufferParams.none) builds the parent.
class WithBoomTimingL2InnerA(
  a: freechips.rocketchip.diplomacy.BufferParams = freechips.rocketchip.diplomacy.BufferParams.default
) extends Config((site, here, up) => {
  case InclusiveCacheKey => up(InclusiveCacheKey).copy(bufInnerInterior = up(InclusiveCacheKey).bufInnerInterior.copy(a = a))
})

// TimingL2SelCopy (timing, DSE iter 34): the L2 bank scheduler's MSHR round-robin grant computed again in separate
// SchedulerGrant instances for the MSHRs' schedule-ready strobes, their allocation strobes and the SourceD request (the
// same function; hierarchy is kept, so synthesis cannot merge them behind one select). The parent's select drove ~300
// loads per bit, buffered as a ~30-stage chain in front of the MSHR state registers (request_set -> BC/C stall compare
// -> select -> chain -> s_retire, -2066 ps). Also: SourceD's request bits / fast slot select on "an MSHR requests D"
// (registered d valids) instead of the selected d valid, and FastHit's hit test per directory way beside its tag
// compare (Directory.fastOk) instead of on the hit way's selected state / clients (directory SRAM -> FastHit ->
// BankedStore RW0_en, the bank sub-block's worst path). Cycle-identical. Needs WithInclusiveCache to its right.
// (enable = false) builds the parent.
class WithBoomTimingL2SelCopy(enable: Boolean = true) extends Config((site, here, up) => {
  case InclusiveCacheKey => up(InclusiveCacheKey).copy(schedSelCopy = enable)
})

// TimingL2SourceCReg (timing, DSE iter 34): SourceC accepts a dirty victim (ReleaseData / ProbeAckData) into its
// request register and issues the first BankedStore read the cycle after, so the scheduler's MSHR select (~6 ns of
// MSHR state -> grant -> schedule.c) no longer runs through SourceC's read request and SourceD's eviction hazard
// compare into the BankedStore arbitration, where SourceC outranks SinkD's refill writes: the cones MSHR s_release /
// request_set -> ... -> SinkD -> MSHR w_grant / w_grantlast / w_releaseack (-2067) and -> cc_banks RW0_en / RW0_wdata
// (-2048) end at SourceC's registers. Cost: each dirty eviction's data leaves one cycle later (clean Releases and
// ProbeAcks without data are unchanged); a Grant parked behind the victim (L2EarlyAcquire8) may wait that cycle.
// Needs WithInclusiveCache to its right. (enable = false) builds the parent.
class WithBoomTimingL2SourceCReg(enable: Boolean = true) extends Config((site, here, up) => {
  case InclusiveCacheKey => up(InclusiveCacheKey).copy(sourceCReg = enable)
})

// TimingL2OuterA (timing, DSE iter 34): the L2's outer (memory-side) A channel gets a registered 2-entry buffer
// (SourceA's outerBuf.a = BufferParams.default) in place of LowLatencyMissPath's flow buffer; E stays flow, D as set by
// WithBoomTimingL2OuterD. With the flow A, the bank scheduler's MSHR select ran through SourceA, the cork, the mbus
// crossbar, TLToAXI4 (count_N, -2035), the AXI4 ID pool and the yank queues (Queue1_BundleMap full, -2067) in one
// cycle. Cost: one cycle on every L2 request to memory (Acquire); A ready was already registered.
// Must sit LEFT of WithBoomLowLatencyMissPath (it edits the outer buffers that fragment sets) and of WithInclusiveCache.
// (enable = false) builds the parent.
class WithBoomTimingL2OuterA(enable: Boolean = true) extends Config((site, here, up) => {
  case InclusiveCacheKey => up(InclusiveCacheKey).copy(bufOuterInterior = up(InclusiveCacheKey).bufOuterInterior.copy(
    a = if (enable) freechips.rocketchip.diplomacy.BufferParams.default else up(InclusiveCacheKey).bufOuterInterior.a))
})
