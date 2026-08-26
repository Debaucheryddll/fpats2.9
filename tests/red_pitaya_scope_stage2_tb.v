module red_pitaya_scope_stage2_tb;
   reg         adc_clk_i = 1'b0;
   reg         adc_rstn_i = 1'b0;
   reg         sys_clk_i = 1'b0;
   reg         sys_rstn_i = 1'b0;
   reg  [13:0] amplitude_a_i = 14'd0;
   reg  [13:0] amplitude_b_i = 14'd0;
   reg signed [13:0] error_signal_q10_i = 14'sd0;
   reg signed [13:0] auxiliary_signal_i = 14'sd0;
   reg         trig_ext_i = 1'b0;
   reg         trig_asg_i = 1'b0;
   reg         automatically_rearm_i = 1'b0;
   reg  [31:0] sys_addr_i = 32'd0;
   reg  [31:0] sys_wdata_i = 32'd0;
   reg  [ 3:0] sys_sel_i = 4'd0;
   reg         sys_wen_i = 1'b0;
   reg         sys_ren_i = 1'b0;
   wire [31:0] sys_rdata_o;
   wire        sys_err_o;
   wire        sys_ack_o;
   wire [13:0] written_data;
   wire [13:0] scope_position;
   wire        scope_writing_now;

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

   initial begin
      repeat (3) @(posedge adc_clk_i);
      repeat (3) @(posedge sys_clk_i);
      adc_rstn_i = 1'b1;
      sys_rstn_i = 1'b1;

      // Force a two-sample average so the 8191/8192 boundary distinguishes
      // unsigned amplitude accumulation from the legacy signed behavior.
      force dut.set_dec = 32'd2;
      force dut.set_avg_en = 1'b1;

      @(negedge adc_clk_i);
      amplitude_a_i = 14'd8191;
      amplitude_b_i = 14'd4095;
      error_signal_q10_i = -14'sd341;

      @(posedge adc_clk_i);
      @(negedge adc_clk_i);
      amplitude_a_i = 14'd8192;
      amplitude_b_i = 14'd4097;
      error_signal_q10_i = -14'sd343;

      @(posedge adc_clk_i);
      #1;
      if (dut.amplitude_a_sum !== 48'd16383) begin
         $display("FAIL unsigned sum: %0d", dut.amplitude_a_sum);
         $fatal(1);
      end
      if ($signed(dut.error_signal_q10_sum) !== -48'sd684) begin
         $display(
            "FAIL signed Q10 sum: %0d",
            $signed(dut.error_signal_q10_sum)
         );
         $fatal(1);
      end

      // The next valid decimated sample uses the completed two-sample sums.
      @(posedge adc_clk_i);
      #1;
      if (dut.amplitude_a_dat !== 14'd8191) begin
         $display("FAIL unsigned average: %0d", dut.amplitude_a_dat);
         $fatal(1);
      end
      if ($signed(dut.error_signal_q10_dat) !== -14'sd342) begin
         $display(
            "FAIL signed Q10 average: %0d",
            $signed(dut.error_signal_q10_dat)
         );
         $fatal(1);
      end
      if (dut.auxiliary_signal_dat !== 14'd0) begin
         $display("FAIL auxiliary zero: %0d", dut.auxiliary_signal_dat);
         $fatal(1);
      end

      release dut.set_dec;
      release dut.set_avg_en;
      $display("PASS scopegen Stage 2 channel arithmetic");
      $finish;
   end
endmodule

