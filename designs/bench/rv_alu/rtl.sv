// Integer ALU for a 32-bit RISC-V core, with branch comparison outputs.
module rv_alu (
  input  logic [3:0]  op,
  input  logic [31:0] a,
  input  logic [31:0] b,
  output logic [31:0] y,
  output logic        eq,
  output logic        lt,
  output logic        ltu,
  output logic        illegal
);
  localparam logic [3:0] ADD = 4'd0, SUB  = 4'd1, SLL = 4'd2, SLT = 4'd3, SLTU = 4'd4,
                         XOR = 4'd5, SRL  = 4'd6, SRA = 4'd7, OR  = 4'd8, AND  = 4'd9,
                         LUI = 4'd10, MIN = 4'd11, MAX = 4'd12;

  logic [4:0] shamt;

  assign shamt = b[4:0];
  assign eq    = (a == b);
  assign lt    = ($signed(a) < $signed(b));
  assign ltu   = (a < b);

  always_comb begin
    illegal = 1'b0;
    case (op)
      ADD:  y = a + b;
      SUB:  y = a - b;
      SLL:  y = a << shamt;
      SLT:  y = {31'd0, lt};
      SLTU: y = {31'd0, ltu};
      XOR:  y = a ^ b;
      SRL:  y = a >> shamt;
      SRA:  y = $signed(a) >>> shamt;
      OR:   y = a | b;
      AND:  y = a & b;
      LUI:  y = {b[19:0], 12'd0};
      MIN:  y = lt ? a : b;
      MAX:  y = lt ? b : a;
      default: begin
        y       = 32'd0;
        illegal = 1'b1;
      end
    endcase
  end
endmodule
