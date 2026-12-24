// Load/store alignment unit of a 32-bit core: byte lanes for stores, shifting and extension for loads.
module lsu_align (
  input  logic [1:0]  addr,
  input  logic [1:0]  size,
  input  logic        is_unsigned,
  input  logic [31:0] store_data,
  input  logic [31:0] mem_rdata,
  output logic [3:0]  wstrb,
  output logic [31:0] mem_wdata,
  output logic [31:0] load_data,
  output logic        misaligned
);
  localparam logic [1:0] BYTE = 2'd0, HALF = 2'd1, WORD = 2'd2;

  logic [31:0] shifted;

  assign shifted = mem_rdata >> {addr, 3'b000};

  always_comb begin
    case (size)
      BYTE:    misaligned = 1'b0;
      HALF:    misaligned = addr[0];
      WORD:    misaligned = (addr != 2'd0);
      default: misaligned = 1'b1;
    endcase
  end

  always_comb begin
    wstrb     = 4'b0000;
    mem_wdata = 32'd0;
    if (!misaligned) begin
      case (size)
        BYTE: begin
          wstrb     = 4'b0001 << addr;
          mem_wdata = {4{store_data[7:0]}};
        end
        HALF: begin
          wstrb     = addr[1] ? 4'b1100 : 4'b0011;
          mem_wdata = {2{store_data[15:0]}};
        end
        default: begin
          wstrb     = 4'b1111;
          mem_wdata = store_data;
        end
      endcase
    end
  end

  always_comb begin
    if (misaligned) load_data = 32'd0;
    else begin
      case (size)
        BYTE:    load_data = {{24{shifted[7] && !is_unsigned}}, shifted[7:0]};
        HALF:    load_data = {{16{shifted[15] && !is_unsigned}}, shifted[15:0]};
        default: load_data = shifted;
      endcase
    end
  end
endmodule
