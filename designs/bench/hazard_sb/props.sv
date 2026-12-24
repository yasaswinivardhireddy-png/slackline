// Assertions for hazard_sb.
module hazard_sb_props (
  input logic clk, input logic rst_n, input logic issue_valid, input logic [2:0] rs1, input logic [2:0] rs2,
  input logic uses_rs2, input logic [2:0] rd, input logic writes_rd, input logic stall, input logic issue_fire,
  input logic wb_valid, input logic [2:0] wb_rd, input logic flush, input logic [7:0] busy, input logic [2:0] inflight,
  input logic idle
);
  logic       started = 1'b0;
  logic [3:0] ones;
  logic [7:0] free_now;
  always @(posedge clk) started <= 1'b1;

  assign free_now = ~busy | (wb_valid ? (8'd1 << wb_rd) : 8'd0);
  always_comb begin
    ones = 4'd0;
    for (int i = 0; i < 8; i++) ones = ones + {3'd0, busy[i]};
  end

  always_comb if (started) begin
    zero_is_never_busy: assert (!busy[0]);
    count_matches:      assert ({1'b0, inflight} == ones);
    at_most_four:       assert (inflight <= 3'd4);
    idle_flag:          assert (idle == (busy == 8'd0));
    fire_or_wait:       assert (issue_fire == (issue_valid && !stall && !flush));
    if (issue_fire) begin
      sources_are_free:     assert (free_now[rs1] && (!uses_rs2 || free_now[rs2]));
      destination_is_free:  assert (!writes_rd || free_now[rd]);
    end
  end
endmodule
