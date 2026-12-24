interface fifo_if (
  input logic clk
);
  logic       rst_n, push, pop, full, empty, almost_full, almost_empty, overflow;
  logic [7:0] din, dout;
  logic [3:0] count;
endinterface

module top;
  import uvm_pkg::*;
  import fifo_pkg::*;

  logic clk = 1'b0;
  always #5ns clk = ~clk;

  fifo_if vif (.clk);
  sync_fifo dut (
    .clk,
    .rst_n       (vif.rst_n),
    .push        (vif.push),
    .din         (vif.din),
    .pop         (vif.pop),
    .dout        (vif.dout),
    .full        (vif.full),
    .empty       (vif.empty),
    .almost_full (vif.almost_full),
    .almost_empty(vif.almost_empty),
    .count       (vif.count),
    .overflow    (vif.overflow)
  );

  initial begin
    vif.rst_n = 1'b0;
    repeat (3) @(negedge clk);
    vif.rst_n = 1'b1;
  end

  initial begin
    uvm_config_db#(virtual fifo_if)::set(null, "*", "vif", vif);
    run_test("fifo_test");
  end
endmodule
