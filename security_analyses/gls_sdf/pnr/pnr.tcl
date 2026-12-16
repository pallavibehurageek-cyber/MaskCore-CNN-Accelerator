# pnr.tcl -- OpenROAD: make the Yosys netlist physically realistic for GLS.
#
# A raw Yosys netlist has no buffering: single gates drive thousands of
# inputs, and its delays are meaningless (paths of 40-140 ns on a 10 ns
# clock). This script places the cells, buffers/resizes high-fanout nets,
# builds the clock tree and repairs setup/hold. No detailed routing: for
# glitch simulation the placement-based wire estimate is enough.
#
# Inputs (environment, set by the Makefile):
#   TECH_LEF CELL_LEF LIB NETLIST_IN TOP SDC OUT_DIR CORE_UTIL
# Outputs: $OUT_DIR/netlist_pnr.v   $OUT_DIR/pnr.spef   $OUT_DIR/pnr_timing.rpt

set out $::env(OUT_DIR)

read_lef     $::env(TECH_LEF)
read_lef     $::env(CELL_LEF)
read_liberty $::env(LIB)
read_verilog $::env(NETLIST_IN)
link_design  $::env(TOP)
read_sdc     $::env(SDC)

# cells the tools must not insert
foreach p {SDFF* TBUF* TINV* DLH* DLL* CLKGATE* ANTENNA* FILLCELL* WELLTAP*} {
    set c [get_lib_cells -quiet $p]
    if {[llength $c]} { set_dont_use $c }
}

# wire RC per unit length from the tech LEF (RPERSQ / CPERSQDIST)
set_wire_rc -signal -layer metal3
set_wire_rc -clock  -layer metal5

# floorplan: same utilisation idea as timing/scripts/pnr.tcl
initialize_floorplan -utilization $::env(CORE_UTIL) -aspect_ratio 1.0 -core_space 2.0 \
                     -site FreePDK45_38x28_10R_NP_162NW_34O
make_tracks
place_pins -hor_layers metal3 -ver_layers metal4

# placement + design-rule repair (buffers on high-fanout nets, resizing)
global_placement -density 0.60
estimate_parasitics -placement
repair_design
detailed_placement

# clock tree
clock_tree_synthesis -root_buf CLKBUF_X3 -buf_list {CLKBUF_X1 CLKBUF_X2 CLKBUF_X3}
set_propagated_clock [all_clocks]
estimate_parasitics -placement
repair_design
repair_timing -setup -setup_margin 0.2
repair_timing -hold  -hold_margin  0.05 -setup_margin 0.2
detailed_placement
check_placement

# outputs: wire parasitics from the placement (no routing needed for GLS).
# Older OpenROAD builds cannot write SPEF from placement estimates: then
# global-route and write it from the global routes (as timing/scripts/pnr.tcl).
if {[catch {estimate_parasitics -placement -spef_file $out/pnr.spef} err]} {
    puts "\[pnr\] SPEF from placement not available ($err) -- using global routing"
    set_routing_layers -signal metal2-metal7 -clock metal4-metal7
    global_route -congestion_iterations 50
    estimate_parasitics -global_routing -spef_file $out/pnr.spef
}
write_verilog $out/netlist_pnr.v
report_checks -path_delay max -digits 3  > $out/pnr_timing.rpt
report_checks -path_delay min -digits 3 >> $out/pnr_timing.rpt
report_wns >> $out/pnr_timing.rpt
report_tns >> $out/pnr_timing.rpt
exit
