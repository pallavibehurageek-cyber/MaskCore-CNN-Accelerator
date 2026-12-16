# synth.tcl -- Yosys: RTL -> FreePDK45 (NanGate) gate netlist.
# Run as:  yosys -c synth/synth.tcl      (the Makefile sets the variables below)
#   LIB      liberty file (stdcells.lib)
#   TOP      top module
#   FILES    RTL files (space separated)
#   INCDIR   include directory (msk_counts.vh)
#   PARAMS   "NAME=VAL NAME=VAL ..."
#   KEEP     module names whose hierarchy is kept (one block = one instance path,
#            so every net can later be traced back to its block)
#   OUT      output netlist
yosys -import

set lib   $::env(LIB)
set top   $::env(TOP)

read_liberty -lib $lib
foreach f $::env(FILES) {
    read_verilog -sv -I $::env(INCDIR) $f
}
foreach kv $::env(PARAMS) {
    lassign [split $kv =] k v
    chparam -set $k $v $top
}
hierarchy -check -top $top

# Keep the top-level blocks as separate modules. Yosys renames parameterised
# modules to  $paramod$<hash>\name  or  $paramod\name\P=...  , hence the two
# wildcard patterns. A pattern that matches nothing only prints a warning.
foreach m $::env(KEEP) {
    catch { setattr -mod -set keep_hierarchy 1 *\\$m }
    catch { setattr -mod -set keep_hierarchy 1 *\\$m\\* }
}

# flatten everything else; NO retiming (it would move the masking registers)
synth -top $top -flatten
opt_clean -purge

# Scan / tri-state / latch / clock-gate cells are not wanted
set dont_use {-dont_use SDFF* -dont_use TBUF* -dont_use TINV* -dont_use DLH* -dont_use DLL* -dont_use CLKGATE* -dont_use ANTENNA* -dont_use FILLCELL* -dont_use WELLTAP*}
# older Yosys releases have no -dont_use on dfflibmap/abc: fall back without it
if {[catch {dfflibmap -liberty $lib {*}$dont_use}]} { dfflibmap -liberty $lib }
opt
if {[catch {abc -D 8000 -liberty $lib {*}$dont_use}]} { abc -D 8000 -liberty $lib }
opt_clean -purge

hilomap -singleton -hicell LOGIC1_X1 Z -locell LOGIC0_X1 Z
setundef -zero
splitnets
insbuf -buf BUF_X2 A Z
opt_clean -purge
stat -liberty $lib
write_verilog -noattr -noexpr $::env(OUT)
