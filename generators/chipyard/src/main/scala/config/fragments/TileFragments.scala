package chipyard.config

import chisel3._

import org.chipsalliance.cde.config.{Field, Parameters, Config}
import freechips.rocketchip.tile._
import freechips.rocketchip.subsystem._
import freechips.rocketchip.rocket.{RocketCoreParams, MulDivParams, DCacheParams, ICacheParams}
import freechips.rocketchip.diplomacy._
import freechips.rocketchip.prci.SynchronousCrossing

import testchipip.cosim.{TracePortKey, TracePortParams}
import barf.{TilePrefetchingMasterPortParams}
import freechips.rocketchip.trace.{TraceEncoderParams, TraceCoreParams}
import shuttle.common.{ShuttleTileAttachParams}

// Static plugin discovery for optional generators via Java ServiceLoader.
// Optional generators can implement TilePluginProvider.
import scala.jdk.CollectionConverters._
import org.reflections.Reflections
import freechips.rocketchip.subsystem.HierarchicalElementPortParamsLike

trait TilePluginProvider {
  def tileTraceEnableInjectors: Seq[PartialFunction[Any, Any]] = Nil
  def tileTraceDisableInjectors: Seq[PartialFunction[Any, Any]] = Nil
  def tilePrefetchInjectors(make: (Int, HierarchicalElementPortParamsLike) => HierarchicalElementPortParamsLike): Seq[PartialFunction[Any, Any]] = Nil
}

private object TilePlugins {
  private lazy val providers: Seq[TilePluginProvider] = {
    val reflections = new Reflections("chipyard")
    val subs = reflections.getSubTypesOf(classOf[TilePluginProvider]).asScala.toSeq.distinct
    subs.flatMap { cls =>
      try Some(cls.getDeclaredConstructor().newInstance())
      catch { case _: Throwable => None }
    }
  }

  def traceEnableInjectors: Seq[PartialFunction[Any, Any]] =
    providers.flatMap(_.tileTraceEnableInjectors)
  def traceDisableInjectors: Seq[PartialFunction[Any, Any]] =
    providers.flatMap(_.tileTraceDisableInjectors)
  def prefetchInjectors(make: (Int, HierarchicalElementPortParamsLike) => HierarchicalElementPortParamsLike): Seq[PartialFunction[Any, Any]] =
    providers.flatMap(_.tilePrefetchInjectors(make))

  def applyInjectors[A](tp: A, injectors: Seq[PartialFunction[Any, Any]]): A = {
    var acc: Any = tp
    injectors.foreach { pf => if (pf.isDefinedAt(acc)) acc = pf(acc) }
    acc.asInstanceOf[A]
  }
}

class WithL2TLBs(entries: Int) extends Config((site, here, up) => {
  case TilesLocated(InSubsystem) => up(TilesLocated(InSubsystem), site) map {
    case tp: RocketTileAttachParams => tp.copy(tileParams = tp.tileParams.copy(
      core = tp.tileParams.core.copy(nL2TLBEntries = entries)))
    case tp: boom.v3.common.BoomTileAttachParams => tp.copy(tileParams = tp.tileParams.copy(
      core = tp.tileParams.core.copy(nL2TLBEntries = entries)))
    case tp: boom.v4.common.BoomTileAttachParams => tp.copy(tileParams = tp.tileParams.copy(
      core = tp.tileParams.core.copy(nL2TLBEntries = entries)))
    case other => other
  }
})

class WithTraceIO extends Config((site, here, up) => {
  case TilesLocated(InSubsystem) => up(TilesLocated(InSubsystem), site) map { tp =>
    val updated = tp match {
      case tp: boom.v3.common.BoomTileAttachParams => tp.copy(tileParams = tp.tileParams.copy(
        core = tp.tileParams.core.copy(trace = true)))
      case tp: boom.v4.common.BoomTileAttachParams => tp.copy(tileParams = tp.tileParams.copy(
        core = tp.tileParams.core.copy(trace = true)))
      case tp: boom.v5.common.BoomTileAttachParams => tp.copy(tileParams = tp.tileParams.copy(
        core = tp.tileParams.core.copy(trace = true)))
      case other => other
    }
    TilePlugins.applyInjectors(updated, TilePlugins.traceEnableInjectors)
  }
  case TracePortKey => Some(TracePortParams())
})

class WithNoTraceIO extends Config((site, here, up) => {
  case TilesLocated(InSubsystem) => up(TilesLocated(InSubsystem), site) map { tp =>
    val updated = tp match {
      case tp: boom.v3.common.BoomTileAttachParams => tp.copy(tileParams = tp.tileParams.copy(
        core = tp.tileParams.core.copy(trace = false)))
      case tp: boom.v4.common.BoomTileAttachParams => tp.copy(tileParams = tp.tileParams.copy(
        core = tp.tileParams.core.copy(trace = false)))
      case other => other
    }
    TilePlugins.applyInjectors(updated, TilePlugins.traceDisableInjectors)
  }
  case TracePortKey => None
})

