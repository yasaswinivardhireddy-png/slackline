// Assertions for rr_arbiter.
module rr_arbiter_props (
  input logic clk, input logic rst_n, input logic [3:0] req, input logic lock, input logic [3:0] gnt, input logic gnt_valid,
  input logic [1:0] gnt_id
);
  logic       started = 1'b0, was_reset = 1'b1;
  logic [3:0] last_req;
  logic       held;
  logic [2:0] passed_over [0:3];

  always @(posedge clk) begin
    started   <= 1'b1;
    was_reset <= !rst_n;
    last_req  <= req;
    held      <= gnt_valid && lock && req[gnt_id];
  end

  // Fairness: a requester that keeps asking is passed over by at most three other grants.
  always @(posedge clk) begin
    for (int i = 0; i < 4; i++) begin
      if (!rst_n || !req[i] || (gnt_valid && gnt_id == i[1:0])) passed_over[i] <= 3'd0;
      else if (gnt_valid && !held && !was_reset && passed_over[i] != 3'd7) passed_over[i] <= passed_over[i] + 3'd1;
    end
  end

  always_comb if (started) begin
    one_hot:      assert ((gnt & (gnt - 4'd1)) == 4'd0);
    valid_is_any: assert (gnt_valid == (gnt != 4'd0));
    if (gnt_valid) id_matches: assert (gnt == (4'd1 << gnt_id));
    if (gnt_valid && !was_reset) only_requesters: assert (last_req[gnt_id]);
    for (int i = 0; i < 4; i++) fair: assert (passed_over[i] <= 3'd3);
  end
endmodule
