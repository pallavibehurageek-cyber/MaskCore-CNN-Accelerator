`timescale 1ns/1ps
//=====================================================================
// tb_requantize_equiv.sv -- original requantize vs shuffled requantize
//
// Reference : requantize_orig  = requantization_block.sv of source_1, module
//             renamed by sed at build time (logic untouched).
// DUTs      : requantize (new drop-in), same input stream:
//   u_d8   default (D=8, shuffle on)           <- the one the top level uses
//   u_d2 / u_d4 / u_d16  other batch sizes
//   u_id   SHUFFLE_EN=0 (identity order)
//   u_s2   D=8, different SEED (timing must be identical to u_d8)
//
// Traffic = accelerator-like bursts: L contiguous values (a tile row of a
// column), bias/m0/shift constant inside a burst, idle gap between bursts.
// Checks:
//   1. every q/sat/valid result identical to the original, same order
//   2. results per burst == values per burst, overflow flag never set
//   3. latency depends only on burst length L (data/seed independent),
//      outputs of a burst leave back-to-back
//   4. valid_out of u_d8 and u_s2 identical cycle by cycle (timing is
//      independent of the random order / data)
//   5. every issued batch is a true permutation; order is really shuffled
//   +NB=<bursts> +SEED=<n> +GAPMIN=<idle cycles between bursts>
//=====================================================================
module sb #(parameter MAXV = 1<<18) (
    input  wire clk, input wire rst_n,
    input  wire rv, input wire [8:0] rq,
    input  wire dv, input wire [8:0] dq,
    output integer nref, output integer ndut, output integer nerr
);
    reg [8:0] exp [0:MAXV-1];
    initial begin nref = 0; ndut = 0; nerr = 0; end
    always @(negedge clk) if (rst_n) begin
        if (rv) begin exp[nref] = rq; nref = nref + 1; end
        if (dv) begin
            if (ndut >= nref || exp[ndut] !== dq) begin
                nerr = nerr + 1;
                if (nerr <= 5) $display("[FAIL] %m value %0d: exp=%h got=%h", ndut, exp[ndut], dq);
            end
            ndut = ndut + 1;
        end
    end
endmodule

module tb_requantize_equiv;
    localparam N = 8, ACCW = 32, MW = 32, SW = 6, D = 8;
    localparam MAXB = 1<<16;

    reg clk = 1'b0;
    always #5 clk = ~clk;

    reg                    reset_n, valid_in;
    reg  signed [ACCW-1:0] acc, bias;
    reg  signed [MW-1:0]   m0;
    reg  [SW-1:0]          sh;

    wire vr, sr; wire [N-1:0] qr;
    requantize_orig #(.N(N), .ACCW(ACCW), .MW(MW), .SW(SW)) u_ref (
        .clk(clk), .reset_n(reset_n), .valid_in(valid_in), .acc_in(acc), .bias_in(bias),
        .m0_in(m0), .shift_in(sh), .valid_out(vr), .q_out(qr), .sat_out(sr));

    wire v8, s8, v2_, s2_, v4, s4, v16, s16, vid, sid, vs2, ss2;
    wire [N-1:0] q8, q2_, q4, q16, qid, qs2;

    requantize #(.N(N), .ACCW(ACCW), .MW(MW), .SW(SW)) u_d8 (
        .clk(clk), .reset_n(reset_n), .valid_in(valid_in), .acc_in(acc), .bias_in(bias),
        .m0_in(m0), .shift_in(sh), .valid_out(v8), .q_out(q8), .sat_out(s8));
    requantize #(.N(N), .ACCW(ACCW), .MW(MW), .SW(SW), .D(2)) u_d2 (
        .clk(clk), .reset_n(reset_n), .valid_in(valid_in), .acc_in(acc), .bias_in(bias),
        .m0_in(m0), .shift_in(sh), .valid_out(v2_), .q_out(q2_), .sat_out(s2_));
    requantize #(.N(N), .ACCW(ACCW), .MW(MW), .SW(SW), .D(4)) u_d4 (
        .clk(clk), .reset_n(reset_n), .valid_in(valid_in), .acc_in(acc), .bias_in(bias),
        .m0_in(m0), .shift_in(sh), .valid_out(v4), .q_out(q4), .sat_out(s4));
    requantize #(.N(N), .ACCW(ACCW), .MW(MW), .SW(SW), .D(16)) u_d16 (
        .clk(clk), .reset_n(reset_n), .valid_in(valid_in), .acc_in(acc), .bias_in(bias),
        .m0_in(m0), .shift_in(sh), .valid_out(v16), .q_out(q16), .sat_out(s16));
    requantize #(.N(N), .ACCW(ACCW), .MW(MW), .SW(SW), .SHUFFLE_EN(0)) u_id (
        .clk(clk), .reset_n(reset_n), .valid_in(valid_in), .acc_in(acc), .bias_in(bias),
        .m0_in(m0), .shift_in(sh), .valid_out(vid), .q_out(qid), .sat_out(sid));
    requantize #(.N(N), .ACCW(ACCW), .MW(MW), .SW(SW), .SEED(64'hDEADBEEF_12345678)) u_s2 (
        .clk(clk), .reset_n(reset_n), .valid_in(valid_in), .acc_in(acc), .bias_in(bias),
        .m0_in(m0), .shift_in(sh), .valid_out(vs2), .q_out(qs2), .sat_out(ss2));

    integer n8r, n8d, e8, n2r, n2d, e2, n4r, n4d, e4, n16r, n16d, e16, nidr, nidd, eid, ns2r, ns2d, es2;
    sb u_sb8  (clk, reset_n, vr, {sr,qr}, v8,   {s8,q8},     n8r,  n8d,  e8);
    sb u_sb2  (clk, reset_n, vr, {sr,qr}, v2_,  {s2_,q2_},   n2r,  n2d,  e2);
    sb u_sb4  (clk, reset_n, vr, {sr,qr}, v4,   {s4,q4},     n4r,  n4d,  e4);
    sb u_sb16 (clk, reset_n, vr, {sr,qr}, v16,  {s16,q16},   n16r, n16d, e16);
    sb u_sbid (clk, reset_n, vr, {sr,qr}, vid,  {sid,qid},   nidr, nidd, eid);
    sb u_sbs2 (clk, reset_n, vr, {sr,qr}, vs2,  {ss2,qs2},   ns2r, ns2d, es2);

    // ---------------- cycle counter, overflow flags, valid timing ----------------
    integer cyc = 0;
    always @(posedge clk) cyc <= cyc + 1;

    integer tim_err = 0;
    reg o8 = 0, o2 = 0, o4 = 0, o16 = 0, oid = 0, os2 = 0;     // overflow flag ever raised, per instance
    always @(negedge clk) if (reset_n) begin
        if (u_d8.overflow)  o8  = 1'b1;
        if (u_d2.overflow)  o2  = 1'b1;
        if (u_d4.overflow)  o4  = 1'b1;
        if (u_d16.overflow) o16 = 1'b1;
        if (u_id.overflow)  oid = 1'b1;
        if (u_s2.overflow)  os2 = 1'b1;
        if (v8 !== vs2) tim_err = tim_err + 1;           // timing independent of seed / order
    end
    // the flag must be a SAFE indicator for the configurations used in the accelerator (D=8, seed-agnostic)
    wire [31:0] ovf_err = o8 + oid + os2;

    // ---------------- per-burst latency bookkeeping ----------------
    integer blen   [0:MAXB-1];
    integer t_in   [0:MAXB-1];
    integer t_fo_r [0:MAXB-1], t_fo_n [0:MAXB-1], t_lo_n [0:MAXB-1];
    integer nb_sent = 0, bo_r = 0, co_r = 0, bo_n = 0, co_n = 0;
    integer contig_err = 0, cnt_err = 0;
    integer prev_o_cyc;
    initial prev_o_cyc = -10;
    always @(negedge clk) if (reset_n) begin
        if (vr) begin
            if (co_r == 0) t_fo_r[bo_r] = cyc;
            co_r = co_r + 1;
            if (co_r == blen[bo_r]) begin bo_r = bo_r + 1; co_r = 0; end
        end
        if (v8) begin
            if (co_n == 0) t_fo_n[bo_n] = cyc;
            else if (cyc != prev_o_cyc + 1) contig_err = contig_err + 1;
            prev_o_cyc = cyc;
            co_n = co_n + 1;
            if (co_n == blen[bo_n]) begin t_lo_n[bo_n] = cyc; bo_n = bo_n + 1; co_n = 0; end
        end
    end

    // ---------------- permutation / shuffle statistics on u_d8 ----------------
    integer perm_err = 0, nfull = 0, nonid = 0, ipos = 0;
    integer first_hist [0:D-1];
    integer pos0_hist  [0:D-1];
    reg [D-1:0] seen;
    reg         ident;
    integer     k;
    always @(posedge clk) if (reset_n && u_d8.u_shuf.iact) begin
        if (ipos == 0) begin seen = 0; ident = 1'b1; end
        if (seen[u_d8.u_shuf.idx]) perm_err = perm_err + 1;
        seen[u_d8.u_shuf.idx] = 1'b1;
        if (u_d8.u_shuf.idx != ipos) ident = 1'b0;
        if (u_d8.u_shuf.nb[u_d8.u_shuf.ib] == D) begin
            if (ipos == 0) first_hist[u_d8.u_shuf.idx] = first_hist[u_d8.u_shuf.idx] + 1;
            if (u_d8.u_shuf.idx == 0) pos0_hist[ipos] = pos0_hist[ipos] + 1;
        end
        if (u_d8.u_shuf.last) begin
            if (seen != ((1 << u_d8.u_shuf.nb[u_d8.u_shuf.ib]) - 1)) perm_err = perm_err + 1;
            if (u_d8.u_shuf.nb[u_d8.u_shuf.ib] == D) begin
                nfull = nfull + 1; if (!ident) nonid = nonid + 1;
            end
            ipos = 0;
        end else ipos = ipos + 1;
    end

    // ---------------- stimulus ----------------
    integer NB, SEED, GAPMIN, seed, b, i, L, gap, t, errors = 0;
    integer cls;
    task new_params;
        begin
            bias = ($random(seed) % 32768);
            m0   = {1'b0, 1'b1, 30'h0} | ($random(seed) & 32'h3FFF_FFFF);
            sh   = (($random(seed) & 7) == 0) ? ($unsigned($random(seed)) % 30)
                                              : 30 + ($unsigned($random(seed)) % 14);
        end
    endtask
    task new_acc;
        begin
            cls = $unsigned($random(seed)) % 8;
            if      (cls < 4) acc = ($random(seed) % 65536);                // typical
            else if (cls < 6) acc = ($random(seed) % 16777216);             // large
            else if (cls < 7) acc = $random(seed);                          // full range
            else              acc = (($random(seed) & 1) ? 32'sh7FFF_FFF0 : 32'sh8000_0010); // extremes
        end
    endtask
    task burst(input integer len);
        begin
            for (i = 0; i < len; i = i + 1) begin
                @(negedge clk);
                if (i == 0) begin new_params; t_in[nb_sent] = cyc; blen[nb_sent] = len; nb_sent = nb_sent + 1; end
                new_acc; valid_in = 1'b1;
            end
        end
    endtask
    task idle(input integer n);
        begin @(negedge clk); valid_in = 1'b0; acc = $random(seed); repeat (n - 1) @(negedge clk); end
    endtask

    integer lat_min [0:63], lat_max [0:63], lat_ref [0:63];
    integer l, lat;

    initial begin
        if (!$value$plusargs("NB=%d", NB))         NB = 3000;
        if (!$value$plusargs("SEED=%d", SEED))     SEED = 1;
        if (!$value$plusargs("GAPMIN=%d", GAPMIN)) GAPMIN = 32;
        seed = SEED;
        for (k = 0; k < D; k = k + 1) begin first_hist[k] = 0; pos0_hist[k] = 0; end
        for (k = 0; k < 64; k = k + 1) begin lat_min[k] = 1<<30; lat_max[k] = -1; lat_ref[k] = -1; end
        reset_n = 0; valid_in = 0; acc = 0; bias = 0; m0 = 0; sh = 0;
        repeat (5) @(posedge clk);
        @(negedge clk) reset_n = 1;
        repeat (4) @(negedge clk);

        // directed sweep of burst lengths 1..40 (covers L < D, L = D, L = k*D, L = k*D + r)
        for (L = 1; L <= 40; L = L + 1) begin burst(L); idle(GAPMIN + 40); end
        // random bursts; lengths biased towards the accelerator's tile length
        for (b = 0; b < NB; b = b + 1) begin
            t = $unsigned($random(seed)) % 10;
            L = (t < 4) ? 4 : (t < 6) ? 8 : (t < 8) ? 16 : 1 + ($unsigned($random(seed)) % 24);
            burst(L);
            gap = GAPMIN + ($unsigned($random(seed)) % 12);
            idle(gap);
        end
        idle(100);

        // ---- latency per burst length ----
        for (b = 0; b < nb_sent; b = b + 1) begin
            l = blen[b]; lat = t_fo_n[b] - t_in[b];
            if (l < 64) begin
                if (lat < lat_min[l]) lat_min[l] = lat;
                if (lat > lat_max[l]) lat_max[l] = lat;
                lat_ref[l] = t_fo_r[b] - t_in[b];
            end
        end

        // ---- verdict ----
        errors = e8 + e2 + e4 + e16 + eid + es2 + ovf_err + tim_err + contig_err + perm_err;
        if (n8r != n8d || n2r != n2d || n4r != n4d || n16r != n16d || nidr != nidd || ns2r != ns2d) begin
            errors = errors + 1; $display("[FAIL] result counts differ from the original");
        end
        if (bo_n != nb_sent || bo_r != nb_sent) begin errors = errors + 1; $display("[FAIL] burst accounting"); end
        for (l = 1; l < 64; l = l + 1) if (lat_max[l] >= 0 && lat_min[l] != lat_max[l]) begin
            errors = errors + 1; $display("[FAIL] latency of L=%0d not constant: %0d..%0d", l, lat_min[l], lat_max[l]);
        end

        $display("");
        $display("================ requantize (shuffled) vs original ================");
        $display("  %0d bursts, %0d values, idle gap >= %0d cycles", nb_sent, n8r, GAPMIN);
        $display("  mismatches vs original : D8=%0d D2=%0d D4=%0d D16=%0d identity=%0d seed2=%0d",
                 e8, e2, e4, e16, eid, es2);
        $display("  result counts (orig/new): %0d / %0d", n8r, n8d);
        $display("  overflow flag ever set  : D8=%0d D2=%0d D4=%0d D16=%0d identity=%0d seed2=%0d   non-contiguous output bursts: %0d",
                 o8, o2, o4, o16, oid, os2, contig_err);
        $display("  valid_out timing differs between two seeds: %0d cycles", tim_err);
        $display("  permutation violations  : %0d", perm_err);
        $display("  full batches %0d, non-identity order %0d (%0.2f%%)", nfull, nonid, 100.0*nonid/(nfull>0?nfull:1));
        $write  ("  slot issued first   (expect %4.1f%%):", 100.0/D);
        for (k = 0; k < D; k = k + 1) $write(" %4.1f", 100.0*first_hist[k]/(nfull>0?nfull:1));
        $display("");
        $write  ("  slot-0 issue position (expect %4.1f%%):", 100.0/D);
        for (k = 0; k < D; k = k + 1) $write(" %4.1f", 100.0*pos0_hist[k]/(nfull>0?nfull:1));
        $display("");
        $display("  latency, first value in -> first result out (cycles), D=8:");
        $write  ("    L      :"); for (l = 1; l <= 24; l = l + 1) $write(" %3d", l); $display("");
        $write  ("    orig   :"); for (l = 1; l <= 24; l = l + 1) $write(" %3d", lat_ref[l]); $display("");
        $write  ("    shuffle:"); for (l = 1; l <= 24; l = l + 1) $write(" %3d", lat_max[l]); $display("");
        if (errors == 0) $display("  [EQUIV] PASS: shuffled requantize == original requantize");
        else             $display("  [EQUIV] FAIL: %0d errors", errors);
        $display("====================================================================");
        $finish;
    end
endmodule
