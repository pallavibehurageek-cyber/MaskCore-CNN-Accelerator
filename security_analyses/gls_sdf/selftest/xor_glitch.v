`timescale 1ns/1ps
module top(input a, input b, output z);
  wire a_d, z_i;
  BUF_X1 u_buf (.A(a), .Z(a_d));
  XOR2_X1 u_x (.A(a_d), .B(b), .Z(z_i));
  BUF_X1 u_o (.A(z_i), .Z(z));
endmodule
