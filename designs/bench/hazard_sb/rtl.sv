// Register scoreboard of an in-order core: stalls issue on data hazards and tracks in-flight writes.
module hazard_sb (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       issue_valid,
  input  logic [2:0] rs1,
  input  logic [2:0] rs2,
  input  logic       uses_rs2,
  input  logic [2:0] rd,
  input  logic       writes_rd,
  output logic       stall,
  output logic       issue_fire,
  input  logic       wb_valid,
  input  logic [2:0] wb_rd,
  input  logic       flush,
  output logic [7:0] busy,
  output logic [2:0] inflight,
  output logic       idle
);
  logic [7:0] wb_mask, set_mask, busy_now;
  logic       raw1, raw2, waw, room, set_en, clr_en;

  assign wb_mask  = wb_valid ? (8'd1 << wb_rd) : 8'd0;
  assign busy_now = busy & ~wb_mask;

  assign raw1  = busy_now[rs1];
  assign raw2  = uses_rs2 && busy_now[rs2];
  assign waw   = writes_rd && busy_now[rd];
  assign room  = (inflight != 3'd4) || clr_en;
  assign stall = issue_valid && (raw1 || raw2 || waw || !room);

  assign issue_fire = issue_valid && !stall && !flush;
  assign set_en     = issue_fire && writes_rd && (rd != 3'd0);
  assign clr_en     = wb_valid && busy[wb_rd];
  assign set_mask   = set_en ? (8'd1 << rd) : 8'd0;
  assign idle       = (busy == 8'd0);

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      busy     <= 8'd0;
      inflight <= 3'd0;
    end else if (flush) begin
      busy     <= 8'd0;
      inflight <= 3'd0;
    end else begin
      busy <= busy_now | set_mask;
      if (set_en && !clr_en)      inflight <= inflight + 3'd1;
      else if (!set_en && clr_en) inflight <= inflight - 3'd1;
    end
  end
endmodule
