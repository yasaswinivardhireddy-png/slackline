// Assertions for dma_ctrl: memory handshake rules and byte accounting.
module dma_ctrl_props (
  input logic clk, input logic rst_n, input logic start, input logic [7:0] src, input logic [7:0] dst, input logic [3:0] len,
  input logic cancel, input logic mem_req, input logic mem_we, input logic [7:0] mem_addr, input logic [7:0] mem_wdata,
  input logic mem_gnt, input logic mem_rvalid, input logic [7:0] mem_rdata, input logic busy, input logic done,
  input logic [3:0] remaining
);
  logic       started = 1'b0, waits = 1'b0, was_busy = 1'b0, was_start = 1'b0;
  logic       old_we;
  logic [7:0] old_addr, old_wdata, src_q, dst_q;
  logic [3:0] len_q, writes;

  always @(posedge clk) begin
    started   <= 1'b1;
    waits     <= rst_n && mem_req && !mem_gnt;
    was_busy  <= rst_n && busy;
    was_start <= rst_n && start && !busy;
    old_we    <= mem_we;
    old_addr  <= mem_addr;
    old_wdata <= mem_wdata;
    if (!rst_n) writes <= 4'd0;
    else if (start && !busy) begin
      src_q  <= src;
      dst_q  <= dst;
      len_q  <= len;
      writes <= 4'd0;
    end else if (mem_req && mem_we && mem_gnt) writes <= writes + 4'd1;
    if (!rst_n) len_q <= 4'd0;
  end

  always_comb if (started) begin
    if (waits) request_is_stable: assert (mem_req && mem_we == old_we && mem_addr == old_addr && mem_wdata == old_wdata);
    write_is_request: assert (!mem_we || mem_req);
    done_is_idle:     assert (!done || !busy);
    done_has_cause:   assert (!done || was_busy || was_start);
    bytes_add_up:     assert (writes + remaining == len_q);
    if (mem_req && !mem_we) reads_in_order:  assert (mem_addr == src_q + {4'd0, writes});
    if (mem_req && mem_we)  writes_in_order: assert (mem_addr == dst_q + {4'd0, writes});
  end
endmodule
