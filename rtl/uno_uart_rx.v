// 8N1 UART receiver. One clock of `valid` per byte; `err` flags a missing stop bit.
`timescale 1ns/1ps
module uno_uart_rx #(parameter CLKS_PER_BIT = 868) (
    input  wire       clk,
    input  wire       rst,
    input  wire       rxd,
    output reg        valid,
    output reg  [7:0] data,
    output reg        err
);
    reg [1:0]  sync;
    reg [15:0] count;
    reg [3:0]  bit_index;      // 0 = start bit, 1..8 = data, 9 = stop
    reg        busy;
    wire       rx = sync[1];

    always @(posedge clk) begin
        sync  <= {sync[0], rxd};
        valid <= 1'b0;
        if (rst) begin
            sync <= 2'b11; busy <= 1'b0; count <= 0; bit_index <= 0; err <= 1'b0; data <= 8'd0;
        end else if (!busy) begin
            if (!rx) begin                         // falling edge: sample in the middle of each bit
                busy <= 1'b1; count <= CLKS_PER_BIT / 2; bit_index <= 0;
            end
        end else if (count != 0) begin
            count <= count - 1'b1;
        end else begin
            count <= CLKS_PER_BIT - 1;
            if (bit_index == 0) begin
                if (rx) busy <= 1'b0;              // glitch, not a start bit
                else bit_index <= 4'd1;
            end else if (bit_index <= 8) begin
                data <= {rx, data[7:1]};           // least significant bit first
                bit_index <= bit_index + 1'b1;
            end else begin
                valid <= 1'b1; err <= !rx; busy <= 1'b0;
            end
        end
    end
endmodule
