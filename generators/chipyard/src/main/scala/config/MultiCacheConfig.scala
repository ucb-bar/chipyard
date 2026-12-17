package chipyard

import org.chipsalliance.cde.config.{Config}
import freechips.rocketchip.subsystem._

// Three-level hierarchy: L1 (per core) -> L2 InclusiveCache (per cluster) -> L3 InclusiveCache (system LLC)
class ClusteredCoherencyRocketConfig extends Config(
  new chipyard.config.WithUARTInitBaudRate(BigInt(3686400L)) ++
  new freechips.rocketchip.rocket.WithNHugeCores(2, location=InCluster(1)) ++
  new freechips.rocketchip.rocket.WithNHugeCores(2, location=InCluster(0)) ++
  new freechips.rocketchip.subsystem.WithInclusiveCacheLevel(3) ++        // system cache is now the L3/LLC
  new freechips.rocketchip.subsystem.WithClusterInclusiveCache(1) ++
  new freechips.rocketchip.subsystem.WithClusterInclusiveCache(0) ++
  new freechips.rocketchip.subsystem.WithCluster(1) ++
  new freechips.rocketchip.subsystem.WithCluster(0) ++
  new freechips.rocketchip.subsystem.WithClusterBanks(1) ++
  new freechips.rocketchip.subsystem.WithClusterBanks(0) ++
  new chipyard.config.AbstractConfig)

// One core in one cluster: the cluster cache acts as a private L2 in front of the shared L3.
class PrivateL2RocketConfig extends Config(
  new freechips.rocketchip.rocket.WithNHugeCores(1, location=InCluster(0)) ++
  new freechips.rocketchip.subsystem.WithInclusiveCacheLevel(3) ++
  new freechips.rocketchip.subsystem.WithClusterInclusiveCache(0, capacityKB=256) ++
  new freechips.rocketchip.subsystem.WithCluster(0) ++
  new freechips.rocketchip.subsystem.WithClusterBanks(0) ++
  new chipyard.config.AbstractConfig)

// Stress variant: tiny cluster L2s, so L2 evictions (Release) race with L3 probes.
class ClusteredCoherencySmallL2RocketConfig extends Config(
  new freechips.rocketchip.subsystem.WithClusterInclusiveCache(1, capacityKB=16, nWays=4) ++
  new freechips.rocketchip.subsystem.WithClusterInclusiveCache(0, capacityKB=16, nWays=4) ++
  new ClusteredCoherencyRocketConfig)
