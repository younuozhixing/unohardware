// SPI slave for the UNO capture FPGA: turns the three commands of src/include/uno_capture.h into
// accesses on the register bus and pops of the event queue. SCLK is sampled with the system clock,
// so it must stay below about a fifth of it (20 MHz at 100 MHz).
`timescale 1ns/1ps
module uno_spi (
    input  wire         clk,
    input  wire         rst,
    input  wire         spi_sclk,
    input  wire         spi_cs_n,
    input  wire         spi_mosi,
    output reg          spi_miso,
    output reg  [11:0]  bus_addr,
    output reg          bus_wr,
    output reg          bus_rd,
    output reg  [31:0]  bus_wdata,
    input  wire [31:0]  bus_rdata,
    output reg          evt_pop,
    input  wire [639:0] evt_q,
    input  wire         evt_avail
);
`include "uno_regs.vh"
    reg [2:0]   sclk_s, cs_s;
    reg [1:0]   mosi_s;
    reg [2:0]   bit_cnt;
    reg [3:0]   byte_cnt;                  // saturates: only the first bytes of a command are special
    reg [6:0]   idx;                       // byte within the current record
    reg [7:0]   rx, cmd, tx_next, tx_shift, value;
    reg [639:0] rec, r;
    wire        rise = sclk_s[2:1] == 2'b01, fall = sclk_s[2:1] == 2'b10, active = !cs_s[1];
    wire        is_write = cmd[7], is_events = !cmd[7] && cmd[6];

    always @(posedge clk) begin
        sclk_s <= {sclk_s[1:0], spi_sclk}; cs_s <= {cs_s[1:0], spi_cs_n}; mosi_s <= {mosi_s[0], spi_mosi};
        bus_wr <= 1'b0; bus_rd <= 1'b0; evt_pop <= 1'b0;
        if (rst || !active) begin
            bit_cnt <= 0; byte_cnt <= 0; idx <= 0; tx_next <= 8'd0; spi_miso <= 1'b0; cmd <= 8'd0;
            if (rst) begin sclk_s <= 3'b000; cs_s <= 3'b111; end
        end else begin
            if (rise) begin
                rx <= {rx[6:0], mosi_s[1]};
                if (bit_cnt != 3'd7) bit_cnt <= bit_cnt + 1'b1;
                else begin
                    value = {rx[6:0], mosi_s[1]};
                    bit_cnt <= 0;
                    if (byte_cnt != 4'd15) byte_cnt <= byte_cnt + 1'b1;
                    if (byte_cnt == 0) begin cmd <= value; bus_addr[11:8] <= value[3:0]; end
                    else if (is_events) begin                  // one record after another, low byte first
                        if (idx == 0) begin
                            r = evt_avail ? evt_q : 640'd0;
                            rec <= r; evt_pop <= evt_avail; tx_next <= r[7:0];
                        end else tx_next <= rec[8*idx +: 8];
                        idx <= idx == 7'd79 ? 7'd0 : idx + 1'b1;
                    end else if (byte_cnt == 1) begin
                        bus_addr[7:0] <= value; bus_rd <= !is_write;
                    end else if (is_write) begin
                        bus_wdata <= {bus_wdata[23:0], value};
                        if (byte_cnt == 5) bus_wr <= 1'b1;
                    end else case (byte_cnt)                   // read: the dummy byte gave the bus time to answer
                        2: tx_next <= bus_rdata[31:24];
                        3: tx_next <= bus_rdata[23:16];
                        4: tx_next <= bus_rdata[15:8];
                        5: tx_next <= bus_rdata[7:0];
                        default: tx_next <= 8'd0;
                    endcase
                end
            end
            if (fall) begin
                if (bit_cnt == 0) begin spi_miso <= tx_next[7]; tx_shift <= tx_next; end
                else spi_miso <= tx_shift[3'd7 - bit_cnt];
            end
        end
    end
endmodule
