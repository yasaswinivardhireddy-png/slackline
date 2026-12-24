// Credit-based link transmitter: a flit is sent only when the receiver has a free buffer.
module credit_tx #(
  parameter int CREDITS = 5
) (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       in_valid,
  input  logic [7:0] in_data,
  input  logic       in_last,
  output logic       in_ready,
  output logic       link_valid,
  output logic [7:0] link_data,
  output logic       link_parity,
  input  logic       credit_return,
  output logic [2:0] credits,
  output logic       in_packet,
  output logic       credit_error
);
  logic send;

  assign in_ready = (credits != 3'd0);
  assign send     = in_valid && in_ready;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      credits      <= CREDITS[2:0];
      credit_error <= 1'b0;
    end else begin
      if (send && !credit_return)
        credits <= credits - 3'd1;
      else if (!send && credit_return) begin
        if (credits == CREDITS[2:0]) credit_error <= 1'b1;
        else                         credits      <= credits + 3'd1;
      end
    end
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      link_valid  <= 1'b0;
      link_data   <= 8'd0;
      link_parity <= 1'b0;
      in_packet   <= 1'b0;
    end else begin
      link_valid <= send;
      if (send) begin
        link_data   <= in_data;
        link_parity <= ^{in_data, in_last};
        in_packet   <= !in_last;
      end
    end
  end
endmodule
