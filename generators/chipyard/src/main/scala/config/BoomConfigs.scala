package chipyard

import org.chipsalliance.cde.config.{Config}

// ---------------------
// BOOM V3 Configs
// Performant, stable baseline
// ---------------------

class SmallBoomV3Config extends Config(
  new boom.v3.common.WithNSmallBooms(1) ++                          // small boom config
  new chipyard.config.AbstractConfig)

// BOOM with a tile PMU in each tile, read over MMIO.
class SmallBoomV3PMUConfig extends Config(
  new boom.v3.common.WithTilePMU() ++
  new SmallBoomV3Config)

class DualSmallBoomV3PMUConfig extends Config(
  new boom.v3.common.WithTilePMU() ++
  new DualSmallBoomV3Config)

class MediumBoomV3PMUConfig extends Config(
  new boom.v3.common.WithTilePMU() ++
  new MediumBoomV3Config)

class MediumBoomV3Config extends Config(
  new boom.v3.common.WithNMediumBooms(1) ++                         // medium boom config
  new chipyard.config.AbstractConfig)

class LargeBoomV3Config extends Config(
  new boom.v3.common.WithNLargeBooms(1) ++                          // large boom config
  new chipyard.config.WithSystemBusWidth(128) ++
  new chipyard.config.AbstractConfig)

class MegaBoomV3Config extends Config(
  new boom.v3.common.WithNMegaBooms(1) ++                           // mega boom config
  new chipyard.config.WithSystemBusWidth(128) ++
  new chipyard.config.AbstractConfig)

class DualSmallBoomV3Config extends Config(
  new boom.v3.common.WithNSmallBooms(2) ++                          // 2 boom cores
  new chipyard.config.AbstractConfig)

class Cloned64MegaBoomV3Config extends Config(
  new boom.v3.common.WithCloneBoomTiles(63, 0) ++
  new boom.v3.common.WithNMegaBooms(1) ++                           // mega boom config
  new chipyard.config.WithSystemBusWidth(128) ++
  new chipyard.config.AbstractConfig)

class LoopbackNICLargeBoomV3Config extends Config(
  new chipyard.harness.WithLoopbackNIC ++                        // drive NIC IOs with loopback
  new icenet.WithIceNIC ++                                       // build a NIC
  new boom.v3.common.WithNLargeBooms(1) ++
  new chipyard.config.WithSystemBusWidth(128) ++
  new chipyard.config.AbstractConfig)

class MediumBoomV3CosimConfig extends Config(
  new chipyard.harness.WithCospike ++                            // attach spike-cosim
  new chipyard.config.WithTraceIO ++                             // enable the traceio
  new boom.v3.common.WithNMediumBooms(1) ++
  new chipyard.config.AbstractConfig)

class dmiCheckpointingMediumBoomV3Config extends Config(
  new chipyard.config.WithNPMPs(0) ++                            // remove PMPs (reduce non-core arch state)
  new chipyard.harness.WithSerialTLTiedOff ++                    // don't attach anything to serial-tl
  new chipyard.config.WithDMIDTM ++                              // have debug module expose a clocked DMI port
  new boom.v3.common.WithNMediumBooms(1) ++
  new chipyard.config.AbstractConfig)

class dmiMediumBoomV3CosimConfig extends Config(
  new chipyard.harness.WithCospike ++                            // attach spike-cosim
  new chipyard.config.WithTraceIO ++                             // enable the traceio
  new chipyard.harness.WithSerialTLTiedOff ++                    // don't attach anythint to serial-tl
  new chipyard.config.WithDMIDTM ++                              // have debug module expose a clocked DMI port
  new boom.v3.common.WithNMediumBooms(1) ++
  new chipyard.config.AbstractConfig)

class SimBlockDeviceMegaBoomV3Config extends Config(
  new chipyard.harness.WithSimBlockDevice ++                     // drive block-device IOs with SimBlockDevice
  new testchipip.iceblk.WithBlockDevice ++                       // add block-device module to peripherybus
  new boom.v3.common.WithNMegaBooms(1) ++                        // mega boom config
  new chipyard.config.WithSystemBusWidth(128) ++
  new chipyard.config.AbstractConfig)

// ---------------------
// BOOM V4 Configs
// Less stable and performant, but with more advanced micro-architecture
// Use for PD exploration
// ---------------------

class SmallBoomV4Config extends Config(
  new boom.v4.common.WithNSmallBooms(1) ++                          // small boom config
  new chipyard.config.AbstractConfig)

class MediumBoomV4Config extends Config(
  new boom.v4.common.WithNMediumBooms(1) ++                         // medium boom config
  new chipyard.config.AbstractConfig)

