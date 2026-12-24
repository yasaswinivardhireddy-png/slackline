// Integer unit with add, subtract, signed and unsigned comparison and equality.
module addsub_cmp (
  input  logic [31:0] a,
  input  logic [31:0] b,
  input  logic [2:0]  op,
  output logic [31:0] y
);
  logic [31:0] sum, difference;
  logic        less_signed, less_unsigned, equal;

  assign sum           = a + b;
  assign difference    = a - b;
  assign less_signed   = ($signed(a) < $signed(b));
  assign less_unsigned = (a < b);
  assign equal         = (a == b);

  always_comb begin
    case (op)
      3'd0:    y = sum;
      3'd1:    y = difference;
      3'd2:    y = {31'd0, less_signed};
      3'd3:    y = {31'd0, less_unsigned};
      3'd4:    y = {31'd0, equal};
      default: y = 32'd0;
    endcase
  end
endmodule
