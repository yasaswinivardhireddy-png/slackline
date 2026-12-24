// UVM environment for sync_fifo: constrained-random traffic, a reference-queue scoreboard and functional coverage.
package fifo_pkg;
  import uvm_pkg::*;
  `include "uvm_macros.svh"

  // One clock cycle: the request that was driven and the outputs that were sampled with it.
  class fifo_item extends uvm_sequence_item;
    rand bit       push, pop;
    rand bit [7:0] din;
    int unsigned   push_weight = 5, pop_weight = 5;
    bit      [7:0] dout;
    bit      [3:0] count;
    bit            full, empty, almost_full, almost_empty, overflow, in_reset;

    constraint traffic {
      push dist {1'b1 := push_weight, 1'b0 := 10 - push_weight};
      pop dist {1'b1 := pop_weight, 1'b0 := 10 - pop_weight};
    }

    `uvm_object_utils(fifo_item)
    function new(string name = "fifo_item");
      super.new(name);
    endfunction

    virtual function string convert2string();
      return $sformatf("push=%0b din=%02h pop=%0b | dout=%02h count=%0d full=%0b empty=%0b overflow=%0b",
                       push, din, pop, dout, count, full, empty, overflow);
    endfunction
  endclass

  typedef uvm_sequencer #(fifo_item) fifo_sequencer;

  // Traffic with adjustable pressure on each side.
  class traffic_sequence extends uvm_sequence #(fifo_item);
    int unsigned length = 100, push_weight = 5, pop_weight = 5;

    `uvm_object_utils(traffic_sequence)
    function new(string name = "traffic_sequence");
      super.new(name);
    endfunction

    virtual task body();
      repeat (length) begin
        fifo_item item = fifo_item::type_id::create("item");
        start_item(item);
        item.push_weight = push_weight;
        item.pop_weight  = pop_weight;
        if (!item.randomize()) `uvm_fatal("RAND", "randomization failed")
        finish_item(item);
      end
    endtask
  endclass

  class fifo_driver extends uvm_driver #(fifo_item);
    virtual fifo_if vif;

    `uvm_component_utils(fifo_driver)
    function new(string name, uvm_component parent);
      super.new(name, parent);
    endfunction

    virtual task run_phase(uvm_phase phase);
      vif.push <= 1'b0;
      vif.pop  <= 1'b0;
      vif.din  <= 8'd0;
      wait (vif.rst_n);
      forever begin
        seq_item_port.get_next_item(req);
        @(negedge vif.clk);
        vif.push <= req.push;
        vif.pop  <= req.pop;
        vif.din  <= req.din;
        seq_item_port.item_done();
      end
    endtask
  endclass

  class fifo_monitor extends uvm_monitor;
    virtual fifo_if vif;
    uvm_analysis_port #(fifo_item) observed;

    `uvm_component_utils(fifo_monitor)
    function new(string name, uvm_component parent);
      super.new(name, parent);
      observed = new("observed", this);
    endfunction

    virtual task run_phase(uvm_phase phase);
      forever begin
        fifo_item item;
        @(posedge vif.clk);  // Values from before the edge: the registers change only after this event.
        item = fifo_item::type_id::create("item");
        item.push         = vif.push;
        item.pop          = vif.pop;
        item.din          = vif.din;
        item.dout         = vif.dout;
        item.count        = vif.count;
        item.full         = vif.full;
        item.empty        = vif.empty;
        item.almost_full  = vif.almost_full;
        item.almost_empty = vif.almost_empty;
        item.overflow     = vif.overflow;
        item.in_reset     = !vif.rst_n;
        observed.write(item);
      end
    endtask
  endclass

  // Predicts every output from a queue and compares it in every cycle.
  class fifo_scoreboard extends uvm_subscriber #(fifo_item);
    bit [7:0]    model[$];
    bit          overflow, synchronized;
    int unsigned checks, mismatches;

    `uvm_component_utils(fifo_scoreboard)
    function new(string name, uvm_component parent);
      super.new(name, parent);
    endfunction

    function void compare(string what, int unsigned expected, int unsigned got, fifo_item item);
      checks++;
      if (expected == got) return;
      mismatches++;
      `uvm_error("MISMATCH", $sformatf("signal=%s expected=%0h got=%0h (%s)", what, expected, got, item.convert2string()))
    endfunction

    virtual function void write(fifo_item t);
      bit was_full, was_empty;
      if (t.in_reset) begin
        model.delete();
        overflow     = 1'b0;
        synchronized = 1'b1;
        return;
      end
      if (!synchronized) return;
      was_full  = (model.size() == 8);
      was_empty = (model.size() == 0);
      compare("count", model.size(), t.count, t);
      compare("full", was_full, t.full, t);
      compare("empty", was_empty, t.empty, t);
      compare("almost_full", model.size() >= 6, t.almost_full, t);
      compare("almost_empty", model.size() <= 2, t.almost_empty, t);
      compare("overflow", overflow, t.overflow, t);
      compare("dout", was_empty ? 0 : model[0], t.dout, t);
      if (t.push && was_full) overflow = 1'b1;
      if (t.pop && !was_empty) void'(model.pop_front());
      if (t.push && !was_full) model.push_back(t.din);
    endfunction

    virtual function void report_phase(uvm_phase phase);
      `uvm_info("SCOREBOARD", $sformatf("%0d checks, %0d mismatches", checks, mismatches), UVM_NONE)
      if (checks < 1000) `uvm_error("SCOREBOARD", "too few checks, the environment is not working")
    endfunction
  endclass

  // Situations that the traffic must have reached. A hole in this table fails the test.
  class fifo_coverage extends uvm_subscriber #(fifo_item);
    int unsigned hits[string];
    string       goals[$] = '{"full", "empty", "push_when_full", "pop_when_empty", "both_when_full", "both_when_empty",
                              "both_in_the_middle", "overflow", "wrap"};
    int unsigned pushes;

    `uvm_component_utils(fifo_coverage)
    function new(string name, uvm_component parent);
      super.new(name, parent);
    endfunction

    function void hit(string goal, bit condition);
      if (condition) hits[goal]++;
    endfunction

    virtual function void write(fifo_item t);
      if (t.in_reset) return;
      if (t.push && !t.full) pushes++;
      hit("full", t.full);
      hit("empty", t.empty);
      hit("push_when_full", t.push && !t.pop && t.full);
      hit("pop_when_empty", t.pop && !t.push && t.empty);
      hit("both_when_full", t.push && t.pop && t.full);
      hit("both_when_empty", t.push && t.pop && t.empty);
      hit("both_in_the_middle", t.push && t.pop && !t.full && !t.empty);
      hit("overflow", t.overflow);
      hit("wrap", pushes > 16);
    endfunction

    virtual function void report_phase(uvm_phase phase);
      int unsigned covered;
      foreach (goals[i]) begin
        if (hits.exists(goals[i])) covered++;
        else `uvm_error("COVERAGE", {"never reached: ", goals[i]})
      end
      `uvm_info("COVERAGE", $sformatf("%0d of %0d goals reached", covered, goals.size()), UVM_NONE)
    endfunction
  endclass

  class fifo_agent extends uvm_agent;
    fifo_sequencer sequencer;
    fifo_driver    driver;
    fifo_monitor   monitor;

    `uvm_component_utils(fifo_agent)
    function new(string name, uvm_component parent);
      super.new(name, parent);
    endfunction

    virtual function void build_phase(uvm_phase phase);
      virtual fifo_if vif;
      super.build_phase(phase);
      if (!uvm_config_db#(virtual fifo_if)::get(this, "", "vif", vif)) `uvm_fatal("CONFIG", "no interface")
      sequencer   = fifo_sequencer::type_id::create("sequencer", this);
      driver      = fifo_driver::type_id::create("driver", this);
      monitor     = fifo_monitor::type_id::create("monitor", this);
      driver.vif  = vif;
      monitor.vif = vif;
    endfunction

    virtual function void connect_phase(uvm_phase phase);
      driver.seq_item_port.connect(sequencer.seq_item_export);
    endfunction
  endclass

  class fifo_env extends uvm_env;
    fifo_agent      agent;
    fifo_scoreboard scoreboard;
    fifo_coverage   coverage;

    `uvm_component_utils(fifo_env)
    function new(string name, uvm_component parent);
      super.new(name, parent);
    endfunction

    virtual function void build_phase(uvm_phase phase);
      super.build_phase(phase);
      agent      = fifo_agent::type_id::create("agent", this);
      scoreboard = fifo_scoreboard::type_id::create("scoreboard", this);
      coverage   = fifo_coverage::type_id::create("coverage", this);
    endfunction

    virtual function void connect_phase(uvm_phase phase);
      agent.monitor.observed.connect(scoreboard.analysis_export);
      agent.monitor.observed.connect(coverage.analysis_export);
    endfunction
  endclass

  // Fill, drain and mixed traffic, repeated so that the pointers wrap several times.
  class fifo_test extends uvm_test;
    fifo_env env;

    `uvm_component_utils(fifo_test)
    function new(string name, uvm_component parent);
      super.new(name, parent);
    endfunction

    virtual function void build_phase(uvm_phase phase);
      super.build_phase(phase);
      env = fifo_env::type_id::create("env", this);
    endfunction

    task traffic(int unsigned length, int unsigned push_weight, int unsigned pop_weight);
      traffic_sequence s = traffic_sequence::type_id::create("traffic");
      s.length      = length;
      s.push_weight = push_weight;
      s.pop_weight  = pop_weight;
      s.start(env.agent.sequencer);
    endtask

    virtual task run_phase(uvm_phase phase);
      phase.raise_objection(this);
      repeat (3) begin
        traffic(40, 9, 1);
        traffic(40, 1, 9);
        traffic(60, 5, 5);
        traffic(40, 9, 8);
        traffic(40, 8, 9);
      end
      #40ns;
      phase.drop_objection(this);
    endtask

    virtual function void report_phase(uvm_phase phase);
      uvm_report_server server = uvm_report_server::get_server();
      int errors = server.get_severity_count(UVM_ERROR) + server.get_severity_count(UVM_FATAL);
      $display("RESULT %s errors=%0d", errors == 0 ? "pass" : "fail", errors);
    endfunction
  endclass
endpackage
