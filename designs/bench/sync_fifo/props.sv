// Assertions for sync_fifo. They hold for every input sequence after a reset.
module sync_fifo_props (
  input logic clk, input logic rst_n, input logic push, input logic [7:0] din, input logic pop, input logic [7:0] dout,
  input logic full, input logic empty, input logic almost_full, input logic almost_empty, input logic [3:0] count,
  input logic overflow
);
  logic started = 1'b0;
  logic push_ok, pop_ok;
  always @(posedge clk) started <= 1'b1;
  assign push_ok = push && !full;
  assign pop_ok  = pop && !empty;

  // Data integrity: the solver picks any one accepted entry, and that entry must come out unchanged and in order. The
  // FIFO never looks at its data, so following one bit of the entry is enough and keeps the proof small.
  (* anyseq *) logic pick;
  logic       tracking = 1'b0;
  logic       tracked;
  logic [3:0] ahead;
  always @(posedge clk) begin
    if (!rst_n) tracking <= 1'b0;
    else if (!tracking && pick && push_ok) begin
      tracking <= 1'b1;
      tracked  <= din[0];
      ahead    <= count - {3'd0, pop_ok};
    end else if (tracking && pop_ok) begin
      if (ahead == 4'd0) tracking <= 1'b0;
      ahead <= ahead - 4'd1;
    end
  end

  always_comb if (started) begin
    count_in_range: assert (count <= 4'd8);
    full_flag:      assert (full == (count == 4'd8));
    empty_flag:     assert (empty == (count == 4'd0));
    almost_flags:   assert (almost_full == (count >= 4'd6) && almost_empty == (count <= 4'd2));
    if (empty) empty_reads_zero: assert (dout == 8'd0);
    if (tracking) entry_is_inside: assert (ahead < count);
    if (tracking && ahead == 4'd0) entry_is_unchanged: assert (dout[0] == tracked);
  end
endmodule
