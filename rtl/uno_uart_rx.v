// 8N1 UART receiver. One clock of `valid` per byte; `err` flags a missing stop bit.
// `div` is the number of clocks per bit; 0 means the CLKS_PER_BIT parameter.
`timescale 1ns/1ps
module uno_uart_rx #(parameter CLKS_PER_BIT = 868) (
    input  wire       clk,
    input  wire       rst,
    input  wire       rxd,
    input  wire [15:0] div,
    output reg        valid,
    output reg  [7:0] data,
    output reg        err
);
    reg [1:0]  sync;
    reg [15:0] count;
    reg [3:0]  bit_index;      // 0 = start bit, 1..8 = data, 9 = stop
    reg        busy;
    reg        hold;           // after a framing error: wait for the line to go idle again
    wire       rx = sync[1];
    wire [15:0] want = div == 16'd0 ? CLKS_PER_BIT[15:0] : div;
    // Never a zero bit time: `cpb - 1` and `cpb >> 1` below would make a byte take 65535 clocks
    // instead of one, the same guard as the transmitter.
    wire [15:0] cpb = want == 16'd0 ? 16'd1 : want;

    always @(posedge clk) begin
        sync  <= {sync[0], rxd};
        valid <= 1'b0;
        if (rst) begin
            sync <= 2'b11; busy <= 1'b0; hold <= 1'b0; count <= 0; bit_index <= 0; err <= 1'b0; data <= 8'd0;
        end else if (hold) begin
            if (rx) hold <= 1'b0;                  // a break is one error, not a stream of them
        end else if (!busy) begin
            if (!rx) begin                         // falling edge: sample in the middle of each bit
                busy <= 1'b1; count <= cpb >> 1; bit_index <= 0;
            end
        end else if (count != 0) begin
            count <= count - 1'b1;
        end else begin
            count <= cpb - 16'd1;
            if (bit_index == 0) begin
                if (rx) busy <= 1'b0;              // glitch, not a start bit
                else bit_index <= 4'd1;
            end else if (bit_index <= 8) begin
                data <= {rx, data[7:1]};           // least significant bit first
                bit_index <= bit_index + 1'b1;
            end else begin
                valid <= 1'b1; err <= !rx; busy <= 1'b0; hold <= !rx;
            end
        end
    end
endmodule
