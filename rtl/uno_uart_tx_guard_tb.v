// The UART transmitter's bit time never wraps to 65535 clocks: a zero divisor (with the parameter
// also zero) must send a byte in a handful of clocks, not hang the line for about 2.6 ms.
`timescale 1ns/1ps
module uno_uart_tx_guard_tb;
    localparam CLK = 10;
    reg clk = 0, rst = 1, start = 0;
    reg [7:0] data = 8'h00;
    reg [15:0] div = 16'd0;
    wire txd, busy;
    integer i, edges = 0, checks = 0, fails = 0;
    reg last = 1;

    uno_uart_tx #(.CLKS_PER_BIT(0)) dut (.clk(clk), .rst(rst), .start(start), .data(data), .div(div),
                                         .txd(txd), .busy(busy));
    always #(CLK / 2) clk = ~clk;

    task check(input ok, input [255:0] what);
        begin
            checks = checks + 1;
            if (!ok) begin fails = fails + 1; $display("FAIL: %0s", what); end
        end
    endtask

    // Count every change of the line, in the same cycle it happens: at one clock per bit a sampling
    // flop missed the transitions.
    always @(posedge clk) begin
        if (txd !== last) edges = edges + 1;
        last <= txd;
    end

    initial begin
        repeat (4) @(posedge clk);
        rst = 0;
        repeat (2) @(posedge clk);
        start = 1;
        @(posedge clk);
        start = 0;
        // cpb is 1 clock per bit here: a whole 8N1 byte plus the release takes well under 200 clocks.
        for (i = 0; i < 200 && busy; i = i + 1) @(posedge clk);
        check(!busy, "a zero bit time does not hang the transmitter");
        check(txd === 1'b1, "the line rests high afterwards");
        check(edges >= 2 && edges <= 12, "the start bit and the data edges went out");
        if (fails == 0) $display("PASS: %0d checks", checks);
        else $display("FAILED: %0d of %0d checks", fails, checks);
        $finish;
    end
endmodule
