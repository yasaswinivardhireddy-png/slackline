// Four-way round-robin arbiter with registered grants and a lock that lets the winner keep the grant.
module rr_arbiter (
  input  logic       clk,
  input  logic       rst_n,
  input  logic [3:0] req,
  input  logic       lock,
  output logic [3:0] gnt,
  output logic       gnt_valid,
  output logic [1:0] gnt_id
);
  logic [1:0] pick;
  logic [1:0] idx;
  logic       any;
  logic       hold;

  assign hold = gnt_valid && lock && req[gnt_id];

  always_comb begin
    pick = gnt_id;
    any  = 1'b0;
    idx  = gnt_id;
    for (int i = 4; i > 0; i--) begin
      idx = gnt_id + i[1:0];
      if (req[idx]) begin
        pick = idx;
        any  = 1'b1;
      end
    end
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      gnt       <= 4'b0000;
      gnt_valid <= 1'b0;
      gnt_id    <= 2'd3;
    end else if (!hold) begin
      gnt_valid <= any;
      gnt       <= any ? (4'b0001 << pick) : 4'b0000;
      if (any) gnt_id <= pick;
    end
  end
endmodule
