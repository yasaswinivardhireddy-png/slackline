// Requantization of an accumulator to int8: rounding right shift, then saturation (neural network output stage).
module requant8 (
  input  logic signed [23:0] acc,
  input  logic        [3:0]  shift,
  output logic signed [7:0]  q
);
  logic signed [24:0] bias, biased, shifted;

  assign bias    = (shift == 4'd0) ? 25'sd0 : (25'sd1 <<< (shift - 4'd1));
  assign biased  = {acc[23], acc} + bias;
  assign shifted = biased >>> shift;

  always_comb begin
    if (shifted > 25'sd127)       q = 8'sd127;
    else if (shifted < -25'sd128) q = -8'sd128;
    else                          q = shifted[7:0];
  end
endmodule
