// AXI4-Lite protocol assertions for axil_regs.
module axil_regs_props (
  input logic clk, input logic rst_n, input logic awvalid, input logic awready, input logic [3:0] awaddr, input logic wvalid,
  input logic wready, input logic [31:0] wdata, input logic [3:0] wstrb, input logic bvalid, input logic bready,
  input logic [1:0] bresp, input logic arvalid, input logic arready, input logic [3:0] araddr, input logic rvalid,
  input logic rready, input logic [31:0] rdata, input logic [1:0] rresp, input logic [7:0] status, input logic start
);
  logic        started = 1'b0, b_waits = 1'b0, r_waits = 1'b0, wrote = 1'b0, read = 1'b0, start_write = 1'b0;
  logic [1:0]  old_bresp, old_rresp;
  logic [31:0] old_rdata;

  always @(posedge clk) begin
    started     <= 1'b1;
    b_waits     <= rst_n && bvalid && !bready;
    r_waits     <= rst_n && rvalid && !rready;
    wrote       <= rst_n && awvalid && awready;
    read        <= rst_n && arvalid && arready;
    start_write <= rst_n && awvalid && awready && awaddr[3:2] == 2'd0 && wstrb[0] && wdata[0];
    old_bresp   <= bresp;
    old_rresp   <= rresp;
    old_rdata   <= rdata;
  end

  always_comb if (started) begin
    accepted_together: assert (awready == wready);
    ready_needs_valid: assert ((!awready || (awvalid && wvalid)) && (!arready || arvalid));
    every_write_answered: assert (!wrote || bvalid);
    every_read_answered:  assert (!read || rvalid);
    no_spurious_response: assert (!bvalid || wrote || b_waits);
    no_spurious_data:     assert (!rvalid || read || r_waits);
    if (b_waits) response_is_stable: assert (bvalid && bresp == old_bresp);
    if (r_waits) data_is_stable:     assert (rvalid && rdata == old_rdata && rresp == old_rresp);
    start_is_a_pulse: assert (start == start_write);
  end
endmodule