class WithNPerfCounters(n: Int = 29) extends Config((site, here, up) => {
  case TilesLocated(InSubsystem) => up(TilesLocated(InSubsystem), site) map {
    case tp: RocketTileAttachParams => tp.copy(tileParams = tp.tileParams.copy(
      core = tp.tileParams.core.copy(nPerfCounters = n)))
    case tp: boom.v3.common.BoomTileAttachParams => tp.copy(tileParams = tp.tileParams.copy(
      core = tp.tileParams.core.copy(nPerfCounters = n)))
    case tp: boom.v4.common.BoomTileAttachParams => tp.copy(tileParams = tp.tileParams.copy(
      core = tp.tileParams.core.copy(nPerfCounters = n)))
    case other => other
  }
})

// Add a monitor to RTL print the sinked packets into a file for debugging
class WithTraceArbiterMonitor extends Config((site, here, up) => {
  case TilesLocated(InSubsystem) => up(TilesLocated(InSubsystem), site) map {
    case tp: RocketTileAttachParams => tp.copy(tileParams = tp.tileParams.copy(
      traceParams = Some(tp.tileParams.traceParams.get.copy(useArbiterMonitor = true))))
    case tp: ShuttleTileAttachParams => tp.copy(tileParams = tp.tileParams.copy(
      traceParams = Some(tp.tileParams.traceParams.get.copy(useArbiterMonitor = true))))
  }
})

class WithNPMPs(n: Int = 8) extends Config((site, here, up) => {
  case TilesLocated(InSubsystem) => up(TilesLocated(InSubsystem), site) map {
    case tp: RocketTileAttachParams => tp.copy(tileParams = tp.tileParams.copy(
      core = tp.tileParams.core.copy(nPMPs = n)))
    case tp: boom.v3.common.BoomTileAttachParams => tp.copy(tileParams = tp.tileParams.copy(
      core = tp.tileParams.core.copy(nPMPs = n)))
    case tp: boom.v4.common.BoomTileAttachParams => tp.copy(tileParams = tp.tileParams.copy(
      core = tp.tileParams.core.copy(nPMPs = n)))
    case tp: chipyard.SpikeTileAttachParams => tp.copy(tileParams = tp.tileParams.copy(
      core = tp.tileParams.core.copy(nPMPs = n)))
    case other => other
  }
})


class WithRocketICacheScratchpad extends Config((site, here, up) => {
  case TilesLocated(InSubsystem) => up(TilesLocated(InSubsystem), site) map {
    case tp: RocketTileAttachParams => tp.copy(tileParams = tp.tileParams.copy(
      icache = tp.tileParams.icache.map(_.copy(itimAddr = Some(0x300000 + tp.tileParams.tileId * 0x10000)))
    ))
  }
})

class WithRocketDCacheScratchpad extends Config((site, here, up) => {
  case TilesLocated(InSubsystem) => up(TilesLocated(InSubsystem), site) map {
    case tp: RocketTileAttachParams => tp.copy(tileParams = tp.tileParams.copy(
      dcache = tp.tileParams.dcache.map(_.copy(nSets = 32, nWays = 1, scratch = Some(0x200000 + tp.tileParams.tileId * 0x10000)))
    ))
  }
})

class WithTilePrefetchers extends Config((site, here, up) => {
  case TilesLocated(InSubsystem) => up(TilesLocated(InSubsystem), site) map { tp =>
    val updated = tp match {
      case tp: RocketTileAttachParams => tp.copy(crossingParams = tp.crossingParams.copy(
        master = TilePrefetchingMasterPortParams(tp.tileParams.tileId, tp.crossingParams.master)))
      case tp: boom.v3.common.BoomTileAttachParams => tp.copy(crossingParams = tp.crossingParams.copy(
        master = TilePrefetchingMasterPortParams(tp.tileParams.tileId, tp.crossingParams.master)))
      case tp: boom.v4.common.BoomTileAttachParams => tp.copy(crossingParams = tp.crossingParams.copy(
        master = TilePrefetchingMasterPortParams(tp.tileParams.tileId, tp.crossingParams.master)))
      case tp: boom.v5.common.BoomTileAttachParams => tp.copy(crossingParams = tp.crossingParams.copy(
        master = TilePrefetchingMasterPortParams(tp.tileParams.tileId, tp.crossingParams.master)))
      case other => other
    }
    val make = (tileId: Int, master: HierarchicalElementPortParamsLike) =>
      barf.TilePrefetchingMasterPortParams(tileId, master)
    TilePlugins.applyInjectors(updated, TilePlugins.prefetchInjectors(make))
  }
})

