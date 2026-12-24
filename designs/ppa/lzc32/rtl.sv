// Leading-zero counter: number of zeros above the highest one, 32 for an all-zero word.
module lzc32 (
  input  logic [31:0] a,
  output logic [5:0]  count
);
  always_comb begin
    count = 6'd32;
    for (int i = 0; i < 32; i++) begin
      if (a[i]) count = 6'd31 - i[5:0];
    end
  end
endmodule
