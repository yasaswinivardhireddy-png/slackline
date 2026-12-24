// Synchronous FIFO with an occupancy count and almost-full / almost-empty flags.
module sync_fifo #(
  parameter int         WIDTH  = 8,
  parameter logic [3:0] DEPTH  = 4'd8,
  parameter logic [3:0] AFULL  = 4'd6,
  parameter logic [3:0] AEMPTY = 4'd2
) (
  input  logic             clk,
  input  logic             rst_n,
  input  logic             push,
  input  logic [WIDTH-1:0] din,
  input  logic             pop,
  output logic [WIDTH-1:0] dout,
  output logic             full,
  output logic             empty,
  output logic             almost_full,
  output logic             almost_empty,
  output logic [3:0]       count,
  output logic             overflow
);
  logic [WIDTH-1:0] mem [0:7];
  logic [2:0]       wptr, rptr;
  logic             do_push, do_pop;

  assign full         = (count == DEPTH);
  assign empty        = (count == 4'd0);
  assign almost_full  = (count >= AFULL);
  assign almost_empty = (count <= AEMPTY);
  assign do_push      = push && !full;
  assign do_pop       = pop && !empty;
  assign dout         = empty ? '0 : mem[rptr];

  always_ff @(posedge clk) begin
    if (do_push) mem[wptr] <= din;
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      wptr     <= '0;
      rptr     <= '0;
      count    <= '0;
      overflow <= 1'b0;
    end else begin
      if (do_push) wptr <= wptr + 3'd1;
      if (do_pop)  rptr <= rptr + 3'd1;
      if (do_push && !do_pop)      count <= count + 4'd1;
      else if (!do_push && do_pop) count <= count - 4'd1;
      if (push && full) overflow <= 1'b1;
    end
  end
endmodule
