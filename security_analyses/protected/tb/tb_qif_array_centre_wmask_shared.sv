//=====================================================================
// tb_qif_array_centre_wmask_shared.sv
//
// QIF capture on the centre PE of the CURRENT one-share-per-PE,
// shared-mask-column systolic array.
//
// DUT: protected_designs/source/systolic_array_wmask_shared.sv
// Secret: centre PE weight (model IP). Activations are public.
//
// Only the centre PE is dumped. Mask generation, weight masking and
// weight loading happen outside the capture window. The fresh row masks
// are generated inside the DUT and are never included in the dump scope.
//
// MASK_EN=1: normal masked run.
// MASK_EN=0: positive control; the DUT sets every row mask to zero and
//            the stored PE weight share becomes the plaintext weight.
//
// QN must be a multiple of 256 so every INT8 secret value appears equally
// often. Increase QN for stable estimates; see QIF_MASKED_ARRAY.md.
//=====================================================================
\`timescale 1ns/1ps

module tb_qif_array_centre_wmask_shared;

    localparam N    = 8;
    localparam ACCW = 32;
    localparam ROWS = 5;
    localparam COLS = 5;
    localparam CR   = ROWS / 2;
    localparam CC   = COLS / 2;
    localparam real CLK_PERIOD = 10.0;

    \`include "sca_capture.vh"
    \`include "qif_schedule.vh"

    reg clk = 1'b0;
    always #(CLK_PERIOD/2.0) clk = ~clk;

    reg reset_n;
    reg mask_en;
    reg mask_refresh;
    reg wt_load;
    reg [COLS*N-1:0] wt_flat;
    reg [ROWS-1:0] valid_act_in;
    reg [ROWS*N-1:0] act_flat;
    reg [COLS*ACCW-1:0] psum_flat;

    wire [COLS*ACCW-1:0] psum_out;
    wire [COLS-1:0] valid_sum_out;
    wire [ROWS*N-1:0] act_out;
    wire [ROWS-1:0] valid_act_out;

    systolic_array_wmask_shared #(
        .N(N), .ACCW(ACCW), .ROWS(ROWS), .COLS(COLS),
        .MASK_SEED(64'h9E3779B97F4A7C15)
    ) dut (
        .clk(clk),
        .reset_n(reset_n),
        .mask_en(mask_en),
        .mask_refresh(mask_refresh),
        .wt_load(wt_load),
        .wt_flat(wt_flat),
        .valid_act_in(valid_act_in),
        .act_flat(act_flat),
        .psum_flat(psum_flat),
        .psum_out(psum_out),
        .valid_sum_out(valid_sum_out),
        .act_out(act_out),
        .valid_act_out(valid_act_out)
    );

    // Only these centre-PE inputs are observed for capture self-checking.
    wire c_valid_in = dut.g_row[CR].g_col[CC].pe_inst.valid_in;
    wire signed [N-1:0] c_act_in = dut.g_row[CR].g_col[CC].pe_inst.act_in;

    reg cap_on;
    integer seen;
    reg signed [N-1:0] obs_act;

    always @(posedge clk) begin
        if (reset_n && cap_on && c_valid_in === 1'b1) begin
            seen = seen + 1;
            obs_act = c_act_in;
        end
    end

    reg signed [N-1:0] A [0:ROWS-1];
    reg signed [N-1:0] W [0:ROWS-1][0:COLS-1];

    integer QN;
    integer MASK_EN_I;
    integer QCAP;
    integer i, r, c, k, sid;
    integer secret_order [0:255];
    integer shuffle_j, shuffle_tmp;
    integer sval;
    reg signed [N-1:0] tmp8;

    initial begin
        qif_get_config("qif_array_centre_wmask_shared", 1);

        if (!$value$plusargs("QN=%d", QN)) QN = 65536;
        if (!$value$plusargs("MASK_EN=%d", MASK_EN_I)) MASK_EN_I = 1;
        if (!$value$plusargs("QCAP=%d", QCAP)) QCAP = 8;

        if (QN < 256 || (QN % 256) != 0) begin
            $display("[QIF] FATAL: QN must be >=256 and divisible by 256.");
            $finish;
        end
        if (QCAP < CR + CC + 1) begin
            $display("[QIF] FATAL: QCAP=%0d is too short for the centre PE.", QCAP);
            $finish;
        end

        qif_total = QN;
        mask_en = (MASK_EN_I != 0);

        $display("[QIF] centre PE of systolic_array_wmask_shared");
        $display("[QIF] secret=centre weight; MASK_EN=%0d; traces=%0d; QCAP=%0d",
                 MASK_EN_I, QN, QCAP);
        $display("[QIF] traces per secret value=%0d", QN/256);

        $dumpfile({OUTDIR, "/", TAG, ".vcd"});
        $dumpvars(0, dut.g_row[CR].g_col[CC].pe_inst);
        qif_open_meta("systolic_array_wmask_shared_centre_pe", CLK_PERIOD, QCAP, QN);

        reset_n = 1'b0;
        mask_refresh = 1'b0;
        wt_load = 1'b0;
        wt_flat = {(COLS*N){1'b0}};
        valid_act_in = {ROWS{1'b0}};
        act_flat = {(ROWS*N){1'b0}};
        psum_flat = {(COLS*ACCW){1'b0}};
        cap_on = 1'b0;
        seen = 0;
        obs_act = {N{1'b0}};

        repeat (4) @(posedge clk);
        @(negedge clk) reset_n = 1'b1;
        repeat (2) @(posedge clk);

        for (i = 0; i < QN; i = i + 1) begin
            qif_progress(i, QN);

            // Shuffle the complete secret space once per 256-trace block.
            // This keeps every value balanced while avoiding a monotonic
            // secret sweep that could alias with simulator-state drift.
            if ((i % 256) == 0) begin
                for (k = 0; k < 256; k = k + 1)
                    secret_order[k] = k;
                for (k = 255; k > 0; k = k - 1) begin
                    shuffle_j = rand_word(32) % (k + 1);
                    shuffle_tmp = secret_order[k];
                    secret_order[k] = secret_order[shuffle_j];
                    secret_order[shuffle_j] = shuffle_tmp;
                end
            end

            // Fresh random context on every trace.
            for (r = 0; r < ROWS; r = r + 1) begin
                A[r] = rand_i8(0);
                for (c = 0; c < COLS; c = c + 1)
                    W[r][c] = rand_i8(0);
            end

            // Sweep every signed INT8 secret exactly once per block,
            // in the randomized order prepared above.
            sid = secret_order[i % 256];
            sval = sid - 128;
            W[CR][CC] = sval;

            // Refresh the row masks before loading any weights.
            @(negedge clk) mask_refresh = 1'b1;
            repeat (ROWS) @(posedge clk);
            @(negedge clk) mask_refresh = 1'b0;

            // Weights shift down one row per cycle: bottom row first.
            for (k = 0; k < ROWS; k = k + 1) begin
                @(negedge clk);
                wt_load = 1'b1;
                for (c = 0; c < COLS; c = c + 1)
                    wt_flat[c*N +: N] = W[ROWS-1-k][c];
                @(posedge clk);
            end
            @(negedge clk);
            wt_load = 1'b0;
            wt_flat = {(COLS*N){1'b0}};

            // One skewed activation tile. The centre PE must see exactly
            // one valid operation within this capture window.
            seen = 0;
            cap_on = 1'b1;
            for (k = 0; k < QCAP; k = k + 1) begin
                @(negedge clk);
                valid_act_in = {ROWS{1'b0}};
                act_flat = {(ROWS*N){1'b0}};
                psum_flat = {(COLS*ACCW){1'b0}};
                if (k < ROWS) begin
                    valid_act_in[k] = 1'b1;
                    act_flat[k*N +: N] = A[k];
                end
                @(posedge clk);
                if (k == 0) trace_t0 = $realtime;
            end

            qif_trace_end(sid, sval, -1, -1);
            #1;
            cap_on = 1'b0;

            if (seen != 1) begin
                $display("[QIF] FATAL: trace %0d: centre PE saw %0d valid operations; expected exactly one.",
                         i, seen);
                $finish;
            end
            if (obs_act !== A[CR]) begin
                $display("[QIF] FATAL: trace %0d: centre PE activation %0d, expected %0d.",
                         i, obs_act, A[CR]);
                $finish;
            end

            // Flush all pipeline state outside the next capture window.
            @(negedge clk);
            valid_act_in = {ROWS{1'b0}};
            act_flat = {(ROWS*N){1'b0}};
            psum_flat = {(COLS*ACCW){1'b0}};
            repeat (ROWS + COLS) @(posedge clk);
        end

        repeat (2) @(posedge clk);
        sca_close_meta;
        $finish;
    end

endmodule
