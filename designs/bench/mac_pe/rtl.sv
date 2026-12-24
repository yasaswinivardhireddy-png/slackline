// Weight-stationary processing element of a systolic array: psum_out = saturate(psum_in + a_in * weight).
module mac_pe (
  input  logic               clk,
  input  logic               rst_n,
  input  logic               load_w,
  input  logic signed [7:0]  w_in,
  input  logic               valid_in,
  input  logic signed [7:0]  a_in,
  input  logic signed [17:0] psum_in,
  output logic               valid_out,
  output logic signed [7:0]  a_out,
  output logic signed [17:0] psum_out,
  output logic               saturated
);
  localparam logic signed [18:0] MAX = 19'sd131071;
  localparam logic signed [18:0] MIN = -19'sd131072;

  logic signed [7:0]  weight;
  logic signed [15:0] prod_q;
  logic signed [17:0] psum_q;
  logic               valid_q;
  logic signed [18:0] sum;

  always_ff @(posedge clk) begin
    if (!rst_n)      weight <= 8'sd0;
    else if (load_w) weight <= w_in;
  end

  // Stage 1: multiply, and forward the activation to the next column.
  always_ff @(posedge clk) begin
    if (!rst_n) begin
      valid_q <= 1'b0;
      prod_q  <= 16'sd0;
      psum_q  <= 18'sd0;
      a_out   <= 8'sd0;
    end else begin
      valid_q <= valid_in;
      if (valid_in) begin
        prod_q <= a_in * weight;
        psum_q <= psum_in;
        a_out  <= a_in;
      end
    end
  end

  // Stage 2: add and saturate.
  assign sum = {psum_q[17], psum_q} + {{3{prod_q[15]}}, prod_q};

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      valid_out <= 1'b0;
      psum_out  <= 18'sd0;
      saturated <= 1'b0;
    end else begin
      valid_out <= valid_q;
      if (valid_q) begin
        saturated <= (sum > MAX) || (sum < MIN);
        if (sum > MAX)      psum_out <= MAX[17:0];
        else if (sum < MIN) psum_out <= MIN[17:0];
        else                psum_out <= sum[17:0];
      end
    end
  end
endmodule
