//=====================================================================
// requantize.sv -- drop-in shuffled requantizer
//
// Same module name, parameters (N, ACCW, MW, SW) and ports as the original
// `requantize`, so flexnn_top (top.sv) and every other module that
// instantiates it compile and behave unchanged.
//
//   original datapath      -> requantize_core      (requantization_block.sv)
//   shuffling engine       -> requantize_shuffled  (requantize_shuffled.sv)
//   random bits            -> shuf_rng             (requantize_shuffled.sv)
//
// Behavioural contract (see README):
//   * same q_out / sat_out / valid_out sequence as the original, in the
//     same order, one value per cycle (INORDER = 1, required by maxpool);
//   * latency is data-independent but longer; it depends only on the burst
//     length L (values per column per tile): first result after
//     2*L+5 cycles for L < D and 2*D+4 for L >= D (original: 3). L = 4,
//     D = 8: 13 cycles. Results then leave back-to-back, one per cycle;
//   * bias_in / m0_in / shift_in are sampled with the FIRST value of each
//     batch (reference behaviour) and must stay stable for that cycle;
//     in flexnn_top they are static per layer.
//
// Extra parameters (defaults need no change at the instantiation):
//   D          batch size, power of two >= 2 (8 = reference value)
//   RW         random bits per Fisher-Yates step
//   SHUFFLE_EN 1 = random order, 0 = identity order (same hardware/latency;
//              control experiment)
//   AUTO_FLUSH 1 = a gap in valid_in closes a partial batch (needed because
//              a tile delivers WAVES values per column, not a multiple of D)
//   SEED       xorshift64 seed. NOTE: every instance with the same SEED draws
//              the same permutation sequence; see README "Open items".
//
// Stream contract (verified in sim, see README): values of one tile arrive
// contiguously; bursts are separated by >= 2*D idle cycles (10 observed
// minimum for D = 8; flexnn_top has > 100); bias/m0/shift/act_* stay
// static until `done`.
//=====================================================================
module requantize #(
    parameter N    = 8,
    parameter ACCW = 32,
    parameter MW   = 32,
    parameter SW   = 6,
    parameter D          = 8,
    parameter RW         = 16,
    parameter SHUFFLE_EN = 1,
    parameter AUTO_FLUSH = 1,
    parameter [63:0] SEED = 64'h9E37_79B9_7F4A_7C15
)(
    input wire                   clk,
    input wire                   reset_n,
    input wire                   valid_in,
    input wire signed [ACCW-1:0] acc_in,
    input wire signed [ACCW-1:0] bias_in,
    input wire signed [MW-1:0]   m0_in,
    input wire        [SW-1:0]   shift_in,
    output wire                  valid_out,
    output wire       [N-1:0]    q_out,
    output wire                  sat_out
);
    // elaboration-time parameter check
    generate
        if (D < 2 || (D & (D - 1)) != 0) begin : g_bad_d
            initial $error("requantize: D (%0d) must be a power of two >= 2", D);
        end
    endgenerate

    localparam AW = $clog2(D);

    wire [RW-1:0] rnd;
    wire          busy;
    wire          overflow;      // sim aid: fill-before-issue rule violated
    wire [AW-1:0] idx_unused;    // slot index, only meaningful for INORDER = 0

    // The generator only steps while the shuffler is busy; `busy` depends on
    // arrival timing only, never on data values.
    shuf_rng #(.RW(RW), .SEED(SEED)) u_rng (
        .clk(clk), .reset_n(reset_n), .en(busy | valid_in), .rnd(rnd));

    requantize_shuffled #(
        .N(N), .ACCW(ACCW), .MW(MW), .SW(SW),
        .D(D), .RW(RW), .INORDER(1), .AUTO_FLUSH(AUTO_FLUSH)
    ) u_shuf (
        .clk(clk), .reset_n(reset_n),
        .valid_in(valid_in), .acc_in(acc_in),
        .bias_in(bias_in), .m0_in(m0_in), .shift_in(shift_in),
        .flush_in(1'b0), .shuf_en(SHUFFLE_EN != 0), .rnd_in(rnd),
        .valid_out(valid_out), .q_out(q_out), .sat_out(sat_out),
        .idx_out(idx_unused), .busy(busy), .overflow(overflow));
endmodule
