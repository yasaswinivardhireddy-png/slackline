// Assertions for uart_tx: the frame is checked by an independent receiver that counts cycles.
module uart_tx_props (
  input logic clk, input logic rst_n, input logic start, input logic [7:0] data, input logic parity_en, input logic tx,
  input logic busy, input logic done
);
  logic       started = 1'b0, active = 1'b0, with_parity, ended = 1'b0;
  logic [7:0] byte_sent;
  logic [5:0] cycle;
  logic [3:0] slot;
  logic [3:0] last_slot;

  assign slot      = cycle[5:2];
  assign last_slot = with_parity ? 4'd10 : 4'd9;
  always @(posedge clk) begin
    started <= 1'b1;
    ended   <= 1'b0;
    if (!rst_n) active <= 1'b0;
    else if (!active) begin
      active      <= start;
      byte_sent   <= data;
      with_parity <= parity_en;
      cycle       <= 6'd0;
    end else begin
      cycle <= cycle + 6'd1;
      if (slot == last_slot && cycle[1:0] == 2'd3) begin
        active <= 1'b0;
        ended  <= 1'b1;
      end
    end
  end

  always_comb if (started) begin
    busy_during_frame: assert (busy == active);
    done_after_frame:  assert (done == ended);
    if (!active) line_idles_high: assert (tx);
    if (active && slot == 4'd0) start_bit: assert (!tx);
    if (active && slot >= 4'd1 && slot <= 4'd8) data_bits: assert (tx == byte_sent[3'(slot - 4'd1)]);
    if (active && slot == 4'd9 && with_parity) parity_bit: assert (tx == ^byte_sent);
    if (active && slot == last_slot) stop_bit: assert (tx);
  end
endmodule
