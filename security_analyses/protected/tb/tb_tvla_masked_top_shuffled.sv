`timescale 1ns/1ps
// TVLA uses the masked activation top; dumps are limited to the psum and
// shuffled-requantizer state aliases so a 10k-trace VCD remains practical.
module tb_tvla_masked_top_shuffled;
    parameter N = 8;
    parameter ACCW = 32;
    parameter SHARE_W = 32;
    parameter ROWS = 4;
    parameter COLS = 4;
    parameter WAVES = 4;
    parameter MW = 32;
    parameter SW = 6;
    parameter POOL_LEN = 1;

    localparam IF_DEPTH = ROWS * WAVES;
    localparam FL_DEPTH = ROWS * COLS;
    localparam OF_DEPTH = WAVES / POOL_LEN;
    localparam IF_AW = (IF_DEPTH <= 1) ? 1 : $clog2(IF_DEPTH);
    localparam FL_AW = (FL_DEPTH <= 1) ? 1 : $clog2(FL_DEPTH);
    localparam OF_AW = (OF_DEPTH <= 1) ? 1 : $clog2(OF_DEPTH);
    localparam CW = (POOL_LEN <= 1) ? 1 : $clog2(POOL_LEN + 1);
    localparam D = 8;
    localparam RQ_AW = $clog2(D);
    localparam RQ_CW = $clog2(D + 1);
    localparam CAPTURE = 120;
    localparam real CLK_NS = 10.0;

    reg clk = 1'b0;
    always #(CLK_NS / 2.0) clk = ~clk;

    reg reset_n = 1'b0;
    reg start = 1'b0;
    reg mask_en = 1'b1;
    reg if_wr_en = 1'b0;
    reg fl_wr_en = 1'b0;
    reg [IF_AW-1:0] if_wr_addr = 0;
    reg [FL_AW-1:0] fl_wr_addr = 0;
    reg [N-1:0] if_wr_data = 0;
    reg [N-1:0] fl_wr_data = 0;
    reg [COLS*ACCW-1:0] bias_flat = 0;
    reg [COLS*MW-1:0] m0_flat = 0;
    reg [COLS*SW-1:0] shift_flat = 0;
    reg [1:0] act_mode = 0;
    reg signed [N-1:0] act_clamp_high = 8'sd100;
    reg [2:0] act_leaky_shift = 2;
    reg [CW-1:0] pool_win_len = POOL_LEN;
    reg [COLS-1:0] of_rd_en = 0;
    reg [COLS*OF_AW-1:0] of_rd_addr_flat = 0;
    wire done;
    wire array_compute_done;
    wire [COLS-1:0] psum_ovf_flat;
    wire [COLS-1:0] requant_sat_flat;
    wire [COLS*N-1:0] of_rd_data_flat;

    top_masked_act #(
        .N(N), .ACCW(ACCW), .SHARE_W(SHARE_W),
        .ARRAY_ROWS(ROWS), .ARRAY_COLS(COLS), .WAVES(WAVES),
        .MW(MW), .SW(SW), .POOL_LEN(POOL_LEN), .MASK_SEED(64'd1)
    ) u_dut (
        .clk(clk), .reset_n(reset_n), .start(start), .mask_en(mask_en),
        .done(done), .array_compute_done(array_compute_done),
        .if_wr_en(if_wr_en), .if_wr_addr(if_wr_addr), .if_wr_data(if_wr_data),
        .fl_wr_en(fl_wr_en), .fl_wr_addr(fl_wr_addr), .fl_wr_data(fl_wr_data),
        .bias_flat(bias_flat), .m0_flat(m0_flat), .shift_flat(shift_flat),
        .act_mode(act_mode), .act_clamp_high(act_clamp_high),
        .act_leaky_shift(act_leaky_shift), .pool_win_len(pool_win_len),
        .psum_ovf_flat(psum_ovf_flat), .requant_sat_flat(requant_sat_flat),
        .of_rd_en(of_rd_en), .of_rd_addr_flat(of_rd_addr_flat),
        .of_rd_data_flat(of_rd_data_flat)
    );

    `include "sca_capture.vh"

    reg signed [N-1:0] fixed_act [0:IF_DEPTH-1];
    reg signed [N-1:0] trace_act [0:IF_DEPTH-1];
    reg signed [N-1:0] fixed_wt [0:FL_DEPTH-1];
    integer t, i, c, cyc;
    reg grp, eff;
    integer done_seen;
    integer acd_seen;
    integer shuf_ovf_seen;
    string dump_format;
    wire [COLS*2*D*ACCW-1:0] trace_state_ibuf;
    wire [COLS*2*D*RQ_AW-1:0] trace_state_lst;
    wire [COLS*2*D*(N+1)-1:0] trace_state_obuf;
    wire [COLS*4*RQ_CW-1:0] trace_state_counts;
    wire [COLS*96-1:0] trace_state_core;
    wire [COLS*64-1:0] trace_state_rng;
    wire [COLS-1:0] trace_state_flags;
    wire [COLS*ACCW-1:0] trace_signal_acc;
    wire [COLS*N-1:0] trace_signal_q;
    wire [COLS-1:0] trace_signal_valid;
    genvar gp, slot;

    generate
        for (gp = 0; gp < COLS; gp = gp + 1) begin : g_trace_shuffler
            assign trace_state_counts[gp*4*RQ_CW +: 4*RQ_CW] = {
                u_dut.g_post[gp].u_requant.u_shuf.olen[1],
                u_dut.g_post[gp].u_requant.u_shuf.olen[0],
                u_dut.g_post[gp].u_requant.u_shuf.orem[1],
                u_dut.g_post[gp].u_requant.u_shuf.orem[0]
            };
            assign trace_state_core[gp*96 +: 96] = {
                u_dut.g_post[gp].u_requant.u_shuf.u_core.prod_s2,
                u_dut.g_post[gp].u_requant.u_shuf.u_core.biased_s1
            };
            assign trace_state_rng[gp*64 +: 64] = u_dut.g_post[gp].u_requant.u_rng.s;
            assign trace_state_flags[gp] = u_dut.g_post[gp].u_requant.overflow;
            assign trace_signal_acc[gp*ACCW +: ACCW] = u_dut.g_post[gp].u_requant.acc_in;
            assign trace_signal_q[gp*N +: N] = u_dut.g_post[gp].u_requant.q_out;
            assign trace_signal_valid[gp] = u_dut.g_post[gp].u_requant.valid_out;
            for (slot = 0; slot < 2*D; slot = slot + 1) begin : g_trace_slot
                assign trace_state_ibuf[gp*2*D*ACCW + slot*ACCW +: ACCW] =
                    u_dut.g_post[gp].u_requant.u_shuf.ibuf[slot];
                assign trace_state_lst[gp*2*D*RQ_AW + slot*RQ_AW +: RQ_AW] =
                    u_dut.g_post[gp].u_requant.u_shuf.lst[slot];
                assign trace_state_obuf[gp*2*D*(N+1) + slot*(N+1) +: N+1] =
                    u_dut.g_post[gp].u_requant.u_shuf.obuf[slot];
            end
        end
    endgenerate

    task load_weights;
        integer j;
        begin
            for (j = 0; j < FL_DEPTH; j = j + 1) begin
                @(negedge clk);
                fl_wr_en = 1'b1;
                fl_wr_addr = j;
                fl_wr_data = fixed_wt[j];
            end
            @(negedge clk);
            fl_wr_en = 1'b0;
            fl_wr_addr = 0;
            fl_wr_data = 0;
        end
    endtask

    task load_activations;
        integer j;
        begin
            for (j = 0; j < IF_DEPTH; j = j + 1) begin
                @(negedge clk);
                if_wr_en = 1'b1;
                if_wr_addr = j;
                if_wr_data = trace_act[j];
            end
            @(negedge clk);
            if_wr_en = 1'b0;
            if_wr_addr = 0;
            if_wr_data = 0;
        end
    endtask

    initial begin
        sca_get_config("masked_act_shuffled");
        if (TVLA_TARGET != "act") begin
            $fatal(1, "[SCA] TVLA_TARGET=%0s -- use act", TVLA_TARGET);
        end

        for (i = 0; i < IF_DEPTH; i = i + 1)
            fixed_act[i] = rand_i8(0);
        for (i = 0; i < FL_DEPTH; i = i + 1)
            fixed_wt[i] = rand_i8(0);

        for (c = 0; c < COLS; c = c + 1) begin
            bias_flat[c*ACCW +: ACCW] = 32'sd137;
            m0_flat[c*MW +: MW] = 32'sh00004E8B;
            shift_flat[c*SW +: SW] = 6'd22;
        end

        if (!$value$plusargs("DUMP_FMT=%s", dump_format)) dump_format = "vcd";
        if (dump_format == "fst")
            $dumpfile({OUTDIR, "/", TAG, ".fst"});
        else
            $dumpfile({OUTDIR, "/", TAG, ".vcd"});
        $dumpvars(0, trace_state_ibuf);
        $dumpvars(0, trace_state_lst);
        $dumpvars(0, trace_state_obuf);
        $dumpvars(0, trace_state_counts);
        $dumpvars(0, trace_state_core);
        $dumpvars(0, trace_state_rng);
        $dumpvars(0, trace_state_flags);
        $dumpvars(0, trace_signal_acc);
        $dumpvars(0, trace_signal_q);
        $dumpvars(0, trace_signal_valid);

        repeat (5) @(posedge clk);
        @(negedge clk);
        reset_n = 1'b1;
        repeat (3) @(negedge clk);
        load_weights;
        sca_open_meta("top_masked_act_shuffled", CLK_NS, CAPTURE);
        $display("[SCA] masked activation top with shuffled requantizer, %0dx%0d WAVES=%0d capture=%0d cycles",
                 ROWS, COLS, WAVES, CAPTURE);

        for (t = 0; t < NTRACES; t = t + 1) begin
            grp = group_sched[t];
            eff = effective_random(grp);
            for (i = 0; i < IF_DEPTH; i = i + 1) begin
                trace_act[i] = rand_i8(0);
                if (!eff) trace_act[i] = fixed_act[i];
            end
            load_activations;

            done_seen = 0;
            acd_seen = 0;
            shuf_ovf_seen = 0;
            @(negedge clk);
            start = 1'b1;
            for (cyc = 0; cyc < CAPTURE; cyc = cyc + 1) begin
                @(posedge clk);
                if (cyc == 0) sca_trace_begin;
                #1;
                if (cyc == 0) start = 1'b0;
                if (array_compute_done) acd_seen = 1;
                if (done) done_seen = 1;
                if (|trace_state_flags) shuf_ovf_seen = 1;
            end
            @(negedge clk);
            sca_trace_end(grp);
            if (!acd_seen || !done_seen) begin
                $fatal(1, "[SCA] trace %0d did not finish in %0d cycles (array_done=%0d done=%0d)",
                       t, CAPTURE, acd_seen, done_seen);
            end
            if ((|psum_ovf_flat) !== 1'b0) begin
                $fatal(1, "[SCA] psum overflow on trace %0d", t);
            end
            if (shuf_ovf_seen) begin
                $fatal(1, "[SCA] shuffler overflow on trace %0d", t);
            end
            if (t % 200 == 0)
                $display("[SCA] trace %0d / %0d at %0t", t, NTRACES, $time);
        end

        repeat (2) @(posedge clk);
        sca_close_meta;
        $finish;
    end

endmodule
