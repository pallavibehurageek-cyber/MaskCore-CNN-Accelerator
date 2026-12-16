# export_caps.tcl -- one line per net, read by gls_power.py (9 fields):
#   <net> <total cap fF> <driver cell> <driver instance> <hier pins>
#   <driver pin> <slew rise ns> <slew fall ns> <loads>
# * total cap  = wire + every input pin on the net (SPEF if read, else the
#                wire-load model)
# * driver     = the standard cell driving the net ("-" = top-level input port,
#                or a net segment whose driver sits in another hierarchy level)
# * hier pins  = pins of kept-hierarchy blocks on this net (comma separated);
#                gls_power.py joins the pieces of one physical net through them
# * slew       = transition time at the driver pin (from the delay calculation)
# * loads      = standard-cell input pins on the net, "instance|cell|pin",
#                comma separated (for the cells' internal / hidden energy)
# Source inside OpenSTA after link_design (+ read_spef); writes $::caps_out.
set fh [open $::caps_out w]
foreach net [get_nets -hierarchical *] {
    set name [get_full_name $net]
    sta::redirect_string_begin
    report_net -digits 5 $name
    set rpt [sta::redirect_string_end]
    set cap 0.0
    if {[regexp {Total capacitance:\s*(\S+)} $rpt -> rng]} {
        set cap [lindex [split $rng "-"] end]     ;# "min-max" -> max
    }
    set drv "-"; set dinst "-"; set dpin "-"; set sr 0; set sf 0
    set hp {}; set ld {}
    foreach p [get_pins -quiet -of_objects $net] {
        set c [get_cells -of_objects $p]
        if {[get_property $c is_hierarchical]} {
            lappend hp [get_full_name $p]
        } elseif {[get_property $p direction] eq "output"} {
            set drv   [get_property $c ref_name]
            set dinst [get_full_name $c]
            set dpin  [get_property $p lib_pin_name]
            catch { set sr [get_property $p slew_max_rise] }
            catch { set sf [get_property $p slew_max_fall] }
        } else {
            lappend ld "[get_full_name $c]|[get_property $c ref_name]|[get_property $p lib_pin_name]"
        }
    }
    if {[llength $hp] == 0} { set hp "-" } else { set hp [join $hp ","] }
    if {[llength $ld] == 0} { set ld "-" } else { set ld [join $ld ","] }
    puts $fh "$name $cap $drv $dinst $hp $dpin $sr $sf $ld"
}
close $fh
