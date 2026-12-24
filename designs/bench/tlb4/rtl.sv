// Fully associative four-entry TLB with tree pseudo-LRU replacement.
module tlb4 (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       lookup,
  input  logic [7:0] vpn,
  output logic       hit,
  output logic [7:0] ppn,
  output logic       fault,
  input  logic       fill,
  input  logic [7:0] fill_vpn,
  input  logic [7:0] fill_ppn,
  input  logic       fill_writable,
  input  logic       is_write,
  input  logic       flush
);
  logic [3:0] valid;
  logic [3:0] writable;
  logic [7:0] tag  [0:3];
  logic [7:0] data [0:3];
  logic [2:0] plru;       // bit 0: upper pair is older, bits 1 and 2: older entry inside the lower and upper pair
  logic [3:0] match;
  logic [1:0] hit_way, victim;

  always_comb begin
    match   = 4'b0000;
    hit_way = 2'd0;
    for (int i = 0; i < 4; i++) begin
      match[i] = valid[i] && (tag[i] == vpn);
      if (match[i]) hit_way = i[1:0];
    end
  end

  assign hit   = lookup && (match != 4'b0000);
  assign ppn   = hit ? data[hit_way] : 8'd0;
  assign fault = hit && is_write && !writable[hit_way];

  always_comb begin
    if (!valid[0])      victim = 2'd0;
    else if (!valid[1]) victim = 2'd1;
    else if (!valid[2]) victim = 2'd2;
    else if (!valid[3]) victim = 2'd3;
    else if (!plru[0])  victim = {1'b0, plru[1]};
    else                victim = {1'b1, plru[2]};
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      valid    <= 4'b0000;
      writable <= 4'b0000;
      plru     <= 3'b000;
      for (int i = 0; i < 4; i++) begin
        tag[i]  <= 8'd0;
        data[i] <= 8'd0;
      end
    end else if (flush) begin
      valid <= 4'b0000;
      plru  <= 3'b000;
    end else if (fill) begin
      valid[victim]    <= 1'b1;
      writable[victim] <= fill_writable;
      tag[victim]      <= fill_vpn;
      data[victim]     <= fill_ppn;
      plru[0]          <= !victim[1];
      if (victim[1]) plru[2] <= !victim[0];
      else           plru[1] <= !victim[0];
    end else if (hit) begin
      plru[0] <= !hit_way[1];
      if (hit_way[1]) plru[2] <= !hit_way[0];
      else            plru[1] <= !hit_way[0];
    end
  end
endmodule
