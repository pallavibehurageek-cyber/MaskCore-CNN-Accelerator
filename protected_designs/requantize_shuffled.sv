//=====================================================================
// requantize_shuffled.sv  --  shuffling engine around requantize_core
//
// Adapted from protected_designs/source/requantize_shuffled.sv (unmasked
// shuffling only; no masking logic). Changes w.r.t. the reference:
//   1. the wrapped core is `requantize_core` (the unchanged datapath of
//      requantization_block.sv, renamed so that `requantize` can be the
//      drop-in wrapper in requantize.sv);
//   2. new parameter AUTO_FLUSH: a gap in the input stream closes a
//      partial batch, so the engine needs no flush input from the top
//      level (flush_in is still available and is OR-ed in);
//   3. the requantize_shuffled_top convenience module is dropped (the
//      drop-in wrapper in requantize.sv plays that role);
//   4. `overflow` (simulation aid) also flags a result that arrives while
//      its reorder bank is still streaming an older batch (the reference
//      only flagged the input-bank case).
// Algorithm, storage, FSM and the INORDER reorder buffer are the reference's.
//
//   FILL   : D slots per bank, two banks (ping-pong)
//   ISSUE  : inside-out Fisher-Yates, one random draw per cycle
//              j = (rnd * remaining) >> RW ;  out = list[j] ;
//              list[j] = list[remaining-1]
//   REORDER: INORDER=1 puts results back into arrival order and streams
//            them one per cycle (what the downstream maxpool needs).
//=====================================================================
module requantize_shuffled #(
    parameter N       = 8,
    parameter ACCW    = 32,
    parameter MW      = 32,
    parameter SW      = 6,
    parameter D       = 8,      // batch size (power of two, >= 2)
    parameter RW      = 16,     // random bits per cycle
    parameter INORDER = 1,
    parameter AUTO_FLUSH = 0    // 1: close a partial batch on the first cycle without valid_in
)(
    input  wire                   clk,
    input  wire                   reset_n,
    input  wire                   valid_in,
    input  wire signed [ACCW-1:0] acc_in,
    input  wire signed [ACCW-1:0] bias_in,
    input  wire signed [MW-1:0]   m0_in,
    input  wire        [SW-1:0]   shift_in,
    input  wire                   flush_in,
    input  wire                   shuf_en,
    input  wire        [RW-1:0]   rnd_in,
    output reg                    valid_out,
    output reg         [N-1:0]    q_out,
    output reg                    sat_out,
    output reg         [$clog2(D)-1:0] idx_out,   // slot in the batch (INORDER = 0)
    output wire                   busy,
    output reg                    overflow        // rule violated (simulation aid)
);
    localparam AW = $clog2(D);
    localparam CW = $clog2(D + 1);

    // ------------------------- storage -------------------------
    reg signed [ACCW-1:0] ibuf  [0:2*D-1];      // input values, {bank, slot}
    reg        [AW-1:0]   lst   [0:2*D-1];      // remaining slots per bank
    reg signed [ACCW-1:0] bias_b [0:1];
    reg signed [MW-1:0]   m0_b   [0:1];
    reg        [SW-1:0]   sh_b   [0:1];
    reg        [CW-1:0]   rem    [0:1];         // values still to issue per bank
    reg        [CW-1:0]   nb     [0:1];         // batch size per bank

    reg            fb;                          // bank being filled
    reg [CW-1:0]   fcnt;                        // values in the fill bank
    reg            ib;                          // bank being issued
    reg [CW-1:0]   iseq;                        // issue position (shuf_en = 0)

    // ------------------------- fill -------------------------
    // AUTO_FLUSH: a gap in the stream (valid_in low while the fill bank holds
    // values) closes the batch. Depends on arrival timing only, never on data.
    wire          flush_i = flush_in | (AUTO_FLUSH != 0 && !valid_in && fcnt != 0);
    wire [CW-1:0] fnext  = fcnt + (valid_in ? 1'b1 : 1'b0);
    wire          fclose = (fnext == D) || (flush_i && fnext != 0);

    // ------------------------- issue -------------------------
    wire              iact  = (rem[ib] != 0);
    wire [RW+CW-1:0]  jprod = rnd_in * rem[ib];
    wire [AW-1:0]     jr    = jprod[RW +: AW];              // floor(rnd*rem / 2^RW) < rem
    wire [AW-1:0]     jsel  = shuf_en ? jr : {AW{1'b0}};
    wire [AW-1:0]     idx   = shuf_en ? lst[ib*D + jsel] : iseq[AW-1:0];
    wire [AW-1:0]     ilast = rem[ib] - 1'b1;
    wire              last  = (rem[ib] == 1);

    // ------------------------- core -------------------------
    wire          c_vo, c_sat;
    wire [N-1:0]  c_q;
    requantize_core #(.N(N), .ACCW(ACCW), .MW(MW), .SW(SW)) u_core (
        .clk(clk), .reset_n(reset_n), .valid_in(iact),
        .acc_in(ibuf[ib*D + idx]), .bias_in(bias_b[ib]), .m0_in(m0_b[ib]), .shift_in(sh_b[ib]),
        .valid_out(c_vo), .q_out(c_q), .sat_out(c_sat));

    // tag pipeline aligned with the core (valid_in -> valid_out = 3 edges)
    reg [AW-1:0] t_idx [0:2];
    reg          t_bk  [0:2];
    reg          t_lst [0:2];

    // ------------------------- reorder (INORDER = 1) -------------------------
    reg [N:0]    obuf [0:2*D-1];                // {sat, q}
    reg [CW-1:0] rcnt [0:1];                    // results received per bank
    reg [CW-1:0] orem [0:1];                    // results still to stream per bank
    reg [CW-1:0] olen [0:1];
    reg          ob;                            // bank being streamed
    wire [CW-1:0] opos = olen[ob] - orem[ob];

    assign busy = (fcnt != 0) || (rem[0] != 0) || (rem[1] != 0) || c_vo ||
                  t_lst[0] | t_lst[1] | t_lst[2] | (rcnt[0] != 0) | (rcnt[1] != 0) |
                  (orem[0] != 0) | (orem[1] != 0) | valid_in;

    integer i;
    always @(posedge clk) begin
        if (!reset_n) begin
            fb <= 1'b0; fcnt <= 0; ib <= 1'b0; iseq <= 0; ob <= 1'b0;
            rem[0] <= 0; rem[1] <= 0; nb[0] <= 0; nb[1] <= 0;
            rcnt[0] <= 0; rcnt[1] <= 0; orem[0] <= 0; orem[1] <= 0; olen[0] <= 0; olen[1] <= 0;
            for (i = 0; i < 3; i = i + 1) begin t_idx[i] <= 0; t_bk[i] <= 0; t_lst[i] <= 0; end
            valid_out <= 1'b0; q_out <= 0; sat_out <= 1'b0; idx_out <= 0; overflow <= 1'b0;
        end else begin
            // ---- issue: one Fisher-Yates step per cycle ----
            if (iact) begin
                lst[ib*D + jsel] <= lst[ib*D + ilast];
                rem[ib]          <= rem[ib] - 1'b1;
                iseq             <= last ? 0 : iseq + 1'b1;
                if (last) ib <= ~ib;
            end
            t_idx[0] <= idx;      t_bk[0] <= ib;      t_lst[0] <= iact & last;
            t_idx[1] <= t_idx[0]; t_bk[1] <= t_bk[0]; t_lst[1] <= t_lst[0];
            t_idx[2] <= t_idx[1]; t_bk[2] <= t_bk[1]; t_lst[2] <= t_lst[1];

            // ---- fill ----
            if (valid_in) begin
                if (rem[fb] != 0) overflow <= 1'b1;               // bank not issued yet
                ibuf[fb*D + fcnt] <= acc_in;
                if (fcnt == 0) begin
                    bias_b[fb] <= bias_in; m0_b[fb] <= m0_in; sh_b[fb] <= shift_in;
                end
            end
            if (fclose) begin
                rem[fb] <= fnext;  nb[fb] <= fnext;
                for (i = 0; i < D; i = i + 1) lst[fb*D + i] <= i;  // identity list
                fb   <= ~fb;
                fcnt <= 0;
            end else begin
                fcnt <= fnext;
            end

            // ---- results ----
            if (INORDER) begin
                if (c_vo) begin
                    if (orem[t_bk[2]] != 0) overflow <= 1'b1;         // result bank still streaming (added)
                    obuf[t_bk[2]*D + t_idx[2]] <= {c_sat, c_q};
                    if (t_lst[2]) begin
                        rcnt[t_bk[2]] <= 0;
                        orem[t_bk[2]] <= rcnt[t_bk[2]] + 1'b1;
                        olen[t_bk[2]] <= rcnt[t_bk[2]] + 1'b1;
                    end else
                        rcnt[t_bk[2]] <= rcnt[t_bk[2]] + 1'b1;
                end
                // stream the oldest complete bank in arrival order
                if (orem[ob] != 0) begin
                    valid_out <= 1'b1;
                    {sat_out, q_out} <= obuf[ob*D + opos];
                    idx_out   <= opos[AW-1:0];
                    orem[ob]  <= orem[ob] - 1'b1;
                    if (orem[ob] == 1) ob <= ~ob;
                end else
                    valid_out <= 1'b0;
            end else begin
                valid_out <= c_vo;
                q_out     <= c_q;
                sat_out   <= c_sat;
                idx_out   <= t_idx[2];
            end
        end
    end
endmodule

//=====================================================================
// shuf_rng -- xorshift64 pseudo-random generator, RW bits per step
// Good statistics, NOT cryptographically strong: an attacker who learns
// 64 consecutive output bits can predict the order. For silicon, swap in
// a cryptographic generator (e.g. Trivium) or a true RNG; the interface
// stays the same.
//=====================================================================
module shuf_rng #(
    parameter RW = 16,
    parameter [63:0] SEED = 64'h9E37_79B9_7F4A_7C15
)(
    input  wire          clk,
    input  wire          reset_n,
    input  wire          en,
    output wire [RW-1:0] rnd
);
    reg  [63:0] s;
    wire [63:0] s1 = s  ^ (s  << 13);
    wire [63:0] s2 = s1 ^ (s1 >> 7);
    wire [63:0] s3 = s2 ^ (s2 << 17);
    always @(posedge clk)
        if (!reset_n) s <= (SEED == 64'd0) ? 64'd1 : SEED;
        else if (en)  s <= s3;
    assign rnd = s[63 -: RW];
endmodule
