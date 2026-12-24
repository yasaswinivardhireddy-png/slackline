// Assertions for mac_pe.
module mac_pe_props (
  input logic clk, input logic rst_n, input logic load_w, input logic signed [7:0] w_in, input logic valid_in,
  input logic signed [7:0] a_in, input logic signed [17:0] psum_in, input logic valid_out, input logic signed [7:0] a_out,
  input logic signed [17:0] psum_out, input logic saturated
);
  logic              started = 1'b0, v1 = 1'b0, v2 = 1'b0;
  logic signed [7:0] a1;

  always @(posedge clk) begin
    started <= 1'b1;
    v1      <= rst_n && valid_in;
    v2      <= rst_n && v1;
    a1      <= a_in;
  end

  always_comb if (started) begin
    latency_is_two: assert (valid_out == v2);
    if (v1) forwards_activation: assert (a_out == a1);
    if (valid_out && saturated) clamps_to_a_limit: assert (psum_out == 18'sd131071 || psum_out == -18'sd131072);
  end
endmodule