class LargeBoomV4Config extends Config(
  new boom.v4.common.WithNLargeBooms(1) ++                          // large boom config
  new chipyard.config.WithSystemBusWidth(128) ++
  new chipyard.config.AbstractConfig)

class MegaBoomV4Config extends Config(
  new boom.v4.common.WithNMegaBooms(1) ++                           // mega boom config
  new chipyard.config.WithSystemBusWidth(128) ++
  new chipyard.config.AbstractConfig)

class DualSmallBoomV4Config extends Config(
  new boom.v4.common.WithNSmallBooms(2) ++                          // 2 boom cores
  new chipyard.config.AbstractConfig)

class Cloned64MegaBoomV4Config extends Config(
  new boom.v4.common.WithCloneBoomTiles(63, 0) ++
  new boom.v4.common.WithNMegaBooms(1) ++                           // mega boom config
  new chipyard.config.WithSystemBusWidth(128) ++
  new chipyard.config.AbstractConfig)

class MediumBoomV4CosimConfig extends Config(
  new chipyard.harness.WithCospike ++                            // attach spike-cosim
  new chipyard.config.WithTraceIO ++                             // enable the traceio
  new boom.v4.common.WithNMediumBooms(1) ++
  new chipyard.config.AbstractConfig)

class dmiCheckpointingMediumBoomV4Config extends Config(
  new chipyard.config.WithNPMPs(0) ++                            // remove PMPs (reduce non-core arch state)
  new chipyard.harness.WithSerialTLTiedOff ++                    // don't attach anything to serial-tl
  new chipyard.config.WithDMIDTM ++                              // have debug module expose a clocked DMI port
  new boom.v4.common.WithNMediumBooms(1) ++
  new chipyard.config.AbstractConfig)

class dmiMediumBoomV4CosimConfig extends Config(
  new chipyard.harness.WithCospike ++                            // attach spike-cosim
  new chipyard.config.WithTraceIO ++                             // enable the traceio
  new chipyard.harness.WithSerialTLTiedOff ++                    // don't attach anythint to serial-tl
  new chipyard.config.WithDMIDTM ++                              // have debug module expose a clocked DMI port
  new boom.v4.common.WithNMediumBooms(1) ++
  new chipyard.config.AbstractConfig)

class SimBlockDeviceMegaBoomV4Config extends Config(
  new chipyard.harness.WithSimBlockDevice ++                     // drive block-device IOs with SimBlockDevice
  new testchipip.iceblk.WithBlockDevice ++                       // add block-device module to peripherybus
  new boom.v4.common.WithNMegaBooms(1) ++                        // mega boom config
  new chipyard.config.WithSystemBusWidth(128) ++
  new chipyard.config.AbstractConfig)


//*****************************************************************
// Boom v5 configs
//*****************************************************************

