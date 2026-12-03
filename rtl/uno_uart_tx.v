// 8N1 UART transmitter. Assert `start` with `data` for one clock; `busy` goes high until the stop bit completes.
`timescale 1ns/1ps
module uno_uart_tx #(parameter CLKS_PER_BIT = 868) (
    input  wire       clk,
    input  wire       rst,
    input  wire       start,
    input  wire [7:0] data,
    input  wire [15:0] div,       // clocks per bit; 0 means the CLKS_PER_BIT parameter
    output reg        txd,
    output reg        busy
);
    reg [15:0] count;
    reg [3:0]  bit_index;      // 0 = start, 1..8 = data, 9 = stop
    reg [7:0]  shift;
    wire [15:0] want = div == 16'd0 ? CLKS_PER_BIT[15:0] : div;
    // Never a zero bit time: `cpb - 1` below would wrap to 65535 and hold one bit on the line for
    // about 2.6 ms at 25 MHz. The driver refuses a zero rate, and this holds if a setting mistake
    // ever gets past it.
    wire [15:0] cpb = want == 16'd0 ? 16'd1 : want;

    always @(posedge clk) begin
        if (rst) begin
            txd <= 1'b1; busy <= 1'b0; count <= 0; bit_index <= 0; shift <= 8'd0;
        end else if (!busy && start) begin
            busy <= 1'b1; count <= cpb - 16'd1; bit_index <= 0; shift <= data; txd <= 1'b0;
        end else if (busy) begin
            if (count != 0) begin
                count <= count - 1'b1;
            end else begin
                count <= cpb - 16'd1;
                if (bit_index == 0) begin
                    txd <= shift[0]; shift <= {1'b0, shift[7:1]}; bit_index <= 4'd1;
                end else if (bit_index <= 8) begin
                    if (bit_index == 8) txd <= 1'b1;              // stop bit
                    else begin txd <= shift[0]; shift <= {1'b0, shift[7:1]}; end
                    bit_index <= bit_index + 1'b1;
                end else begin
                    busy <= 1'b0; txd <= 1'b1;
                end
            end
        end
    end
endmodule
