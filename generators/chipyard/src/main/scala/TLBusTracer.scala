// TileLink Bus Tracer with MMIO control
//
// Passive TL adapter inserted on a tile's master port, between the tile and
// the system bus (the same point the barf L2 prefetchers snoop). 
// Tracing is controlled at runtime by a
// 4 KB register block attached to the sbus at 0x10200000 + tileId * 0x1000.
//
// Placement relative to the prefetcher is set by config-fragment order; the
// left-most (outermost) fragment ends up closest to the sbus:
//   new WithTileBusTracer ++ new WithTilePrefetchers  -> sees L1 misses + prefetch Hints
//   new WithTilePrefetchers ++ new WithTileBusTracer  -> sees only L1 traffic (what the prefetcher snoops)
// It must also be left of the fragment that adds the tiles (e.g. WithNGigaBooms).
//
// Register map (all 64-bit):
//   0x00 TRACE_CTRL (R/W)
//     bit 0: trace_enable  master enable. Default: enOnStartup.
//     bit 1: periodic_en   periodic mode. Default: periodicEnOnStartup.
//     bit 2: trace_a       trace channel A (Get/Put/Acquire/Hint).    Default 1.
//     bit 3: trace_b       trace channel B (Probe).                   Default 1.
//     bit 4: trace_c       trace channel C (Release/ProbeAck).        Default 1.
//     bit 5: trace_d       trace channel D (AccessAck/Grant/HintAck). Default 1.
//     bit 6: trace_e       trace channel E (GrantAck).                Default 1.
//     bit 7: all_beats     1 = one line per beat; 0 = first beat only. Default 0.
//     bit 8: instret_mode  1 = START/INTERVAL_* count retired instructions; 0 = cycles.
//                          Default: instretModeOnStartup. Reads 0 (and ignores writes)
//                          when the tile provides no instret (only BOOM v5 tiles do).
//     bits 63:9: reserved.
//   0x08 INTERVAL_PERIOD (R/W)  cycles (or instructions) per period. Default: defaultIntervalPeriod.
//   0x10 INTERVAL_LENGTH (R/W)  cycles (or instructions) traced at the start of each period.
//                               Default: defaultIntervalLength.
//   0x18 START_CYCLE     (R/W)  cycle mode: nothing is traced before this cycle; periods start
//                               counting from it. Default: defaultStartCycle (0 = from reset).
//   0x20 START_INSTRET   (R/W)  instret mode: nothing is traced before the tile has retired this
//                               many instructions; periods start counting from it.
//                               Default: defaultStartInstret.
//
// Effective trace active = trace_enable AND started AND (NOT periodic_en OR in-period), with
//   cycle mode:   started = cycle >= START_CYCLE,
//                 in-period = ((cycle - START_CYCLE) mod period) < length
//   instret mode: started = instret >= START_INSTRET,
//                 in-period = ((instret - START_INSTRET) mod period) < length
// cycle counts this bus's clock from reset (the <cycle> column of the output, in both
// modes). instret is the tile's retired-instruction count since reset: the tracer sums
// the tile's per-cycle retire count (BoomTile.retiredNode, a few wires) into the same
// count BOOM's pipeline trace and TMA trigger use. Those wires cross the tile boundary
// plain, so instret mode needs a SynchronousCrossing tile (WithTileBusTracer checks).
//
// Output format :
//   BT <tile> <cycle> <ch> <opcode> <param> <bytes> <id> 0x<addr> <lat> <beat> <beats> [0x<data>]
//   ch is A-E.  opcode/param names come from rocket-chip's TLMessages tables
//   (tilelink/Bundles.scala) with spaces replaced by '_'; param is "-" when
//   reserved and "?" when illegal.  id is the source (A-D) or sink (E).  For D,
//   addr/lat come from the matching A request (0 when not tracked, and for
//   ReleaseAck); lat is cycles from A first beat to this D beat.  beat counts from 0
//   within the message, out of <beats>.  data is printed
//   only on beats that carry data.  E lines carry only the sink.  Numbers are
//   right-aligned: Verilog and FireSim both pad %d to the field's maximum width.
//   Prefetch Hints use source IDs in the top prefetchIds of each client.
//   See docs/TileLink-Primer.md.
// Post-process with `grep '^BT '`; fields are whitespace-separated.

package chipyard

import chisel3._
import chisel3.util._
import org.chipsalliance.cde.config.{Field, Parameters}
import freechips.rocketchip.diplomacy._
import freechips.rocketchip.regmapper._
import freechips.rocketchip.subsystem._
import freechips.rocketchip.tilelink._
import midas.targetutils.SynthesizePrintf

