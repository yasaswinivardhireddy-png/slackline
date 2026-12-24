// Number of ones in a 32-bit word.
module popcount32 (
  input  logic [31:0] a,
  output logic [5:0]  count
);
  always_comb begin
    count = 6'd0;
    for (int i = 0; i < 32; i++) begin
      count = count + {5'd0, a[i]};
    end
  end
endmodule
