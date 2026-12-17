`timescale 1ns/1ps
//=====================================================================
// tb_system_equiv.sv -- full-accelerator workload, logs compared between a
// run with the ORIGINAL requantizer and a run with the SHUFFLED one.
//
// Compile-time macros (see sim/run_system.sh):
//   TOPMOD   flexnn_top | top_masked_act     (design under test)
//   MASKCONN `define'd to ".mask_en(1'b1)," for the masked-array top, else empty
//   ROWS COLS WAVES POOL   array / tile / pooling configuration
//   NRUN     number of layers (tiles) executed
//   BTB      0: wait for `done`, read the output scratchpad before the next run
//            1: back-to-back, next `start` is issued as soon as the array
//               reports compute_done (does not wait for the requantizer drain)
// Logs (diffed between the two builds):
//   <PFX>_data.txt    requantizer outputs, output-scratchpad writes, readback
//   <PFX>_timing.txt  start->array_compute_done and start->done cycle counts
//=====================================================================
`ifndef ROWS
 `define ROWS 4
`endif
`ifndef COLS
 `define COLS 4
`endif
`ifndef WAVES
 `define WAVES 4
`endif
`ifndef POOL
 `define POOL 1
`endif
`ifndef NRUN
 `define NRUN 60
`endif
`ifndef BTB
 `define BTB 0
`endif
`ifndef MASKCONN
 `define MASKCONN
`endif
`ifndef PFX
 `define PFX "run"
`endif

