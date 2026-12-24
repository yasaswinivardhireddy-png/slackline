// AXI4-Lite slave with four 32-bit registers: CTRL, STATUS (read only), SCRATCH and COUNT.
module axil_regs (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        awvalid,
  output logic        awready,
  input  logic [3:0]  awaddr,
  input  logic        wvalid,
  output logic        wready,
  input  logic [31:0] wdata,
  input  logic [3:0]  wstrb,
  output logic        bvalid,
  input  logic        bready,
  output logic [1:0]  bresp,
  input  logic        arvalid,
  output logic        arready,
  input  logic [3:0]  araddr,
  output logic        rvalid,
  input  logic        rready,
  output logic [31:0] rdata,
  output logic [1:0]  rresp,
  input  logic [7:0]  status,
  output logic        start
);
  localparam logic [1:0] OKAY = 2'b00, SLVERR = 2'b10;

  logic [31:0] ctrl, scratch, count;
  logic        wr_en, rd_en;

  assign wr_en   = awvalid && wvalid && (!bvalid || bready);
  assign awready = wr_en;
  assign wready  = wr_en;
  assign rd_en   = arvalid && (!rvalid || rready);
  assign arready = rd_en;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      ctrl    <= 32'd0;
      scratch <= 32'd0;
      count   <= 32'd0;
      bvalid  <= 1'b0;
      bresp   <= OKAY;
      start   <= 1'b0;
    end else begin
      start <= 1'b0;
      if (bready) bvalid <= 1'b0;
      if (wr_en) begin
        bvalid <= 1'b1;
        bresp  <= (awaddr[3:2] == 2'd1) ? SLVERR : OKAY;
        count  <= count + 32'd1;
        for (int i = 0; i < 4; i++) begin
          if (wstrb[i] && awaddr[3:2] == 2'd0) ctrl[8*i +: 8]    <= wdata[8*i +: 8];
          if (wstrb[i] && awaddr[3:2] == 2'd2) scratch[8*i +: 8] <= wdata[8*i +: 8];
        end
        if (awaddr[3:2] == 2'd0 && wstrb[0] && wdata[0]) start <= 1'b1;
      end
    end
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      rvalid <= 1'b0;
      rdata  <= 32'd0;
      rresp  <= OKAY;
    end else begin
      if (rready) rvalid <= 1'b0;
      if (rd_en) begin
        rvalid <= 1'b1;
        rresp  <= OKAY;
        case (araddr[3:2])
          2'd0:    rdata <= ctrl;
          2'd1:    rdata <= {24'd0, status};
          2'd2:    rdata <= scratch;
          default: rdata <= count;
        endcase
      end
    end
  end
endmodule
