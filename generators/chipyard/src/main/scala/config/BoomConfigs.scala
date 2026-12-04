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
  new boom.v5.common.WithBoomTimingL0MisFanout ++              // timing (iter 34): TAGE's L0 check (l0_mis) off the F3 enqueue data select / enables
  new boom.v5.common.WithBoomTimingSfbLate ++                  // timing (iter 34): F4 SFB conversion with the F3 terms last
  new boom.v5.common.WithBoomTimingFbEnqSel ++                 // timing (iter 34): fetch-buffer enqueue positions / entry writes one-hot
  new boom.v5.common.WithBoomTimingTageBypCmp ++               // timing (iter 34): TAGE write-bypass compares registered from the S1 hash
  new boom.v5.common.WithBoomTimingRasCallAddr ++              // timing (iter 34): FTQ RAS repair call address off the brupdate adder
  new boom.v5.common.WithBoomTimingXcptOH ++                   // timing (iter 34): LSU ordering-failure report one-hot, uop read a cycle later
  new boom.v5.common.WithBoomTimingSsWaitLfst ++               // timing (iter 34): store-set wait without the live-store-mask shift
  new boom.v5.common.WithBoomTimingRawWake ++                  // timing (iter 34): load-response wakeup before the D-cache b1 kill
  new boom.v5.common.WithBoomTimingBusyOH ++                   // timing (iter 34): busy-table reads through one-hot prs decodes
  new boom.v5.common.WithBoomTimingFastWake ++                 // timing (iter 34): int IQ fast-wakeup valid beside the grant
  new boom.v5.common.WithBoomTimingSlotP3 ++                   // timing (iter 34): int / mem IQ slots without p3; ppred per candidate
  new boom.v5.common.WithBoomTimingIssFuMask ++                // timing (iter 34): TMA issued-mul / div terms from registered FU masks
  new boom.v5.common.WithBoomTimingStdWake ++                  // timing (iter 34): int STD wakeup valid without the STD kill chain
  new chipyard.config.WithBoomTimingL2SelCopy ++               // timing (iter 34): L2 scheduler grant copies per consumer
  new chipyard.config.WithBoomTimingL2SourceCReg ++            // timing (iter 34): L2 SourceC victim beats from a register stage
  new chipyard.config.WithBoomTimingL2OuterA ++                // timing (iter 34): registered L2 outer A buffer (+1 cycle per memory request)
  new boom.v5.common.WithBoomMulDivChain ++                    // MulDivChain (function_units): MUL-to-use 2 (E+1 product bypass, register-read wakeup); divider without tail / response gap; +/-2 shortcut frees the divider
  new boom.v5.common.WithBoomWalkOverlap ++                    // WalkOverlap (dcache_dtlb): finished PTW leaf slots complete while the walker FSM is busy (sizes: ParallelWalk 3 slots, TranslationReach 8-way / PTE$ 64 below)
  new boom.v5.common.WithBoomTimingTageUpdateHash ++           // perf_opt timing: table update hash before the existing S1->S2 flops
  new boom.v5.common.WithBoomTimingTageSC(fuseThreshold=true, prefixCarry=true) ++ // perf_opt timing: SC threshold fused into a carry-save sum, prefix final carry
  new boom.v5.common.WithBoomMshrRotate ++                     // struct: remove the stale registered allocation candidate bubble
  new boom.v5.common.WithBoomBoundForwardRefire ++             // struct: owned H+3 refire service, effective LDQ index registered
  new boom.v5.common.WithBoomDivAlignNoTail ++                 // struct: early word / +/-2 response; iterative busy interval retained
  new boom.v5.common.WithBoomTimingDivR4Select ++              // timing: two-level final radix-4 digit data / quotient selection
  new boom.v5.common.WithBoomTimingICacheCrossReg ++            // timing: crossing status / bank-0 select retimed within S1->S2
  new boom.v5.common.WithBoomTimingTageSelect ++                // timing: parallel TAGE matching-way / provider / alternate selects
  new boom.v5.common.WithBoomTimingUbtbOH ++                    // timing: uBTB one-hot hit read + carry-select target
  new boom.v5.common.WithBoomTimingBtbWayTarget ++              // timing: BTB per-way targets beside the tag compare
  new boom.v5.common.WithBoomTimingRasPushLast ++               // timing: early-RAS f1 push as the last write select
  new boom.v5.common.WithBoomTimingS0F1Last ++                  // timing: f1 next PC enters s0 last (below sfence / redirect)
  new boom.v5.common.WithBoomTimingF2CheckEq ++                 // timing: F2 successor check from per-candidate equalities
  new boom.v5.common.WithBoomTimingF3MaskFast ++                // timing: F3 slot mask without the predecode redirect chain
  new boom.v5.common.WithBoomTimingTageF2Fast ++                // timing: TAGE f2 decision with the provider chosen last
  new boom.v5.common.WithBoomTimingRasPushNoHold ++            // timing (perf_opt 0): F3 RAS call push without the L0 hold (no l0_mis into the RAS)
  new boom.v5.common.WithBoomTimingLsuDisEarly ++               // timing: LSU dispatch views on the pre-stall valids (dis_fire only enables the writes)
  new boom.v5.common.WithBoomTimingTlbWaitReg ++                // timing: DTLB miss's PTQ wait written into the LDQ / STQ a cycle later from registers
  new boom.v5.common.WithBoomTimingLsuAgeSel ++                 // timing: LSU registered age selections as log-depth prefix ORs (no priority chain)
  new boom.v5.common.WithBoomTimingFwdSelBlock ++               // timing: LDQ selections block both registered retry candidates (no ldq_fwd_go fanout)
  new boom.v5.common.WithBoomTimingPredWakeSlot ++              // timing: rename ppred_busy without the same-cycle SFB wakeup (the IQ slot applies it)
  new boom.v5.common.WithBoomTimingLbPrivRead ++                // timing: MSHR line buffer in registers, private per-MSHR row reads (no read arbiter, reads not blocked by grant beats)
  new boom.v5.common.WithBoomTimingLdNackPrev ++                // timing: LSU ld-ld search kills on the registered older-load nack only (no s2 nack -> 128-term executed kill)
  new boom.v5.common.WithBoomTimingDivR4 ++                    // timing: divider restoring-step pairs as radix-4 digits (3 parallel subtractions, one-hot select)
  new boom.v5.common.WithBoomTimingMshrFastArb ++               // timing: MSHR line-buffer read / response arbiters with log-depth grants and one-hot data muxes
  new boom.v5.common.WithBoomTimingRpqHead ++                   // timing: MSHR RPQ head entry in registers (line-buffer drains / early restarts from flops)
  new boom.v5.common.WithBoomTimingLcamReg ++                   // timing: LSU s1 search address registered at exe (no fired_* select / release mux)
  new boom.v5.common.WithBoomTimingWakeSel ++                   // timing: LDQ wakeup / retry selections block registered candidates, not will_fire
  new boom.v5.common.WithBoomTimingFrontendCones ++             // timing: F3 history copies dropped, F3 successor check on flops, s0 nextBank / f2 fall-through precomputed, f1 history shift behind its register, f1 one-hot history update, RAS push adds per slot
  new chipyard.config.WithBoomTimingL2FastPop ++                // timing: L2 request ListBuffer one-hot pops + successor copies; MSHR refills preselected from the queue heads; no queue bypass into a reloading MSHR
  new boom.v5.common.WithBoomTimingRobEmpty ++                  // timing: dispatch's empty-ROB wait on a registered conservative copy (no head-row valid mux)
  new boom.v5.common.WithBoomTimingRenameBypass ++              // timing: rename's output same-group bypass gated by the rename-2 valids, not dis_fire
  new boom.v5.common.WithBoomTimingDispatchCand ++              // timing: int / mem IQ dispatch logic on pre-hazard candidates; each lane's dis_fire kills at the end
  new boom.v5.common.WithBoomTimingIssueMux1H ++                // timing: issue ports' uops from one-hot AND-OR muxes (no 44-level priority chain)
  new boom.v5.common.WithBoomTimingPrefixSelect ++              // timing: IQ port select as parallel prefixes (same oldest-first grants as the serial chain)
  new boom.v5.common.WithBoomTimingIqCredit ++                  // timing: IQ dispatch credit by conservation (no 40-slot popcount behind the select)
  new boom.v5.common.WithBoomTimingI2FBusy ++                   // timing: FU_I2F busy from a register (no I2F queue compare in front of the int IQ scan)
  new boom.v5.common.WithBoomTimingXrBranch ++                  // timing: ExecuteRedirect's E-cycle fire from the branch direction compare (no JALR target add / compare)
  new boom.v5.common.WithBoomTimingMshrRawHead ++               // timing: MSHR load answers from the RPQ head before the branch kill (the D-cache response filter drops killed ones)
  new boom.v5.common.WithBoomTimingFwdRetryReg ++               // timing: DTLB refill-bypass retry chosen a cycle ahead from the PTW's next-cycle response
  new boom.v5.common.WithBoomTimingB1Kill ++                    // timing: registered b1 masks; LSU incoming valid with the AGU's b1 kill precomputed in register read
  new boom.v5.common.WithBoomTimingLsuXcpt ++                   // timing: LSU ordering-failure report drops killed loads per LDQ entry before its age select
  new boom.v5.common.WithBoomTimingRespPort ++                  // timing: D-cache MSHR-response lane chosen from s2 flops, not from the s2 hit / nack decision
  new boom.v5.common.WithBoomTimingStldNack ++                  // timing: this cycle's D-cache nack drops a store-forward at writeback, not in the s1 forward search
  new boom.v5.common.WithBoomTimingRasReadF3 ++                 // timing: RAS read in F3 from the registered F3 read index (no enqueue-fire read mux)
  new boom.v5.common.WithBoomTimingDivBusy ++                   // timing: DivIssueLatch FU_DIV busy without the live branch-kill term
  new boom.v5.common.WithBoomTimingDispatchKill ++              // timing: DC issue candidates select on dispatch-fire without the E-cycle redirect, which kills their grants after the chain
  new boom.v5.common.WithBoomTimingRedirectSplit ++             // timing: one RedirectCalc per redirect candidate (no shared shifters behind the E select); FTQ cut a cycle later
  new chipyard.config.WithBoomTimingL2OuterD ++                 // timing: registered L2 outer D buffer (A / E stay flow)
  new boom.v5.common.WithBoomTimingTileCrossing ++              // timing: registered tile <-> sbus crossing (overrides LowLatencyMissPath's flow queues)
  new boom.v5.common.WithBoomTimingFrontend ++                  // timing: no fetch-buffer forwarding / flow F4 (and FB realign), no f2 TAGE override (L0 only via L0RegEntry)
  new boom.v5.common.WithBoomTimingF3RedirectReg ++             // timing: the F3 redirect is registered, s0 takes it a cycle later (F3 chain off the next-PC path)
  new boom.v5.common.WithBoomTimingTageF3FromF2 ++              // timing: TAGE's f3 directions are its f2 decision registered
  new chipyard.config.WithBoomTimingL2RequestHead ++            // timing: L2 scheduler request ListBuffer keeps each queue's head entry (one-level MSHR reload read)
  new boom.v5.common.WithBoomTimingRespWake ++                  // timing: D-cache load response wakes the IQs from its own uop (no LDQ uop mux)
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
  new boom.v5.common.WithBoomFetchBufferForwarding ++
  new boom.v5.common.WithBoomCompactITTAGE ++
  new chipyard.config.WithTileBusTracer(enOnStartup=true, periodicEn=true, intervalPeriod=100000, intervalLength=10000, startInstret=Some(20000000)) ++
  new boom.v5.common.WithBoomOOOEngineCounters ++
  new boom.v5.common.WithBoomTMAPrintfTrigger(trigger=10000000, instretTrigger=true, periodic=true) ++
  new boom.v5.common.WithBoomPipelineTrace(enOnStartup=true, periodicEn=true, intervalPeriod=100000, intervalLength=10000, startInstret=20000000) ++
  new boom.v5.common.WithBoomTMASimDump ++                             // DPI-C dump (Verilator/VCS); also gsim's --dump-tma hook
  new boom.v5.common.WithBoomTMACounters ++
  new boom.v5.common.WithNBoomPerfCounters(16) ++
  new chipyard.config.WithBoomLowLatencyMissPath ++         // LowLatencyMissPath (memory_system): MSHRs + flow tile crossing + L2 outer flowAE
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