case class TLBusTracerParams(
  baseAddress: BigInt = 0x10200000L,
  enOnStartup: Boolean = false,
  periodicEnOnStartup: Boolean = false,
  defaultIntervalPeriod: Int = 0,
  defaultIntervalLength: Int = 0,
  defaultStartCycle: BigInt = 0,
  trackRequests: Boolean = true, // per-source table for D-channel address + latency
  instretModeOnStartup: Boolean = false,
  defaultStartInstret: BigInt = 0)

case object TLBusTracerKey extends Field[TLBusTracerParams](TLBusTracerParams())

// Opcode and param names for the trace, derived from TLMessages.{a,b,c,d}.
object TLBusTracerNames {
  // Bundles.scala misspells TtoT as "TotT"; '_' keeps each name one field.
  private def clean(s: String) = s.replace("TotT", "TtoT").replace(' ', '_')
  private def byOpcode(msgs: Seq[(String, Seq[String])]) =
    msgs.padTo(8, ("Invalid Opcode", TLPermissions.PermMsgReserved))

  def opcodes(msgs: Seq[(String, Seq[String])]): Seq[String] = byOpcode(msgs).map(m => clean(m._1))

  // Indexed by Cat(opcode, param(2,0))
  def params(msgs: Seq[(String, Seq[String])]): Seq[String] = byOpcode(msgs).flatMap { case (_, ps) =>
    (0 until 8).map { i =>
      if (ps == TLPermissions.PermMsgReserved) { if (i == 0) "-" else "?" }
      else ps.lift(i).map(clean).getOrElse("?")
    }
  }

  val grantAck = "GrantAck"
  private val channels = Seq(TLMessages.a, TLMessages.b, TLMessages.c, TLMessages.d)
  // One width for every channel, so the columns line up
  val opcodeWidth = (channels.flatMap(opcodes) :+ grantAck).map(_.length).max
  val paramWidth  = channels.flatMap(params).map(_.length).max

  // Prints names(idx) as width space-padded %c characters (works in Verilog and FireSim).
  def lookup(names: Seq[String], idx: UInt, width: Int): Printable = {
    val table = VecInit(names.map(n => VecInit(n.padTo(width, ' ').map(_.toInt.U(8.W)))))
    Printables(table(idx).map(c => Character(c)))
  }
}

