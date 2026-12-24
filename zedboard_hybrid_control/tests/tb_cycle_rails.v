`timescale 1ns/1ps

// Verify the shared cycle profile against the RTL DAC whitelist.
module tb_cycle_rails;
    cell_control_core dut (
        .clk(1'b0), .feedback_clk(1'b0), .ready_i(1'b0),
        .reset_i(1'b0), .uart_rx(1'b1), .dac_ready(1'b0),
        .adc_healthy(1'b0), .command(64'd0), .sample_valid(1'b0),
        .samples(60'd0), .dac_done(1'b0)
    );

    function [15:0] dac_code;
        input real volts;
        begin
            dac_code = $rtoi(volts * 65536.0 / 5.0 + 0.5);
        end
    endfunction

    task check_frame;
        input [23:0] frame;
        input expected;
        begin
            if (dut.dac_allowed(frame) !== expected)
                $fatal(1, "Unexpected DAC guard result for frame %h", frame);
        end
    endtask

    initial begin
        // Sense uses the scan SET rail pair at 0.3 V / 2.5 V.
        check_frame({8'h12, dac_code(0.3)}, 1'b1);
        check_frame({8'h13, dac_code(2.5)}, 1'b1);
        check_frame(24'h0901D0, 1'b1);

        // PWM and scan SET both accept 2.2 V and the three WL steps.
        check_frame({8'h12, dac_code(2.2)}, 1'b1);
        check_frame({8'h13, dac_code(0.44)}, 1'b1);
        check_frame({8'h13, dac_code(1.09)}, 1'b1);
        check_frame({8'h13, dac_code(1.75)}, 1'b1);
        check_frame(24'h0901F3, 1'b1);

        // Scan RESET uses DAC2/3, and WB RESET uses DAC5/4.
        check_frame({8'h12, dac_code(2.7)}, 1'b1);
        check_frame({8'h15, dac_code(2.7)}, 1'b1);
        check_frame({8'h14, dac_code(2.5)}, 1'b1);
        check_frame(24'h0901CF, 1'b1);

        // The released FPGA still rejects voltages outside the guard.
        check_frame({8'h12, dac_code(3.3)}, 1'b0);
        check_frame({8'h15, dac_code(3.3)}, 1'b0);
        check_frame({8'h1F, dac_code(1.8)}, 1'b0);
        $display("CYCLE_RAILS_PASS");
        $finish;
    end
endmodule
