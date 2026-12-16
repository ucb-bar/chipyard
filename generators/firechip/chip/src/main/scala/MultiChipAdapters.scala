package firechip.chip

import org.chipsalliance.cde.config.Config
import chipyard.harness.{HarnessBinder, MultiChipParameters, MultiHarnessBoundPorts}
import chipyard.iobinders.Port

// WithMultiChip stores independent Parameters for each chip. Outer FireSim
// Config fragments therefore do not reach the children. Adapt each child while
// leaving its target clocks, memory, peripherals and inter-chip links intact.
class WithFireSimMultiChipAdapters extends Config((site, here, up) => {
  case key: MultiChipParameters =>
    val original = up(key)
    val reserved = original(MultiHarnessBoundPorts)
    new Config(
      new HarnessBinder({
        case (th: FireSim, port: Port[_], chipId: Int) if reserved.exists(_(port)) =>
      }) ++
      new WithDefaultFireSimBridges ++
      new WithMinimalFireSimDesignTweaks ++
      new chipyard.config.WithTraceIO ++
      original)
})