class TLBusTracer(val tileId: Int, val params: TLBusTracerParams, ctrlBeatBytes: Int,
                  val hasInstret: Boolean = false)(implicit p: Parameters)
    extends LazyModule
{
  val node = TLAdapterNode()

  // Instructions the tile retires each cycle (BoomTile.retiredNode), for instret mode.
  val retiredNode: Option[BundleBridgeSink[UInt]] =
    if (hasInstret) Some(BundleBridgeSink[UInt]()) else None

  val device = new SimpleDevice("tl-bus-tracer", Seq("ucb-bar,tl-bus-tracer"))
  val ctrlNode = TLRegisterNode(
    Seq(AddressSet(params.baseAddress + tileId * 0x1000L, 4096 - 1)),
    device,
    "reg/control",
    beatBytes = ctrlBeatBytes)

  lazy val module = new TLBusTracerImp(this)

  class TLBusTracerImp(outer: TLBusTracer) extends LazyModuleImp(outer) {
    val trace_enable    = RegInit(outer.params.enOnStartup.B)
    val periodic_en     = RegInit(outer.params.periodicEnOnStartup.B)
    val trace_a         = RegInit(true.B)
    val trace_b         = RegInit(true.B)
    val trace_c         = RegInit(true.B)
    val trace_d         = RegInit(true.B)
    val trace_e         = RegInit(true.B)
    val all_beats       = RegInit(false.B)
    val interval_period = RegInit(outer.params.defaultIntervalPeriod.U(64.W))
    val interval_length = RegInit(outer.params.defaultIntervalLength.U(64.W))
    val start_cycle     = RegInit(outer.params.defaultStartCycle.U(64.W))
    // instret mode exists only with an instret source; otherwise it is a constant 0.
    val instret_mode    = if (outer.hasInstret) RegInit(outer.params.instretModeOnStartup.B) else false.B
    val start_instret   = RegInit(outer.params.defaultStartInstret.U(64.W))

    val cycleBits = 48 // printed cycle width: ~3 days at 1 GHz before wrapping
    val latBits   = 32
    val cycle = RegInit(0.U(64.W))
    cycle := cycle + 1.U
    val tsc = cycle(cycleBits - 1, 0)
    // Instructions retired this cycle, and since reset: the same count, cycle for cycle, as
    // the core's debug_irt_reg, which the pipeline trace and TMA trigger compare against.
    val retired = outer.retiredNode.map(_.bundle).getOrElse(0.U)
    val instret = RegInit(0.U(64.W))
    instret := instret + retired
    val started = Mux(instret_mode, instret >= start_instret, cycle >= start_cycle)

    // Periodic mode: trace for interval_length at the start of each interval_period, with the
    // first period beginning when tracing starts. Each cycle advances the period position by one
    // cycle, or by the instructions retired that cycle (as BOOM's pipeline trace does); the
    // remainder carries over a wrap, so positions are exact (cycle or instret - start) mod period.
    val step = Mux(instret_mode, retired, 1.U)
    val period_counter = RegInit(0.U(64.W))
    val next_position = period_counter +& step
    period_counter := Mux(!started, 0.U,
                      Mux(interval_period =/= 0.U && next_position >= interval_period,
                          next_position - interval_period,
                          next_position))
    val periodic_active = !periodic_en || (period_counter < interval_length)
    val active = trace_enable && started && periodic_active

    // Only one tile master port is expected; foreach keeps the adapter general.
    (outer.node.in zip outer.node.out).foreach { case ((in, edgeIn), (out, edgeOut)) =>
      out <> in

      // Fixed column widths, shared by every channel
      val maxBeats  = (edgeIn.maxTransfer / edgeIn.manager.beatBytes).max(1)
      val bytesBits = log2Ceil(edgeIn.maxTransfer) + 1
      val beatBits  = log2Ceil(maxBeats) + 1
      val idBits    = edgeIn.bundle.sourceBits max edgeIn.bundle.sinkBits
      val addrBits  = edgeIn.bundle.addressBits
      def fix(x: UInt, w: Int): UInt = x.pad(w)(w - 1, 0)

      def line(ch: String, opcode: Printable, param: Printable, bytes: UInt, id: UInt, addr: UInt,
               lat: UInt, beat: UInt, beats: UInt, data: Option[UInt]): Printable = {
        val head = p"BT ${PString(outer.tileId.toString)} $tsc ${PString(ch)} $opcode $param ${fix(bytes, bytesBits)} " +
                   p"${fix(id, idBits)} 0x${Hexadecimal(fix(addr, addrBits))} ${fix(lat, latBits)} " +
                   p"${fix(beat, beatBits)} ${fix(beats, beatBits)}"
        data.map(d => head + p" 0x${Hexadecimal(d)}\n").getOrElse(head + p"\n")
      }

      // One printf per beat (or first beat only), with data on data-carrying beats.
      def trace(en: Bool, ch: String, names: Seq[(String, Seq[String])], x: DecoupledIO[TLChannel],
                opcode: UInt, param: UInt, size: UInt, id: UInt, addr: UInt, lat: UInt, data: UInt): Unit = {
        val (first, _, _, beat) = edgeIn.count(x)
        val opStr  = TLBusTracerNames.lookup(TLBusTracerNames.opcodes(names), opcode, TLBusTracerNames.opcodeWidth)
        val parStr = TLBusTracerNames.lookup(TLBusTracerNames.params(names), Cat(opcode, param.pad(3)(2, 0)),
                                             TLBusTracerNames.paramWidth)
        val bytes  = fix(1.U << size, bytesBits)
        val beats  = edgeIn.numBeats1(x.bits) +& 1.U
        when (active && en && x.fire && (all_beats || first)) {
          when (edgeIn.hasData(x.bits)) {
            SynthesizePrintf(printf(line(ch, opStr, parStr, bytes, id, addr, lat, beat, beats, Some(data))))
          } .otherwise {
            SynthesizePrintf(printf(line(ch, opStr, parStr, bytes, id, addr, lat, beat, beats, None)))
          }
        }
      }

      val nSources = edgeIn.client.endSourceId
      val req_addr = Reg(Vec(nSources, UInt(addrBits.W)))
      val req_time = Reg(Vec(nSources, UInt(cycleBits.W)))

      // A: tile -> sbus
      val a_first = edgeIn.first(in.a.bits, in.a.fire)
      if (outer.params.trackRequests) {
        when (in.a.fire && a_first) {
          req_addr(in.a.bits.source) := in.a.bits.address
          req_time(in.a.bits.source) := tsc
        }
      }
      trace(trace_a, "A", TLMessages.a, in.a, in.a.bits.opcode, in.a.bits.param, in.a.bits.size,
        in.a.bits.source, in.a.bits.address, 0.U, in.a.bits.data)

      if (edgeIn.client.anySupportProbe && edgeOut.manager.anySupportAcquireB) {
        // B: sbus -> tile (probes)
        trace(trace_b, "B", TLMessages.b, in.b, in.b.bits.opcode, in.b.bits.param, in.b.bits.size,
          in.b.bits.source, in.b.bits.address, 0.U, in.b.bits.data)

        // C: tile -> sbus (releases, probe acks)
        trace(trace_c, "C", TLMessages.c, in.c, in.c.bits.opcode, in.c.bits.param, in.c.bits.size,
          in.c.bits.source, in.c.bits.address, 0.U, in.c.bits.data)

        // E: tile -> sbus (grant acks); only a sink
        when (active && trace_e && in.e.fire) {
          val opStr  = PString(TLBusTracerNames.grantAck.padTo(TLBusTracerNames.opcodeWidth, ' '))
          val parStr = PString("-".padTo(TLBusTracerNames.paramWidth, ' '))
          SynthesizePrintf(printf(line("E", opStr, parStr, 0.U, in.e.bits.sink, 0.U, 0.U, 0.U, 1.U, None)))
        }
      }

      // D: sbus -> tile (responses). ReleaseAck answers a C-channel Release, not an A request.
      // A same-cycle response (e.g. from a register node on this bus) predates the table write.
      val d_is_release_ack = in.d.bits.opcode === TLMessages.ReleaseAck
      val d_tracked = outer.params.trackRequests.B && !d_is_release_ack
      val d_same_cycle = in.a.fire && a_first && in.a.bits.source === in.d.bits.source
      val d_addr = Mux(!d_tracked, 0.U, Mux(d_same_cycle, in.a.bits.address, req_addr(in.d.bits.source)))
      val d_lat  = Mux(!d_tracked || d_same_cycle, 0.U, tsc - req_time(in.d.bits.source))
      trace(trace_d, "D", TLMessages.d, in.d, in.d.bits.opcode, in.d.bits.param, in.d.bits.size,
        in.d.bits.source, d_addr, d_lat, in.d.bits.data)
    }

    outer.ctrlNode.regmap(
      0x00 -> Seq(RegField(1, trace_enable, RegFieldDesc("trace_enable", "Bus trace master enable")),
                  RegField(1, periodic_en,  RegFieldDesc("periodic_en", "Periodic trace mode enable")),
                  RegField(1, trace_a,      RegFieldDesc("trace_a", "Trace channel A")),
                  RegField(1, trace_b,      RegFieldDesc("trace_b", "Trace channel B")),
                  RegField(1, trace_c,      RegFieldDesc("trace_c", "Trace channel C")),
                  RegField(1, trace_d,      RegFieldDesc("trace_d", "Trace channel D")),
                  RegField(1, trace_e,      RegFieldDesc("trace_e", "Trace channel E")),
                  RegField(1, all_beats,    RegFieldDesc("all_beats", "Trace every beat (0 = first beat only)")),
                  (if (outer.hasInstret)
                     RegField(1, instret_mode,
                              RegFieldDesc("instret_mode", "START/INTERVAL_* count retired instructions"))
                   else RegField.r(1, 0.U, RegFieldDesc("instret_mode", "No instret source: cycles only"))),
                  RegField(55)),  // reserved bits 63:9
      0x08 -> Seq(RegField(64, interval_period, RegFieldDesc("interval_period", "Cycles per period"))),
      0x10 -> Seq(RegField(64, interval_length, RegFieldDesc("interval_length", "Cycles to trace per period"))),
      0x18 -> Seq(RegField(64, start_cycle,     RegFieldDesc("start_cycle", "No tracing before this cycle; periods start here"))),
      0x20 -> Seq(RegField(64, start_instret,   RegFieldDesc("start_instret", "Instret mode: no tracing before this many retired instructions")))
    )
  }
}

