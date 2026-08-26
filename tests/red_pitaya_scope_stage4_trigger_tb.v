module red_pitaya_scope_stage4_trigger_tb;
   reg         adc_clk_i = 1'b0;
   reg         adc_rstn_i = 1'b0;
   reg         sys_clk_i = 1'b0;
   reg         sys_rstn_i = 1'b0;
   reg  [13:0] amplitude_a_i = 14'd100;
   reg  [13:0] amplitude_b_i = 14'd200;
   reg signed [13:0] error_signal_q10_i = -14'sd341;
   reg signed [13:0] auxiliary_signal_i = 14'sd0;
   reg         trig_ext_i = 1'b0;
   reg         trig_asg_i = 1'b0;
   reg         automatically_rearm_i = 1'b0;
   reg  [31:0] sys_addr_i = 32'd0;
   reg  [31:0] sys_wdata_i = 32'd0;
   reg  [ 3:0] sys_sel_i = 4'hf;
   reg         sys_wen_i = 1'b0;
   reg         sys_ren_i = 1'b0;
   wire [31:0] sys_rdata_o;
   wire        sys_err_o;
   wire        sys_ack_o;
   wire [13:0] written_data;
   wire [13:0] scope_position;
   wire        scope_writing_now;

   integer capture_number;
   integer timeout_cycles;

   always #4 adc_clk_i = ~adc_clk_i;
   always #5 sys_clk_i = ~sys_clk_i;

   red_pitaya_scope dut (
      .amplitude_a_i(amplitude_a_i),
      .amplitude_b_i(amplitude_b_i),
      .error_signal_q10_i(error_signal_q10_i),
      .auxiliary_signal_i(auxiliary_signal_i),
      .adc_clk_i(adc_clk_i),
      .adc_rstn_i(adc_rstn_i),
      .trig_ext_i(trig_ext_i),
      .trig_asg_i(trig_asg_i),
      .automatically_rearm_i(automatically_rearm_i),
      .sys_clk_i(sys_clk_i),
      .sys_rstn_i(sys_rstn_i),
      .sys_addr_i(sys_addr_i),
      .sys_wdata_i(sys_wdata_i),
      .sys_sel_i(sys_sel_i),
      .sys_wen_i(sys_wen_i),
      .sys_ren_i(sys_ren_i),
      .sys_rdata_o(sys_rdata_o),
      .sys_err_o(sys_err_o),
      .sys_ack_o(sys_ack_o),
      .written_data(written_data),
      .scope_position(scope_position),
      .scope_writing_now(scope_writing_now)
   );

   task sys_write;
      input [31:0] address;
      input [31:0] value;
      begin
         @(negedge sys_clk_i);
         sys_addr_i = address;
         sys_wdata_i = value;
         sys_wen_i = 1'b1;
         @(posedge sys_clk_i);
         while (!sys_ack_o)
            @(posedge sys_clk_i);
         @(negedge sys_clk_i);
         sys_wen_i = 1'b0;
         while (sys_ack_o)
            @(posedge sys_clk_i);
      end
   endtask

   task software_capture;
      begin
         // Reset writer, select one-clock decimation, request four post-trigger
         // samples, arm, and write TriggerSource.immediately (manual = 1).
         sys_write(32'h0, 32'h2);
         sys_write(32'h14, 32'h1);
         sys_write(32'h10, 32'h3);
         sys_write(32'h28, 32'h0);
         sys_write(32'h0, 32'h1);
         sys_write(32'h4, 32'h1);

         timeout_cycles = 0;
         while ((dut.set_trig_src != 4'd1) && (timeout_cycles < 100)) begin
            @(posedge adc_clk_i);
            timeout_cycles = timeout_cycles + 1;
         end
         if (dut.set_trig_src != 4'd1) begin
            $display("FAIL capture %0d did not acknowledge manual trigger", capture_number);
            $fatal(1);
         end

         timeout_cycles = 0;
         while ((dut.set_trig_src != 4'd0) && (timeout_cycles < 200)) begin
            @(posedge adc_clk_i);
            timeout_cycles = timeout_cycles + 1;
         end
         if (dut.set_trig_src != 4'd0) begin
            $display("FAIL capture %0d manual trigger never completed", capture_number);
            $fatal(1);
         end
         repeat (2) @(posedge adc_clk_i);
         if (dut.adc_we != 1'b0) begin
            $display("FAIL capture %0d writer did not stop", capture_number);
            $fatal(1);
         end
         if ((trig_ext_i != 1'b0) || (trig_asg_i != 1'b0)) begin
            $display("FAIL external trigger changed during software capture");
            $fatal(1);
         end
      end
   endtask

   initial begin
      repeat (4) @(posedge adc_clk_i);
      repeat (4) @(posedge sys_clk_i);
      adc_rstn_i = 1'b1;
      sys_rstn_i = 1'b1;

      capture_number = 1;
      software_capture();
      capture_number = 2;
      software_capture();

      $display("PASS scopegen Stage 4 repeated manual trigger capture");
      $finish;
   end
endmodule
