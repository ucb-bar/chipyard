// FireSim wrappers for the XPU-RT SoC family (chipyard.XpurtFs*Config).
// Index + build status: /scratch/dima/fidelity_sched/soc/configs.md, bitstreams.md.
package firechip.chip

import org.chipsalliance.cde.config.{Config}

class FireSimXpurtFsBaseConfig extends Config(
  new WithDefaultFireSimBridges ++ new WithFireSimConfigTweaks ++ new chipyard.XpurtFsBaseConfig)
class FireSimXpurtFsG8Config extends Config(
  new WithDefaultFireSimBridges ++ new WithFireSimConfigTweaks ++ new chipyard.XpurtFsG8Config)
class FireSimXpurtFsG32Config extends Config(
  new WithDefaultFireSimBridges ++ new WithFireSimConfigTweaks ++ new chipyard.XpurtFsG32Config)
class FireSimXpurtFsG16BigSpadConfig extends Config(
  new WithDefaultFireSimBridges ++ new WithFireSimConfigTweaks ++ new chipyard.XpurtFsG16BigSpadConfig)
class FireSimXpurtFsG16UnifiedMemConfig extends Config(
  new WithDefaultFireSimBridges ++ new WithFireSimConfigTweaks ++ new chipyard.XpurtFsG16UnifiedMemConfig)
class FireSimXpurtFsDualGemminiInt8Bf16Config extends Config(
  new WithDefaultFireSimBridges ++ new WithFireSimConfigTweaks ++ new chipyard.XpurtFsDualGemminiInt8Bf16Config)
class FireSimXpurtFsV256D256Config extends Config(
  new WithDefaultFireSimBridges ++ new WithFireSimConfigTweaks ++ new chipyard.XpurtFsV256D256Config)
class FireSimXpurtFsV512D128Config extends Config(
  new WithDefaultFireSimBridges ++ new WithFireSimConfigTweaks ++ new chipyard.XpurtFsV512D128Config)
class FireSimXpurtFsV512D256Config extends Config(
  new WithDefaultFireSimBridges ++ new WithFireSimConfigTweaks ++ new chipyard.XpurtFsV512D256Config)
class FireSimXpurtFsV1024D256Config extends Config(
  new WithDefaultFireSimBridges ++ new WithFireSimConfigTweaks ++ new chipyard.XpurtFsV1024D256Config)
class FireSimXpurtFsV256D128OpuConfig extends Config(
  new WithDefaultFireSimBridges ++ new WithFireSimConfigTweaks ++ new chipyard.XpurtFsV256D128OpuConfig)
class FireSimXpurtFsShuttleTcmConfig extends Config(
  new WithDefaultFireSimBridges ++ new WithFireSimConfigTweaks ++ new chipyard.XpurtFsShuttleTcmConfig)
class FireSimXpurtFsHeteroConfig extends Config(
  new WithDefaultFireSimBridges ++ new WithFireSimConfigTweaks ++ new chipyard.XpurtFsHeteroConfig)
class FireSimXpurtFsDualSaturnOneGemminiConfig extends Config(
  new WithDefaultFireSimBridges ++ new WithFireSimConfigTweaks ++ new chipyard.XpurtFsDualSaturnOneGemminiConfig)
class FireSimXpurtFsDualConfig extends Config(
  new WithDefaultFireSimBridges ++ new WithFireSimConfigTweaks ++ new chipyard.XpurtFsDualConfig)
class FireSimXpurtFsSbusSram1MConfig extends Config(
  new WithDefaultFireSimBridges ++ new WithFireSimConfigTweaks ++ new chipyard.XpurtFsSbusSram1MConfig)
class FireSimXpurtFsShuttleTcm1MConfig extends Config(
  new WithDefaultFireSimBridges ++ new WithFireSimConfigTweaks ++ new chipyard.XpurtFsShuttleTcm1MConfig)
