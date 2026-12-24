// Sum of absolute differences of four pixel pairs (motion estimation).
module sad4 (
  input  logic [31:0] p,
  input  logic [31:0] q,
  output logic [9:0]  sad
);
  logic [7:0] d0, d1, d2, d3;

  assign d0 = (p[7:0]   > q[7:0])   ? (p[7:0]   - q[7:0])   : (q[7:0]   - p[7:0]);
  assign d1 = (p[15:8]  > q[15:8])  ? (p[15:8]  - q[15:8])  : (q[15:8]  - p[15:8]);
  assign d2 = (p[23:16] > q[23:16]) ? (p[23:16] - q[23:16]) : (q[23:16] - p[23:16]);
  assign d3 = (p[31:24] > q[31:24]) ? (p[31:24] - q[31:24]) : (q[31:24] - p[31:24]);
  assign sad = {2'd0, d0} + {2'd0, d1} + {2'd0, d2} + {2'd0, d3};
endmodule
