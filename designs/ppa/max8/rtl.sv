// Maximum of eight unsigned bytes and the index of its first occurrence (max pooling).
module max8 (
  input  logic [63:0] values,
  output logic [7:0]  max_value,
  output logic [2:0]  max_index
);
  always_comb begin
    max_value = values[7:0];
    max_index = 3'd0;
    for (int i = 1; i < 8; i++) begin
      if (values[8*i +: 8] > max_value) begin
        max_value = values[8*i +: 8];
        max_index = i[2:0];
      end
    end
  end
endmodule
