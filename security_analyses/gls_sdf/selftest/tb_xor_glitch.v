`timescale 1ns/1ps
// a and b both rise at 5 ns. b reaches the XOR fast, a slowly (buffer +
// wire), so z must glitch: up at 5.05 ns, back down at 5.30 ns.
module tb;
  reg a = 0, b = 0; wire z;
  top u_top(.a(a), .b(b), .z(z));
  initial begin
    $sdf_annotate(`SDF, u_top);
    #5 a = 1; b = 1;
    #5 $finish;
  end
  always @(z) if ($realtime > 1) $display("z=%b at %0.3f ns", z, $realtime);
endmodule