module tb_system_equiv;
    localparam N = 8, ACCW = 32, MW = 32, SW = 6;
    localparam ROWS = `ROWS, COLS = `COLS, WAVES = `WAVES, POOL = `POOL, NRUN = `NRUN;
    localparam IF_DEPTH  = ROWS * WAVES;
    localparam FL_DEPTH  = ROWS * COLS;
    localparam OF_DEPTH  = WAVES / POOL;
    localparam IF_ADDR_W = (IF_DEPTH <= 1) ? 1 : $clog2(IF_DEPTH);
    localparam FL_ADDR_W = (FL_DEPTH <= 1) ? 1 : $clog2(FL_DEPTH);
    localparam OF_ADDR_W = (OF_DEPTH <= 1) ? 1 : $clog2(OF_DEPTH);
    localparam CW        = (POOL <= 1) ? 1 : $clog2(POOL+1);

    reg clk = 1'b0;
    always #5 clk = ~clk;

    reg reset_n = 1'b0, start = 1'b0;
    wire done, array_compute_done;
    reg                      if_wr_en = 0, fl_wr_en = 0;
    reg [IF_ADDR_W-1:0]      if_wr_addr = 0;
    reg [FL_ADDR_W-1:0]      fl_wr_addr = 0;
    reg [N-1:0]              if_wr_data = 0, fl_wr_data = 0;
    reg [COLS*ACCW-1:0]      bias_flat = 0;
    reg [COLS*MW-1:0]        m0_flat = 0;
    reg [COLS*SW-1:0]        shift_flat = 0;
    reg [1:0]                act_mode = 0;
    reg signed [N-1:0]       act_clamp_high = 8'sd100;
    reg [2:0]                act_leaky_shift = 3'd2;
    reg [CW-1:0]             pool_win_len = POOL;
    wire [COLS-1:0]          psum_ovf_flat, requant_sat_flat;
    reg  [COLS-1:0]          of_rd_en = 0;
    reg  [COLS*OF_ADDR_W-1:0] of_rd_addr_flat = 0;
    wire [COLS*N-1:0]        of_rd_data_flat;

    `TOPMOD #(.ARRAY_ROWS(ROWS), .ARRAY_COLS(COLS), .WAVES(WAVES), .POOL_LEN(POOL)) dut (
        .clk(clk), .reset_n(reset_n), .start(start), `MASKCONN
        .done(done), .array_compute_done(array_compute_done),
        .if_wr_en(if_wr_en), .if_wr_addr(if_wr_addr), .if_wr_data(if_wr_data),
        .fl_wr_en(fl_wr_en), .fl_wr_addr(fl_wr_addr), .fl_wr_data(fl_wr_data),
        .bias_flat(bias_flat), .m0_flat(m0_flat), .shift_flat(shift_flat),
        .act_mode(act_mode), .act_clamp_high(act_clamp_high), .act_leaky_shift(act_leaky_shift),
        .pool_win_len(pool_win_len),
        .psum_ovf_flat(psum_ovf_flat), .requant_sat_flat(requant_sat_flat),
        .of_rd_en(of_rd_en), .of_rd_addr_flat(of_rd_addr_flat), .of_rd_data_flat(of_rd_data_flat));

    integer fd, ft;
    integer cyc = 0;
    always @(posedge clk) cyc <= cyc + 1;

    // ---------------- logs ----------------
    integer n_q = 0, n_w = 0, n_ovf = 0;
    genvar gp;
    generate
        for (gp = 0; gp < COLS; gp = gp + 1) begin : g_mon
            always @(negedge clk) if (reset_n) begin
                // requantizer output stream (valid-gated): q, sat, in order
                if (dut.g_post[gp].u_requant.valid_out) begin
                    $fwrite(fd, "Q c%0d %0d %0d\n", gp, dut.g_post[gp].u_requant.q_out, dut.g_post[gp].u_requant.sat_out);
                    n_q = n_q + 1;
                end
                // output scratchpad writes (after activation + maxpool)
                if (dut.of_wr_en_c[gp]) begin
                    $fwrite(fd, "W c%0d a%0d %0d\n", gp, dut.of_wr_addr_flat_c[gp*OF_ADDR_W +: OF_ADDR_W],
                            dut.mp_y_flat[gp*N +: N]);
                    n_w = n_w + 1;
                end
            end
        end
    endgenerate
    always @(negedge clk) if (reset_n && (|psum_ovf_flat)) n_ovf = n_ovf + 1;
    // shuffler hazard flag (exists only in the shuffled build; reads 'x'-free 0 for orig via ifdef)
    integer n_rqovf = 0;
`ifdef SHUF_BUILD
    generate for (gp = 0; gp < COLS; gp = gp + 1) begin : g_ovf
        always @(negedge clk) if (reset_n && dut.g_post[gp].u_requant.overflow === 1'b1) n_rqovf = n_rqovf + 1;
    end endgenerate
`endif

    // ---------------- stimulus helpers ----------------
    integer seed, SEED, run, i, c, a, t_start, t_acd, t_done;
    integer w_ok;
    task write_inputs;
        begin
            for (i = 0; i < FL_DEPTH; i = i + 1) begin
                @(negedge clk); fl_wr_en = 1; fl_wr_addr = i; fl_wr_data = $random(seed);
            end
            for (i = 0; i < IF_DEPTH; i = i + 1) begin
                @(negedge clk); if_wr_en = 1; if_wr_addr = i; if_wr_data = $random(seed);
            end
            @(negedge clk); fl_wr_en = 0; if_wr_en = 0;
        end
    endtask
    task new_layer_params;
        integer cc, kind;
        begin
            for (cc = 0; cc < COLS; cc = cc + 1) begin
                bias_flat[cc*ACCW +: ACCW] = ($random(seed) % 20000);
                m0_flat  [cc*MW   +: MW  ] = {1'b0, 1'b1, 30'h0} | ($random(seed) & 32'h3FFF_FFFF);
                kind = $unsigned($random(seed)) % 4;                      // some layers saturate
                shift_flat[cc*SW +: SW]    = (kind == 0) ? 28 + ($unsigned($random(seed)) % 6)
                                                         : 38 + ($unsigned($random(seed)) % 7);
            end
            act_mode        = $random(seed);
            act_clamp_high  = 8'sd20 + ($unsigned($random(seed)) % 100);
            act_leaky_shift = $random(seed);
            pool_win_len    = POOL;
        end
    endtask
    task read_outputs;
        integer rc, ra;
        begin
            for (ra = 0; ra < OF_DEPTH; ra = ra + 1) begin
                @(negedge clk);
                of_rd_en = {COLS{1'b1}};
                for (rc = 0; rc < COLS; rc = rc + 1) of_rd_addr_flat[rc*OF_ADDR_W +: OF_ADDR_W] = ra;
                @(negedge clk);                              // 1-cycle SRAM read latency
                of_rd_en = 0;
                for (rc = 0; rc < COLS; rc = rc + 1)
                    $fwrite(fd, "R c%0d a%0d %0d\n", rc, ra, of_rd_data_flat[rc*N +: N]);
            end
        end
    endtask
    task pulse_start;
        begin @(negedge clk); start = 1; t_start = cyc; @(negedge clk); start = 0; end
    endtask

    initial begin
        if (!$value$plusargs("SEED=%d", SEED)) SEED = 1;
        seed = SEED;
        fd = $fopen({`PFX, "_data.txt"}, "w");
        ft = $fopen({`PFX, "_timing.txt"}, "w");
        repeat (5) @(posedge clk);
        @(negedge clk) reset_n = 1;
        repeat (3) @(negedge clk);

        // BTB = 0 : normal. Fresh data + fresh layer parameters per run, wait for `done`, read back.
        // BTB = 1 : back-to-back launch: `start` 3 cycles after array_compute_done, same data/params
        //           every run (layer parameters are static inputs and must not change while a tile drains).
        // BTB = 2 : as 1 but fresh input data is written (during the previous tile's drain) before each start.
        if (`BTB != 0) new_layer_params;
        for (run = 0; run < NRUN; run = run + 1) begin
            $fwrite(fd, "RUN %0d\n", run);
            if (`BTB == 0) begin write_inputs; new_layer_params; end
            else if (`BTB == 2 || run == 0) write_inputs;
            pulse_start;
            t_acd = -1; t_done = -1;
            if (`BTB != 0) begin
                while (!array_compute_done) @(negedge clk);
                t_acd = cyc - t_start;
                repeat (2) @(negedge clk);
            end else begin
                while (!done) begin @(negedge clk); if (array_compute_done && t_acd < 0) t_acd = cyc - t_start; end
                t_done = cyc - t_start;
                $fwrite(ft, "run %0d array_compute_done=%0d done=%0d\n", run, t_acd, t_done);
                repeat (2) @(negedge clk);
                read_outputs;
                $fwrite(ft, "run %0d sat_flat_idle=%b\n", run, requant_sat_flat);
            end
        end
        if (`BTB != 0) begin
            repeat (200) @(negedge clk);       // let the last tile drain, then read its result
            read_outputs;
        end
        repeat (50) @(negedge clk);
        $fwrite(ft, "n_q=%0d n_w=%0d psum_ovf_cycles=%0d\n", n_q, n_w, n_ovf);
        $display("[%0s] runs=%0d requant_outputs=%0d of_writes=%0d psum_ovf_cycles=%0d shuffler_overflow_cycles=%0d", `PFX, NRUN, n_q, n_w, n_ovf, n_rqovf);
        $fclose(fd); $fclose(ft);
        $finish;
    end

    initial begin #500000000; $display("[%0s] TIMEOUT", `PFX); $finish; end
endmodule
