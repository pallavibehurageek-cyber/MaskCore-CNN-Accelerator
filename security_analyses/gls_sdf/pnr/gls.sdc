# 100 MHz, as in timing/constraints.sdc (CLK_NS comes from the Makefile)
set clk_period $::env(CLK_NS)
create_clock -name clk -period $clk_period [get_ports clk]
set data_inputs [lsearch -inline -all -not -exact [all_inputs] [get_ports clk]]
set_input_delay  [expr {0.2 * $clk_period}] -clock clk $data_inputs
set_output_delay [expr {0.2 * $clk_period}] -clock clk [all_outputs]
set_load 0.005 [all_outputs]
