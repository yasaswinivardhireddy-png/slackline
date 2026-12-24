// UART transmitter: one start bit, eight data bits (LSB first), optional even parity, one stop bit.
module uart_tx #(
  parameter logic [1:0] LAST_TICK = 2'd3
) (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       start,
  input  logic [7:0] data,
  input  logic       parity_en,
  output logic       tx,
  output logic       busy,
  output logic       done
);
  typedef enum logic [2:0] {IDLE, START, DATA, PARITY, STOP} state_t;

  state_t     state;
  logic [7:0] shift;
  logic [2:0] bit_cnt;
  logic [1:0] baud_cnt;
  logic       parity, use_parity;
  logic       tick;

  assign tick = (baud_cnt == LAST_TICK);
  assign busy = (state != IDLE);

  always_comb begin
    case (state)
      START:   tx = 1'b0;
      DATA:    tx = shift[0];
      PARITY:  tx = parity;
      default: tx = 1'b1;
    endcase
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      state      <= IDLE;
      shift      <= 8'd0;
      bit_cnt    <= 3'd0;
      baud_cnt   <= 2'd0;
      parity     <= 1'b0;
      use_parity <= 1'b0;
      done       <= 1'b0;
    end else begin
      done <= 1'b0;
      if (state == IDLE) begin
        baud_cnt <= 2'd0;
        if (start) begin
          state      <= START;
          shift      <= data;
          parity     <= ^data;
          use_parity <= parity_en;
        end
      end else begin
        baud_cnt <= tick ? 2'd0 : baud_cnt + 2'd1;
        if (tick) begin
          case (state)
            START: begin
              state   <= DATA;
              bit_cnt <= 3'd0;
            end
            DATA: begin
              shift   <= {1'b0, shift[7:1]};
              bit_cnt <= bit_cnt + 3'd1;
              if (bit_cnt == 3'd7) begin
                if (use_parity) state <= PARITY;
                else            state <= STOP;
              end
            end
            PARITY: state <= STOP;
            default: begin
              state <= IDLE;
              done  <= 1'b1;
            end
          endcase
        end
      end
    end
  end
endmodule
