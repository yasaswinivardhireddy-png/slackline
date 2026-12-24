// Round-robin pick: one-hot grant of the first request at or above the pointer, wrapping around.
module rr_pick16 (
  input  logic [15:0] req,
  input  logic [3:0]  pointer,
  output logic [15:0] grant
);
  logic [15:0] rotated, first;

  assign rotated = (req >> pointer) | (req << (5'd16 - {1'b0, pointer}));

  always_comb begin
    first = 16'd0;
    for (int i = 15; i >= 0; i--) begin
      if (rotated[i]) first = 16'd1 << i;
    end
  end

  assign grant = (first << pointer) | (first >> (5'd16 - {1'b0, pointer}));
endmodule
