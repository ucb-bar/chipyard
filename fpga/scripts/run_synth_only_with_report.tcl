# Synth-only flow + hierarchical utilization report.
# Mirrors fpga/fpga-shells/xilinx/common/tcl/synth-only.tcl + report.tcl but
# does NOT call route/place/bitstream, and skips timing/DRC checks (those
# need routed netlists).  Output:
#   $wrkdir/post_synth.dcp
#   $wrkdir/report/utilization.txt           (default depth)
#   $wrkdir/report/utilization_h_flat.txt    (full hierarchy expanded)
#
# All inputs come via the standard prologue.tcl argv parser:
#   -top-module / -F / -board / -ip-vivado-tcls
# (same as the bitstream flow).

# Locate fpga-shells common tcl dir so we can source its scripts unchanged.
set fpga_dir   [file normalize [file join [file dirname [info script]] .. fpga-shells]]
set scriptdir  [file join $fpga_dir xilinx common tcl]

# Parse args + open project (prologue.tcl reads -top-module/-F/-board/etc).
source [file join $scriptdir "prologue.tcl"]

# Read sources + boilerplate IP setup.
source [file join $scriptdir "init.tcl"]

# Synthesize.  This writes $wrkdir/post_synth.dcp.
source [file join $scriptdir "synth.tcl"]

# Hierarchical utilization report (the slice the user actually wants).
set rptdir [file join $wrkdir report]
file mkdir $rptdir
report_utilization -hierarchical                       -file [file join $rptdir utilization.txt]
report_utilization -hierarchical -hierarchical_depth 6 -file [file join $rptdir utilization_h6.txt]
report_utilization                                     -file [file join $rptdir utilization_flat.txt]

puts "=== synth-only-with-report DONE.  Reports in $rptdir"
