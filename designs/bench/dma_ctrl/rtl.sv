// Single-channel DMA controller: copies len bytes from src to dst, one read and one write at a time.
module dma_ctrl (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       start,
  input  logic [7:0] src,
  input  logic [7:0] dst,
  input  logic [3:0] len,
  input  logic       cancel,
  output logic       mem_req,
  output logic       mem_we,
  output logic [7:0] mem_addr,
  output logic [7:0] mem_wdata,
  input  logic       mem_gnt,
  input  logic       mem_rvalid,
  input  logic [7:0] mem_rdata,
  output logic       busy,
  output logic       done,
  output logic [3:0] remaining
);
  typedef enum logic [1:0] {IDLE, READ, WAIT, WRITE} state_t;

  state_t     state;
  logic [7:0] src_q, dst_q, buf_q;
  logic       cancel_q;

  assign busy      = (state != IDLE);
  assign mem_req   = (state == READ) || (state == WRITE);
  assign mem_we    = (state == WRITE);
  assign mem_addr  = (state == WRITE) ? dst_q : (state == READ) ? src_q : 8'd0;
  assign mem_wdata = (state == WRITE) ? buf_q : 8'd0;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      state     <= IDLE;
      src_q     <= 8'd0;
      dst_q     <= 8'd0;
      buf_q     <= 8'd0;
      remaining <= 4'd0;
      cancel_q   <= 1'b0;
      done      <= 1'b0;
    end else begin
      done <= 1'b0;
      if (cancel && busy) cancel_q <= 1'b1;
      case (state)
        IDLE: begin
          cancel_q <= 1'b0;
          if (start) begin
            src_q     <= src;
            dst_q     <= dst;
            remaining <= len;
            if (len == 4'd0) done  <= 1'b1;
            else             state <= READ;
          end
        end
        READ: if (mem_gnt) state <= WAIT;
        WAIT: if (mem_rvalid) begin
          buf_q <= mem_rdata;
          state <= WRITE;
        end
        WRITE: if (mem_gnt) begin
          src_q     <= src_q + 8'd1;
          dst_q     <= dst_q + 8'd1;
          remaining <= remaining - 4'd1;
          if (remaining == 4'd1 || cancel_q || cancel) begin
            state <= IDLE;
            done  <= 1'b1;
          end else begin
            state <= READ;
          end
        end
      endcase
    end
  end
endmodule