// Wraps a tile master port with a TLBusTracer, and attaches the tracer's control
// registers to the same bus (so tracer and registers share a clock domain).
//
// With instret = true (set by WithTileBusTracer for a BOOM v5 tile on a
// SynchronousCrossing), the tracer also gets the tile's per-cycle retire count
// (BoomTile.retiredNode, a few wires) and can run in instret mode.
case class TileBusTracingMasterPortParams(
  tileId: Int,
  base: HierarchicalElementPortParamsLike,
  instret: Boolean = false
) extends HierarchicalElementPortParamsLike {
  val where = base.where
  def injectNode(context: Attachable)(implicit p: Parameters): TLNode = {
    val bus = context.locateTLBusWrapper(where)
    val params = p(TLBusTracerKey)
    // The tiles exist by now: the subsystem instantiates them before connecting their ports.
    val instretSource = if (!instret) None else context match {
      case c: InstantiatesHierarchicalElements => c.totalTiles.get(tileId).collect {
        case t: boom.v5.common.BoomTile => t.retiredNode
      }
      case _ => None
    }
    require(instretSource.isDefined || !params.instretModeOnStartup,
      s"TLBusTracer on tile $tileId: instret mode needs a BOOM v5 tile on a SynchronousCrossing")
    val tracer = LazyModule(new TLBusTracer(tileId, params, bus.beatBytes, hasInstret = instretSource.isDefined))
    instretSource.foreach { src => tracer.retiredNode.get := src }
    bus.coupleTo(s"tl_bus_tracer_ctrl_$tileId") { tracer.ctrlNode := TLFragmenter(bus.beatBytes, bus.blockBytes) := _ }
    tracer.node :*=* base.injectNode(context)(p)
  }
}
