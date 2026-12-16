# sta.tcl -- OpenSTA: timing check, SDF (gate + wire delays) and net capacitances.
# Variables (set by the Makefile): LIB NETLIST TOP SPEF (or "none") WIRELOAD
#                                  CLK_NS SDF CAPS REPORT
read_liberty $::env(LIB)
read_verilog $::env(NETLIST)
link_design  $::env(TOP)

if {$::env(SPEF) ne "none" && [file exists $::env(SPEF)]} {
    read_spef $::env(SPEF)
    puts "\[sta\] wire RC from SPEF $::env(SPEF)"
} else {
    set_wire_load_model -name $::env(WIRELOAD)
    puts "\[sta\] no SPEF: wire RC from wire-load model $::env(WIRELOAD) (rough)"
}

create_clock -name clk -period $::env(CLK_NS) [get_ports clk]
set_propagated_clock [all_clocks]
set data_in [lsearch -inline -all -not -exact [all_inputs] [get_ports clk]]
set_input_delay  [expr {0.2 * $::env(CLK_NS)}] -clock clk $data_in
set_output_delay [expr {0.2 * $::env(CLK_NS)}] -clock clk [all_outputs]

set fh [open $::env(REPORT) w]; close $fh
report_checks -path_delay max -digits 3 >> $::env(REPORT)
report_checks -path_delay min -digits 3 >> $::env(REPORT)
set wns [sta::worst_slack_cmd max]
set whs [sta::worst_slack_cmd min]
puts [format "\[sta\] clock %.2f ns   setup WNS %.3f ns   hold WNS %.3f ns" \
      $::env(CLK_NS) [sta::time_sta_ui $wns] [sta::time_sta_ui $whs]]
if {$wns < 0 || $whs < 0} {
    puts "\[sta\] WARNING: timing NOT met -- the gate-level simulation will not be valid at this clock"
}

# -include_typ is REQUIRED: Icarus reads only the typ value of min:typ:max
write_sdf -include_typ -digits 4 $::env(SDF)
puts "\[sta\] wrote $::env(SDF)"

set ::caps_out $::env(CAPS)
source [file join [file dirname [info script]] .. scripts export_caps.tcl]
puts "\[sta\] wrote $::env(CAPS)"
exit
