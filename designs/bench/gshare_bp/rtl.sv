// Gshare branch predictor: 16 two-bit counters indexed by PC xor global history.
module gshare_bp (
  input  logic       clk,
  input  logic       rst_n,
  input  logic [5:0] pc,
  output logic       pred_taken,
  output logic [3:0] pred_index,
  input  logic       upd_valid,
  input  logic [3:0] upd_index,
  input  logic       upd_taken,
  input  logic       upd_mispredict,
  output logic [3:0] ghr,
  output logic [7:0] miss_count
);
  logic [1:0] bht [0:15];
  logic [1:0] cur;

  assign pred_index = pc[5:2] ^ ghr;
  assign pred_taken = bht[pred_index][1];
  assign cur        = bht[upd_index];

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      for (int i = 0; i < 16; i++) bht[i] <= 2'b01;
      ghr        <= 4'd0;
      miss_count <= 8'd0;
    end else if (upd_valid) begin
      if (upd_taken && cur != 2'b11)       bht[upd_index] <= cur + 2'b01;
      else if (!upd_taken && cur != 2'b00) bht[upd_index] <= cur - 2'b01;
      ghr <= {ghr[2:0], upd_taken};
      if (upd_mispredict && miss_count != 8'hFF) miss_count <= miss_count + 8'd1;
    end
  end
endmodule
