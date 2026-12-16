// See LICENSE for license details.
package firechip.chip

import chisel3._
import org.chipsalliance.cde.config.{Config, Field}
import chipyard.harness.HarnessBinder
import chipyard.iobinders.{GPIOPinsPort, WithGPIOPunchthrough}
import sifive.blocks.devices.gpio.GPIOPortIO
import sifive.blocks.devices.pinctrl.EnhancedPinCtrl

case object FireSimGPIOBridgeEnabled extends Field[Boolean](false)

// pad contains resolved digital pad samples supplied by the host environment.
// Expose every output control so that environment can model output drive,
// output enable and pullups. Input-enable gating remains in target hardware,
// matching GenericDigitalGPIOCell; no pad value or loopback is invented here.
class FireSimGPIOBridgeIO(width: Int) extends Bundle {
  val pad = Input(UInt(width.W))
  val controls = Output(Vec(width, new EnhancedPinCtrl))
}

object FireSimGPIOPinModel {
  def apply(port: GPIOPortIO): FireSimGPIOBridgeIO = {
    val signals = Wire(new FireSimGPIOBridgeIO(port.c.width))
    port.pins.zipWithIndex.foreach { case (pin, index) =>
      pin.i.ival := signals.pad(index) && pin.o.ie
      // WithGPIOCells leaves this optional input unspecified as well.
      pin.i.po.foreach(_ := DontCare)
      signals.controls(index) := pin.o
    }
    signals
  }
}

// Replace the unsupported analog pad wrapper, preserving the GPIO peripheral,
// register map and target clocks. One existing PeekPoke widget carries both
// reset and GPIO; no additional cycle controller is introduced.
class WithFireSimGPIOBridge extends Config(
  new Config((site, here, up) => {
    case FireSimGPIOBridgeEnabled => true
  }) ++
  new WithGPIOPunchthrough ++
  new HarnessBinder({
    case (th: FireSim, port: GPIOPinsPort, chipId: Int) =>
      th.registerPeekPokeSignal(s"chip_${chipId}_gpio_${port.gpioId}",
        FireSimGPIOPinModel(port.io))
  })
)