// StreamAhead: L1D-miss-trained stream prefetch into the L2 (struct_memory_system, DSE v2 iter 2).
// A barf.StreamAheadPrefetcher on each tile's DCache client (WithTilePrefetchers puts a barf.TLPrefetcher on the tile
// master port) snoops the L1D Acquires and issues Hint PrefetchReads, so the inclusive L2 fetches confirmed streams
// 4-8 lines ahead of the core. prefetchIds = outstanding Hints. hintsSkipProbe: a Hint to a line the requesting L1D
// holds does not probe it (the line is present in the inclusive L2, so nothing is fetched either).
// Place it right of WithTileBusTracer (the tracer then records the Hints) and left of WithNMegaBoomsBigCaches /
// WithInclusiveCache* (it maps over the tiles and copies InclusiveCacheKey).
class WithBoomStreamAheadL2Prefetch(nStreams: Int = 16, maxDistance: Int = 8, window: Int = 4, prefetchIds: Int = 8) extends Config(
  new barf.WithTLDCachePrefetcher(barf.StreamAheadPrefetcherParams(nStreams = nStreams, maxDistance = maxDistance, window = window)) ++
  new WithTilePrefetchers ++
  new Config((site, here, up) => {
    case barf.TLPrefetcherKey => up(barf.TLPrefetcherKey).copy(prefetchIds = prefetchIds)
    case InclusiveCacheKey    => up(InclusiveCacheKey).copy(hintsSkipProbe = true)
  }))

// Add an MMIO-controlled TileLink tracer on each tile's master port (see TLBusTracer.scala).
// Put this fragment to the left of WithTilePrefetchers to also trace the prefetchers' Hints.
//
// startInstret = Some(n) starts the tracer in instret mode: nothing is traced until the tile
// has retired n instructions, and intervalPeriod / intervalLength count retired instructions
// instead of cycles (startCycle is then unused). It needs BOOM v5 tiles on a
// SynchronousCrossing, the only ones whose retired-instruction count reaches the tracer.
// Instret mode can also be switched on at run time (TRACE_CTRL bit 8, START_INSTRET) on
// those tiles.
class WithTileBusTracer(
    enOnStartup: Boolean = false,
    periodicEn: Boolean = false,
    intervalPeriod: Int = 0,
    intervalLength: Int = 0,
    startCycle: BigInt = 0,
    trackRequests: Boolean = true,
    startInstret: Option[BigInt] = None
) extends Config((site, here, up) => {
  case chipyard.TLBusTracerKey => chipyard.TLBusTracerParams(
    enOnStartup = enOnStartup,
    periodicEnOnStartup = periodicEn,
    defaultIntervalPeriod = intervalPeriod,
    defaultIntervalLength = intervalLength,
    defaultStartCycle = startCycle,
    trackRequests = trackRequests,
    instretModeOnStartup = startInstret.isDefined,
    defaultStartInstret = startInstret.getOrElse(BigInt(0)))
  case TilesLocated(InSubsystem) => up(TilesLocated(InSubsystem), site) map { tp =>
    // A tile's retired-instruction count reaches the tracer as plain wires, so only a BOOM v5
    // tile (the only one that exports it) on a SynchronousCrossing can drive instret mode.
    val instret = tp match {
      case b: boom.v5.common.BoomTileAttachParams => b.crossingParams.crossingType match {
        case _: SynchronousCrossing => true
        case _ => false
      }
      case _ => false
    }
    require(instret || startInstret.isEmpty,
      s"WithTileBusTracer(startInstret = ${startInstret.get}): tile ${tp.tileParams.tileId} is not a " +
      "BOOM v5 tile on a SynchronousCrossing, so its retired-instruction count cannot gate the tracer")
    val make = (tileId: Int, master: HierarchicalElementPortParamsLike) =>
      chipyard.TileBusTracingMasterPortParams(tileId, master, instret)
    val updated = tp match {
      case tp: RocketTileAttachParams => tp.copy(crossingParams = tp.crossingParams.copy(
        master = make(tp.tileParams.tileId, tp.crossingParams.master)))
      case tp: boom.v3.common.BoomTileAttachParams => tp.copy(crossingParams = tp.crossingParams.copy(
        master = make(tp.tileParams.tileId, tp.crossingParams.master)))
      case tp: boom.v4.common.BoomTileAttachParams => tp.copy(crossingParams = tp.crossingParams.copy(
        master = make(tp.tileParams.tileId, tp.crossingParams.master)))
      case tp: boom.v5.common.BoomTileAttachParams => tp.copy(crossingParams = tp.crossingParams.copy(
        master = make(tp.tileParams.tileId, tp.crossingParams.master)))
      case other => other
    }
    TilePlugins.applyInjectors(updated, TilePlugins.prefetchInjectors(make))
  }
})

// Use SV48
class WithSV48 extends Config((site, here, up) => {
  case TilesLocated(loc) => up(TilesLocated(loc), site) map {
    case tp: RocketTileAttachParams => tp.copy(tileParams = tp.tileParams.copy(core =
      tp.tileParams.core.copy(pgLevels = 4)))
    case tp: boom.v3.common.BoomTileAttachParams => tp.copy(tileParams = tp.tileParams.copy(core =
      tp.tileParams.core.copy(pgLevels = 4)))
    case tp: boom.v4.common.BoomTileAttachParams => tp.copy(tileParams = tp.tileParams.copy(core =
      tp.tileParams.core.copy(pgLevels = 4)))
    case tp: boom.v5.common.BoomTileAttachParams => tp.copy(tileParams = tp.tileParams.copy(core =
      tp.tileParams.core.copy(pgLevels = 4)))
  }
})
