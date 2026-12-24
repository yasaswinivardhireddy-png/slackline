// Small blocks that provide training data for the bug-fixing model. None of them is part of the benchmark in ../bench,
// and no benchmark block is used for training.

module up_down_counter (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       enable,
  input  logic       up,
  input  logic       load,
  input  logic [5:0] load_value,
  output logic [5:0] value,
  output logic       at_max,
  output logic       at_zero
);
  assign at_max  = (value == 6'd63);
  assign at_zero = (value == 6'd0);

  always_ff @(posedge clk) begin
    if (!rst_n)                          value <= 6'd0;
    else if (load)                       value <= load_value;
    else if (enable && up && !at_max)    value <= value + 6'd1;
    else if (enable && !up && !at_zero)  value <= value - 6'd1;
  end
endmodule

module shift_register (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       load,
  input  logic       shift,
  input  logic       left,
  input  logic       serial_in,
  input  logic [7:0] parallel_in,
  output logic [7:0] data,
  output logic       serial_out
);
  assign serial_out = left ? data[7] : data[0];

  always_ff @(posedge clk) begin
    if (!rst_n)             data <= 8'd0;
    else if (load)          data <= parallel_in;
    else if (shift && left) data <= {data[6:0], serial_in};
    else if (shift)         data <= {serial_in, data[7:1]};
  end
endmodule

module edge_detector (
  input  logic       clk,
  input  logic       rst_n,
  input  logic [3:0] signal,
  output logic [3:0] rising,
  output logic [3:0] falling,
  output logic       any_edge
);
  logic [3:0] previous;

  assign rising   = signal & ~previous;
  assign falling  = ~signal & previous;
  assign any_edge = (rising != 4'd0) || (falling != 4'd0);

  always_ff @(posedge clk) begin
    if (!rst_n) previous <= 4'd0;
    else        previous <= signal;
  end
endmodule

module debouncer (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       raw,
  output logic       stable,
  output logic       changed,
  output logic [2:0] timer
);
  always_ff @(posedge clk) begin
    if (!rst_n) begin
      stable  <= 1'b0;
      changed <= 1'b0;
      timer   <= 3'd0;
    end else begin
      changed <= 1'b0;
      if (raw == stable) begin
        timer <= 3'd0;
      end else if (timer == 3'd5) begin
        stable  <= raw;
        changed <= 1'b1;
        timer   <= 3'd0;
      end else begin
        timer <= timer + 3'd1;
      end
    end
  end
endmodule

module gray_counter (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       enable,
  output logic [3:0] gray,
  output logic [3:0] binary,
  output logic       wrap
);
  logic [3:0] next;

  assign next = binary + 4'd1;
  assign gray = binary ^ {1'b0, binary[3:1]};
  assign wrap = enable && (binary == 4'd15);

  always_ff @(posedge clk) begin
    if (!rst_n)      binary <= 4'd0;
    else if (enable) binary <= next;
  end
endmodule

module priority_encoder8 (
  input  logic [7:0] request,
  input  logic [7:0] mask,
  output logic [2:0] index,
  output logic       valid,
  output logic [7:0] pending
);
  assign pending = request & ~mask;
  assign valid   = (pending != 8'd0);

  always_comb begin
    index = 3'd0;
    for (int i = 0; i < 8; i++) begin
      if (pending[i]) index = i[2:0];
    end
  end
endmodule

module lfsr16 (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        enable,
  input  logic        seed_valid,
  input  logic [15:0] seed,
  output logic [15:0] state,
  output logic        bit_out
);
  logic feedback;

  assign feedback = state[15] ^ state[13] ^ state[12] ^ state[10];
  assign bit_out  = state[15];

  always_ff @(posedge clk) begin
    if (!rst_n)          state <= 16'h0001;
    else if (seed_valid) state <= (seed == 16'd0) ? 16'h0001 : seed;
    else if (enable)     state <= {state[14:0], feedback};
  end
endmodule

module crc8_serial (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       clear,
  input  logic       valid,
  input  logic       bit_in,
  output logic [7:0] crc,
  output logic       crc_ok
);
  logic invert;

  assign invert = crc[7] ^ bit_in;
  assign crc_ok = (crc == 8'd0);

  always_ff @(posedge clk) begin
    if (!rst_n)     crc <= 8'd0;
    else if (clear) crc <= 8'd0;
    else if (valid) crc <= {crc[6:0], 1'b0} ^ (invert ? 8'h07 : 8'h00);
  end
endmodule

module pwm (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       enable,
  input  logic [4:0] duty,
  output logic       out,
  output logic       period_end,
  output logic [4:0] phase
);
  logic [4:0] duty_q;

  assign period_end = enable && (phase == 5'd24);

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      phase  <= 5'd0;
      duty_q <= 5'd0;
      out    <= 1'b0;
    end else if (!enable) begin
      phase  <= 5'd0;
      duty_q <= duty;
      out    <= 1'b0;
    end else begin
      phase <= period_end ? 5'd0 : phase + 5'd1;
      if (period_end) duty_q <= duty;
      out <= (phase < duty_q);
    end
  end
endmodule

module gcd_unit (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       start,
  input  logic [5:0] x,
  input  logic [5:0] y,
  output logic       busy,
  output logic       done,
  output logic [5:0] result
);
  logic [5:0] a, b;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      a      <= 6'd0;
      b      <= 6'd0;
      busy   <= 1'b0;
      done   <= 1'b0;
      result <= 6'd0;
    end else begin
      done <= 1'b0;
      if (!busy) begin
        if (start) begin
          a    <= x;
          b    <= y;
          busy <= 1'b1;
        end
      end else if (b == 6'd0) begin
        result <= a;
        busy   <= 1'b0;
        done   <= 1'b1;
      end else if (a >= b) begin
        a <= a - b;
      end else begin
        a <= b;
        b <= a;
      end
    end
  end
endmodule

module shift_add_multiplier (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        start,
  input  logic [5:0]  multiplicand,
  input  logic [5:0]  multiplier,
  output logic        busy,
  output logic        done,
  output logic [11:0] product
);
  logic [11:0] addend;
  logic [5:0]  remaining;
  logic [2:0]  steps;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      addend    <= 12'd0;
      remaining <= 6'd0;
      steps     <= 3'd0;
      busy      <= 1'b0;
      done      <= 1'b0;
      product   <= 12'd0;
    end else begin
      done <= 1'b0;
      if (start && !busy) begin
        addend    <= {6'd0, multiplicand};
        remaining <= multiplier;
        steps     <= 3'd6;
        busy      <= 1'b1;
        product   <= 12'd0;
      end else if (busy) begin
        if (remaining[0]) product <= product + addend;
        addend    <= addend << 1;
        remaining <= remaining >> 1;
        steps     <= steps - 3'd1;
        if (steps == 3'd1) begin
          busy <= 1'b0;
          done <= 1'b1;
        end
      end
    end
  end
endmodule

module sequence_detector (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       valid,
  input  logic       bit_in,
  output logic       found,
  output logic [2:0] matched,
  output logic [3:0] hits
);
  // Detects 1 0 1 1 with overlap.
  logic [2:0] next;

  always_comb begin
    case (matched)
      3'd0:    next = bit_in ? 3'd1 : 3'd0;
      3'd1:    next = bit_in ? 3'd1 : 3'd2;
      3'd2:    next = bit_in ? 3'd3 : 3'd0;
      default: next = bit_in ? 3'd1 : 3'd2;
    endcase
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      matched <= 3'd0;
      found   <= 1'b0;
      hits    <= 4'd0;
    end else begin
      found <= valid && (matched == 3'd3) && bit_in;
      if (valid) matched <= next;
      if (valid && matched == 3'd3 && bit_in && hits != 4'd15) hits <= hits + 4'd1;
    end
  end
endmodule

module traffic_light (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       car_waiting,
  input  logic       emergency,
  output logic [1:0] main_light,
  output logic [1:0] side_light,
  output logic [3:0] timer
);
  localparam logic [1:0] RED = 2'd0, YELLOW = 2'd1, GREEN = 2'd2;
  logic [1:0] phase;

  assign main_light = (phase == 2'd0) ? GREEN : (phase == 2'd1) ? YELLOW : RED;
  assign side_light = (phase == 2'd2) ? GREEN : (phase == 2'd3) ? YELLOW : RED;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      phase <= 2'd0;
      timer <= 4'd0;
    end else if (emergency) begin
      phase <= 2'd0;
      timer <= 4'd0;
    end else begin
      timer <= timer + 4'd1;
      case (phase)
        2'd0: if (timer >= 4'd9 && car_waiting) begin
          phase <= 2'd1;
          timer <= 4'd0;
        end else if (timer == 4'd9) begin
          timer <= 4'd9;
        end
        2'd1: if (timer == 4'd2) begin
          phase <= 2'd2;
          timer <= 4'd0;
        end
        2'd2: if (timer == 4'd6 || !car_waiting) begin
          phase <= 2'd3;
          timer <= 4'd0;
        end
        default: if (timer == 4'd2) begin
          phase <= 2'd0;
          timer <= 4'd0;
        end
      endcase
    end
  end
endmodule

module vending_machine (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       coin5,
  input  logic       coin10,
  input  logic       refund,
  output logic       dispense,
  output logic       change5,
  output logic [4:0] credit
);
  logic [4:0] inserted, total;

  assign inserted = (coin5 ? 5'd5 : 5'd0) + (coin10 ? 5'd10 : 5'd0);
  assign total    = credit + inserted;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      credit   <= 5'd0;
      dispense <= 1'b0;
      change5  <= 1'b0;
    end else begin
      dispense <= 1'b0;
      change5  <= 1'b0;
      if (refund) begin
        credit <= 5'd0;
      end else if (total >= 5'd15) begin
        dispense <= 1'b1;
        change5  <= (total >= 5'd20);
        credit   <= 5'd0;
      end else begin
        credit <= total;
      end
    end
  end
endmodule

module saturating_accumulator (
  input  logic               clk,
  input  logic               rst_n,
  input  logic               clear,
  input  logic               valid,
  input  logic signed [7:0]  sample,
  output logic signed [11:0] total,
  output logic               clipped
);
  logic signed [12:0] sum;

  assign sum = {total[11], total} + {{5{sample[7]}}, sample};

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      total   <= 12'sd0;
      clipped <= 1'b0;
    end else if (clear) begin
      total   <= 12'sd0;
      clipped <= 1'b0;
    end else if (valid) begin
      if (sum > 13'sd2047) begin
        total   <= 12'sd2047;
        clipped <= 1'b1;
      end else if (sum < -13'sd2048) begin
        total   <= -12'sd2048;
        clipped <= 1'b1;
      end else begin
        total <= sum[11:0];
      end
    end
  end
endmodule

module min_max_tracker (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       restart,
  input  logic       valid,
  input  logic [7:0] sample,
  output logic [7:0] minimum,
  output logic [7:0] maximum,
  output logic [7:0] range,
  output logic       seen
);
  assign range = seen ? maximum - minimum : 8'd0;

  always_ff @(posedge clk) begin
    if (!rst_n || restart) begin
      minimum <= 8'hFF;
      maximum <= 8'h00;
      seen    <= 1'b0;
    end else if (valid) begin
      seen <= 1'b1;
      if (sample < minimum) minimum <= sample;
      if (sample > maximum) maximum <= sample;
    end
  end
endmodule

module moving_average4 (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       valid,
  input  logic [7:0] sample,
  output logic [7:0] average,
  output logic       ready
);
  logic [7:0] s0, s1, s2, s3;
  logic [9:0] sum;
  logic [2:0] filled;

  assign sum     = {2'd0, s0} + {2'd0, s1} + {2'd0, s2} + {2'd0, s3};
  assign average = sum[9:2];
  assign ready   = (filled == 3'd4);

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      s0     <= 8'd0;
      s1     <= 8'd0;
      s2     <= 8'd0;
      s3     <= 8'd0;
      filled <= 3'd0;
    end else if (valid) begin
      s0 <= sample;
      s1 <= s0;
      s2 <= s1;
      s3 <= s2;
      if (filled != 3'd4) filled <= filled + 3'd1;
    end
  end
endmodule

module watchdog (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       enable,
  input  logic       kick,
  input  logic [3:0] limit,
  output logic       warning,
  output logic       expired,
  output logic [3:0] age
);
  assign warning = enable && !expired && (age >= (limit >> 1));

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      age     <= 4'd0;
      expired <= 1'b0;
    end else if (!enable) begin
      age     <= 4'd0;
      expired <= 1'b0;
    end else if (kick && !expired) begin
      age <= 4'd0;
    end else if (age == limit) begin
      expired <= 1'b1;
    end else begin
      age <= age + 4'd1;
    end
  end
endmodule

module stack4 (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       push,
  input  logic       pop,
  input  logic [7:0] din,
  output logic [7:0] top,
  output logic       is_empty,
  output logic       is_full,
  output logic       error
);
  logic [7:0] items [0:3];
  logic [2:0] level;

  assign is_empty = (level == 3'd0);
  assign is_full  = (level == 3'd4);
  assign top      = is_empty ? 8'd0 : items[level[1:0] - 2'd1];

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      level <= 3'd0;
      error <= 1'b0;
    end else begin
      error <= (push && !pop && is_full) || (pop && !push && is_empty);
      if (push && pop && !is_empty) begin
        items[level[1:0] - 2'd1] <= din;
      end else if (push && !is_full) begin
        items[level[1:0]] <= din;
        level             <= level + 3'd1;
      end else if (pop && !is_empty) begin
        level <= level - 3'd1;
      end
    end
  end
endmodule

module register_file (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       write,
  input  logic [2:0] waddr,
  input  logic [7:0] wdata,
  input  logic [2:0] raddr_a,
  input  logic [2:0] raddr_b,
  output logic [7:0] rdata_a,
  output logic [7:0] rdata_b
);
  logic [7:0] regs [0:7];

  assign rdata_a = (raddr_a == 3'd0) ? 8'd0 : (write && waddr == raddr_a) ? wdata : regs[raddr_a];
  assign rdata_b = (raddr_b == 3'd0) ? 8'd0 : (write && waddr == raddr_b) ? wdata : regs[raddr_b];

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      for (int i = 0; i < 8; i++) regs[i] <= 8'd0;
    end else if (write && waddr != 3'd0) begin
      regs[waddr] <= wdata;
    end
  end
endmodule

module skid_buffer (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       in_valid,
  output logic       in_ready,
  input  logic [7:0] in_data,
  output logic       out_valid,
  input  logic       out_ready,
  output logic [7:0] out_data
);
  logic       spare_valid;
  logic [7:0] spare;

  assign in_ready = !spare_valid;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      out_valid   <= 1'b0;
      out_data    <= 8'd0;
      spare_valid <= 1'b0;
      spare       <= 8'd0;
    end else if (out_ready || !out_valid) begin
      if (spare_valid) begin
        out_valid   <= 1'b1;
        out_data    <= spare;
        spare_valid <= 1'b0;
      end else begin
        out_valid <= in_valid;
        if (in_valid) out_data <= in_data;
      end
    end else if (in_valid && in_ready) begin
      spare_valid <= 1'b1;
      spare       <= in_data;
    end
  end
endmodule

module leading_one16 (
  input  logic [15:0] value,
  output logic [3:0]  position,
  output logic        none,
  output logic [15:0] normalized
);
  assign none       = (value == 16'd0);
  assign normalized = value << (4'd15 - position);

  always_comb begin
    position = 4'd0;
    for (int i = 0; i < 16; i++) begin
      if (value[i]) position = i[3:0];
    end
  end
endmodule

module bcd_counter (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       enable,
  output logic [3:0] ones,
  output logic [3:0] tens,
  output logic       carry
);
  assign carry = enable && (ones == 4'd9) && (tens == 4'd9);

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      ones <= 4'd0;
      tens <= 4'd0;
    end else if (enable) begin
      if (ones == 4'd9) begin
        ones <= 4'd0;
        tens <= (tens == 4'd9) ? 4'd0 : tens + 4'd1;
      end else begin
        ones <= ones + 4'd1;
      end
    end
  end
endmodule

module stream_mux (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       a_valid,
  input  logic [7:0] a_data,
  output logic       a_ready,
  input  logic       b_valid,
  input  logic [7:0] b_data,
  output logic       b_ready,
  output logic       out_valid,
  output logic [7:0] out_data,
  input  logic       out_ready
);
  logic last_b;
  logic choose_b;

  assign choose_b  = b_valid && (!a_valid || !last_b);
  assign out_valid = a_valid || b_valid;
  assign out_data  = choose_b ? b_data : a_data;
  assign a_ready   = out_ready && a_valid && !choose_b;
  assign b_ready   = out_ready && choose_b;

  always_ff @(posedge clk) begin
    if (!rst_n)                      last_b <= 1'b0;
    else if (out_valid && out_ready) last_b <= choose_b;
  end
endmodule

module sort3 (
  input  logic [5:0] a,
  input  logic [5:0] b,
  input  logic [5:0] c,
  output logic [5:0] low,
  output logic [5:0] middle,
  output logic [5:0] high,
  output logic       all_equal
);
  logic [5:0] lo_ab, hi_ab, rest;

  assign lo_ab     = (a < b) ? a : b;
  assign hi_ab     = (a < b) ? b : a;
  assign low       = (lo_ab < c) ? lo_ab : c;
  assign rest      = (lo_ab < c) ? c : lo_ab;
  assign middle    = (hi_ab < rest) ? hi_ab : rest;
  assign high      = (hi_ab < rest) ? rest : hi_ab;
  assign all_equal = (a == b) && (b == c);
endmodule

module interval_timer (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       start,
  input  logic       periodic,
  input  logic [4:0] period,
  output logic       running,
  output logic       tick,
  output logic [4:0] left
);
  always_ff @(posedge clk) begin
    if (!rst_n) begin
      running <= 1'b0;
      tick    <= 1'b0;
      left    <= 5'd0;
    end else begin
      tick <= 1'b0;
      if (start) begin
        running <= (period != 5'd0);
        left    <= period;
      end else if (running) begin
        if (left == 5'd1) begin
          tick    <= 1'b1;
          running <= periodic;
          left    <= periodic ? period : 5'd0;
        end else begin
          left <= left - 5'd1;
        end
      end
    end
  end
endmodule

module address_decoder (
  input  logic        valid,
  input  logic        write,
  input  logic [15:0] address,
  output logic        select_rom,
  output logic        select_ram,
  output logic        select_io,
  output logic        error,
  output logic [11:0] offset
);
  logic in_rom, in_ram, in_io;

  assign in_rom     = (address[15:12] == 4'h0);
  assign in_ram     = (address[15:13] == 3'b001);
  assign in_io      = (address[15:8] == 8'hF0);
  assign select_rom = valid && in_rom && !write;
  assign select_ram = valid && in_ram;
  assign select_io  = valid && in_io;
  assign error      = valid && ((in_rom && write) || !(in_rom || in_ram || in_io));
  assign offset     = in_io ? {4'd0, address[7:0]} : address[11:0];
endmodule

module fixed_priority_arbiter (
  input  logic       clk,
  input  logic       rst_n,
  input  logic [2:0] request,
  input  logic       release_bus,
  output logic [2:0] grant,
  output logic       busy,
  output logic [3:0] wait_count
);
  logic [2:0] winner;

  assign busy   = (grant != 3'd0);
  assign winner = request[0] ? 3'b001 : request[1] ? 3'b010 : request[2] ? 3'b100 : 3'b000;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      grant      <= 3'd0;
      wait_count <= 4'd0;
    end else begin
      if (!busy || release_bus) grant <= winner;
      if (busy && !release_bus && (request & ~grant) != 3'd0) begin
        if (wait_count != 4'd15) wait_count <= wait_count + 4'd1;
      end else begin
        wait_count <= 4'd0;
      end
    end
  end
endmodule

module parity_checker (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       valid,
  input  logic [7:0] data,
  input  logic       parity,
  input  logic       odd,
  output logic       bad,
  output logic [3:0] bad_count,
  output logic [7:0] last_good
);
  logic mismatch;

  assign mismatch = (^data) ^ parity ^ odd;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      bad       <= 1'b0;
      bad_count <= 4'd0;
      last_good <= 8'd0;
    end else begin
      bad <= valid && mismatch;
      if (valid && mismatch && bad_count != 4'd15) bad_count <= bad_count + 4'd1;
      if (valid && !mismatch) last_good <= data;
    end
  end
endmodule

module burst_splitter (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       cmd_valid,
  output logic       cmd_ready,
  input  logic [7:0] cmd_addr,
  input  logic [4:0] cmd_len,
  output logic       out_valid,
  input  logic       out_ready,
  output logic [7:0] out_addr,
  output logic [2:0] out_len,
  output logic       out_last
);
  logic [4:0] left;

  assign cmd_ready = (left == 5'd0);
  assign out_valid = (left != 5'd0);
  assign out_len   = (left > 5'd4) ? 3'd4 : left[2:0];
  assign out_last  = out_valid && (left <= 5'd4);

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      left     <= 5'd0;
      out_addr <= 8'd0;
    end else if (cmd_valid && cmd_ready) begin
      left     <= cmd_len;
      out_addr <= cmd_addr;
    end else if (out_valid && out_ready) begin
      left     <= left - {2'd0, out_len};
      out_addr <= out_addr + {5'd0, out_len};
    end
  end
endmodule

module majority_filter (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       sample_en,
  input  logic       line,
  output logic       filtered,
  output logic       glitch,
  output logic [2:0] history
);
  logic vote;

  assign vote = (history[0] && history[1]) || (history[1] && history[2]) || (history[0] && history[2]);

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      history  <= 3'b111;
      filtered <= 1'b1;
      glitch   <= 1'b0;
    end else if (sample_en) begin
      history  <= {history[1:0], line};
      filtered <= vote;
      glitch   <= (history != 3'b000) && (history != 3'b111);
    end
  end
endmodule

module clock_enable_divider (
  input  logic       clk,
  input  logic       rst_n,
  input  logic [3:0] divide,
  input  logic       sync,
  output logic       pulse,
  output logic       half,
  output logic [3:0] position
);
  assign pulse = (position == 4'd0);
  assign half  = (position < ((divide + 4'd1) >> 1));

  always_ff @(posedge clk) begin
    if (!rst_n || sync)          position <= 4'd0;
    else if (position >= divide) position <= 4'd0;
    else                         position <= position + 4'd1;
  end
endmodule

module token_bucket (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       refill,
  input  logic       request,
  input  logic [2:0] cost,
  output logic       allow,
  output logic [4:0] tokens,
  output logic [3:0] denied
);
  logic [4:0] after_refill;

  assign after_refill = (refill && tokens <= 5'd16) ? tokens + 5'd4 : tokens;
  assign allow        = request && (tokens >= {2'd0, cost});

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      tokens <= 5'd20;
      denied <= 4'd0;
    end else begin
      tokens <= allow ? after_refill - {2'd0, cost} : after_refill;
      if (request && !allow) denied <= denied + 4'd1;
    end
  end
endmodule

module saturating_scaler (
  input  logic signed [9:0] value,
  input  logic [2:0]        gain,
  input  logic              negate,
  output logic signed [7:0] scaled,
  output logic              limited
);
  logic signed [16:0] wide, signed_value;

  assign wide         = {{7{value[9]}}, value} <<< gain;
  assign signed_value = negate ? -wide : wide;
  assign limited      = (signed_value > 17'sd127) || (signed_value < -17'sd128);

  always_comb begin
    if (signed_value > 17'sd127)       scaled = 8'sd127;
    else if (signed_value < -17'sd128) scaled = -8'sd128;
    else                               scaled = signed_value[7:0];
  end
endmodule
