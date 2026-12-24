// Assertions for credit_tx.
module credit_tx_props (
  input logic clk, input logic rst_n, input logic in_valid, input logic [7:0] in_data, input logic in_last,
  input logic in_ready, input logic link_valid, input logic [7:0] link_data, input logic link_parity,
  input logic credit_return, input logic [2:0] credits, input logic in_packet, input logic credit_error
);
  logic       started = 1'b0, sent = 1'b0;
  logic [7:0] sent_data;
  logic       sent_last;
  logic [2:0] in_receiver;  // Flits that occupy a buffer of the receiver.
  logic       give_back;

  assign give_back = credit_return && in_receiver != 3'd0;
  always @(posedge clk) begin
    started <= 1'b1;
    sent    <= rst_n && in_valid && in_ready;
    if (in_valid && in_ready) begin
      sent_data <= in_data;
      sent_last <= in_last;
    end
    if (!rst_n) in_receiver <= 3'd0;
    else        in_receiver <= in_receiver + {2'd0, in_valid && in_ready} - {2'd0, give_back || (credit_return && in_valid && in_ready && in_receiver == 3'd0)};
  end

  always_comb if (started) begin
    no_overrun:   assert (in_receiver <= 3'd5);
    conservation: assert (credits + in_receiver == 3'd5);
    valid_after_send: assert (link_valid == sent);
    if (sent) begin
      data_is_sent:   assert (link_data == sent_data);
      parity_is_even: assert ((^{link_data, sent_last, link_parity}) == 1'b0);
      packet_state:   assert (in_packet == !sent_last);
    end
  end
endmodule