class MegaBoomMGBigCacheConfig extends Config(
  new boom.v5.common.WithBoomMulDivChain ++                    // MulDivChain (function_units): MUL-to-use 2 (E+1 product bypass, register-read wakeup); divider without tail / response gap; +/-2 shortcut frees the divider
  new boom.v5.common.WithBoomWalkOverlap ++                    // WalkOverlap (dcache_dtlb): finished PTW leaf slots complete while the walker FSM is busy (sizes: ParallelWalk 3 slots, TranslationReach 8-way / PTE$ 64 below)
  new boom.v5.common.WithBoomMshrRotate ++                     // struct: remove the stale registered allocation candidate bubble
  new boom.v5.common.WithBoomBoundForwardRefire ++             // struct: owned H+3 refire service, effective LDQ index registered
  new boom.v5.common.WithBoomDivAlignNoTail ++                 // struct: early word / +/-2 response; iterative busy interval retained
  new boom.v5.common.WithBoomF4DecodeBypass ++                  // F4DecodeBypass (fetch): registered F4 packet fills the FB head row's free lanes at decode
  new chipyard.config.WithBoomMemIdPool ++                     // MemIdPool (memory_system): unique AXI ID per outstanding DRAM read (16-ID pool, port unchanged)
  new boom.v5.common.WithBoomRefireSlot ++                     // RefireSlot (lsu): mem-IQ port-1 hold for old LDQ re-fires blocked by incoming ops
  new boom.v5.common.WithBoomSpecHitWake ++                     // SpecHitWake-F (issue): s1 load-hit announce wakeup with a 256 x 2-bit per-PC hit filter, registered per-pipe cancel
  new boom.v5.common.WithBoomFastInstall ++                    // FastInstall-R (dcache_dtlb): clean-victim refills written at beat time, tag after the last beat (hit at grant + ~3)
  new boom.v5.common.WithBoomStreamFillPort ++                  // StreamFillPort (dcache_dtlb): stream fills probe a private L1D tag copy and take a lowest-priority MSHR input (no metaReadArb.in(5) wait)
  new boom.v5.common.WithBoomL1DStreamFill ++                   // L1DStreamFill (dcache_dtlb): confirmed-stream L1D prefetch filled into the cache (P-hit trained, 8 streams, <= 4 lines ahead)
  new chipyard.config.WithBoomL2ResponseBypass ++              // L2ResponseBypass (l2): clean-hit D from the directory-result cycle; refill beats forwarded to the inner D
  new chipyard.config.WithBoomL2PageAhead ++                   // L2PageAhead (l2): L2-internal page-bounded tagged next-8-line prefetcher, 16-page LRU table, accuracy-throttled degree
  new chipyard.config.WithBoomL2HintDuelRRIP ++                 // L2HintDuelRRIP (l2): 2-bit SRRIP L2 replacement, set-dueled RRPV 2/3 insertion of Hint fills
  new boom.v5.common.WithBoomLightFence ++                      // LightFence (ooo): FENCE not unique / no refetch, no refetch after AMOs
  new boom.v5.common.WithBoomSafeLoadPick ++                    // SafeLoadPick (issue): 2nd AGU pick = oldest ready load not predicted to depend on an older store
  new boom.v5.common.WithBoomRetHold ++                         // RetHold (ooo): returns wait at dispatch for their successor packet (no false JALR recovery)
  new boom.v5.common.WithBoomRelaxedAmoStore ++                 // RelaxedAmoStore (ooo): relaxed amoswap rd=x0 decodes as a plain store (no unique ROB drain)
  new boom.v5.common.WithBoomRob192 ++                          // Rob192 (ooo): ROB 128 -> 192 entries (48 rows)
  new boom.v5.common.WithBoomL0RegEntry ++                      // L0RegEntry (fetch): L0 restart path enters F3 on registered f1 directions, TAGE-checked hold; 8-way L0
  new boom.v5.common.WithBoomParallelWalk(leafSlots = 3) ++     // ParallelWalk (memory_system): PTW leaf slots, 1 + leafSlots walks / hella reads in flight (WalkOverlap: 2 -> 3)
  new boom.v5.common.WithBoomICacheFillBypass ++             // ICacheFillBypass (icache_itlb): 1R1W L1I tags (no fetch dropped at fill completion), s2-time early restart + D-beat bypass
  new boom.v5.common.WithBoomICacheStreamFill ++             // ICacheStreamFill (icache_itlb): 2-beat 256-bit L1I refill, 4 fill buffers, next-line PF, early restart
  new chipyard.config.WithBoomL2EarlyAcquire(holdSlots = 2) ++ // L2EarlyAcquire8 (l2)
  new boom.v5.common.WithBoomIntRename180 ++                // IntRename180 (ooo)
  new boom.v5.common.WithBoomConfirmedLoadWake ++            // ConfirmedLoadWake (issue)
  new boom.v5.common.WithBoomDTLBMissQueue ++                // DTLBMissQueue (dcache_dtlb): 4-entry DTLB miss queue + refill bypass
  new boom.v5.common.WithBoomDTLBReach ++                    // DTLBReach64 (dcache_dtlb)
  new boom.v5.common.WithBoomFastRecovery ++                 // FastRecovery (ooo): FastFlushRestore (its ExecuteRedirect half is WithBoomExecuteRedirect below)
  new boom.v5.common.WithBoomTageWayVictim ++                    // TageWayVictim (branch_predictor): slot-way TAGE victim spread over weak / u == 0 ways from an LFSR start
  new boom.v5.common.WithBoomSlotWayTAGE8 ++                 // SlotWay8-TAGE (branch_predictor): TAGE8 128 rows x 8 slot-tagged ways, no loop predictor
  new boom.v5.common.WithBoomTageSC ++                       // TageSC (branch_predictor): statistical corrector on TAGE8 + block-local history + 4 B ghist granularity
  new boom.v5.common.WithBoomTage8RasCkpt ++                 // Tage8RasCkpt (branch_predictor)
  new boom.v5.common.WithBoomL0Fetch ++                      // L0FetchCache (fetch): 4 KiB L0 instruction store, s1 -> f3 fetch path after restarts
  new boom.v5.common.WithBoomSeamlessFetch ++                // SeamlessFetch (fetch)
  new boom.v5.common.WithBoomWideFetch ++                    // WideFetch32 (fetch)
  new boom.v5.common.WithBoomSelectiveSFB ++                 // Selective SFB (decode)
  new boom.v5.common.WithBoomICache64KPLRU ++                // ICache64K8wPLRU (icache_itlb)
  new boom.v5.common.WithBoomSfbPort ++                      // SfbPort3 (function_units): SFB predicate setters issue on int port 3 (predicate wakeup / bypass / write from it)
  new boom.v5.common.WithBoomStoreDataPort ++                // StoreDataPort-Split (function_units): store-data issue port for split stores' data halves
  new boom.v5.common.WithBoomFastMulDiv ++                   // FastMulDiv-R4 (function_units)
  new boom.v5.common.WithBoomITLB128x8 ++
  new boom.v5.common.WithBoomCompactITTAGE ++
  new chipyard.config.WithTileBusTracer(enOnStartup=true, periodicEn=true, intervalPeriod=100000, intervalLength=10000, startInstret=Some(20000000)) ++
  new boom.v5.common.WithBoomOOOEngineCounters ++
  new boom.v5.common.WithBoomTMAPrintfTrigger(trigger=10000000, instretTrigger=true, periodic=true) ++
  new boom.v5.common.WithBoomPipelineTrace(enOnStartup=true, periodicEn=true, intervalPeriod=100000, intervalLength=10000, startInstret=20000000) ++
  new boom.v5.common.WithBoomTMASimDump ++                             // DPI-C dump (Verilator/VCS); also gsim's --dump-tma hook
  new boom.v5.common.WithBoomTMACounters ++
  new boom.v5.common.WithNBoomPerfCounters(16) ++
  new chipyard.config.WithBoomLowLatencyMissPath ++         // LowLatencyMissPath (memory_system): MSHRs + registered tile crossing + L2 outer A/D registered, E flow
  new boom.v5.common.WithBoomBranchTags32 ++                          // decode: BranchTags32 (maxBrCount 20 -> 32 through BoomBranchTagsKey in WithNMegaBoomsBigCaches)
  new boom.v5.common.WithBoomDispatchPack ++                          // decode: DispatchPack (RowPack: one ROB row per fetch-buffer row; RankAdmit: rank-based IQ admission)
  new boom.v5.common.WithBoomReplayWake ++                            // lsu: ReplayWake (same-cycle ld-ld pairs, store-data sleep; no STD-issue hint / re-fire spec wakeup without SpecLoadWakeup)
  new boom.v5.common.WithBoomFastIssue ++                             // issue: FastIssue (dispatch-cycle issue, JMP fast wakeup, drain-aware load ports)
  new boom.v5.common.WithBoomExecuteRedirect ++                       // ooo: ExecuteRedirect (E-cycle / b1 mispredict redirect)
  new chipyard.config.WithBoomStreamAheadL2Prefetch ++                // memory_system: StreamAhead (right of WithTileBusTracer, left of the L2 fragments)
  new boom.v5.common.WithBoomEarlyPredict ++                          // branch_predictor: EarlyPredict (BTB+BIM at f1, TAGE at f2, early RAS)
  new boom.v5.common.WithBoomTranslationReach(l2tlbWays = 8, pteCacheEntries = 64) ++ // dcache_dtlb: TranslationReach (L2 TLB 2048 entries + 2 MiB section; WalkOverlap: 4 -> 8 ways, PTE cache 32 -> 64; L1 DTLB from WithBoomDTLBReach)
  new boom.v5.common.WithBoomLSQRelief ++                             // lsu: LSQRelief (LDQ 64, store-pair commit, drain priority)
  new boom.v5.common.WithBoomOrderGuard2 ++                           // lsu: OrderGuard2 (untranslated-store guard, fast STA retry, store sets; LDQ/STQ 48/64 in WithNMegaBoomsBigCaches)
  new boom.v5.common.WithNMegaBoomsBigCaches(1) ++
  new chipyard.config.WithSystemBusWidth(256) ++
  new freechips.rocketchip.subsystem.WithEdgeDataBits(256) ++
  new chipyard.config.WithInclusiveCacheWriteBytes(32) ++     // moved: overrides after WithInclusiveCache sets base
  new freechips.rocketchip.subsystem.WithNBanks(4) ++
  new freechips.rocketchip.subsystem.WithInclusiveCache(
    capacityKB = 1024,
    nWays = 8
  ) ++
  new freechips.rocketchip.subsystem.WithExtMemSize((1L << 30) * 64) ++   // 64 GB DRAM
  new chipyard.config.AbstractConfig)
