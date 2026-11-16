// SPI slave for the UNO capture FPGA: turns the three commands of src/include/uno_capture.h into
// accesses on the register bus and pops of the event queue. SCLK is sampled with the system clock,
// so it must stay below about a fifth of it (UNO_SPI_MAX_HZ in the driver's header).
//
// MISO is driven combinationally from a shift register that moves on the detected rising edge, so a
// bit is presented a clock or two after the host has sampled the one before it, not a clock or two
// after the falling edge that follows. At clk/5 that leaves most of the high phase as margin; the
// testbench checks the transfer at exactly that ratio.
`timescale 1ns/1ps
module uno_spi (
    input  wire         clk,
    input  wire         rst,
    input  wire         spi_sclk,
    input  wire         spi_cs_n,
    input  wire         spi_mosi,
    output wire         spi_miso,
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
    reg [7:0]   rx, cmd, sh, value, nb;
    reg [639:0] rec;
    reg         held;                      // this record was live in the queue when its first byte was read
    wire        rise = sclk_s[2:1] == 2'b01, active = !cs_s[1];
    wire        is_write = cmd[7], is_events = !cmd[7] && cmd[6];

    // The bit the host is clocking in now is the top of sh; it moves on the edge that ends that bit.
    assign spi_miso = sh[7];

    always @(posedge clk) begin
        sclk_s <= {sclk_s[1:0], spi_sclk}; cs_s <= {cs_s[1:0], spi_cs_n}; mosi_s <= {mosi_s[0], spi_mosi};
        bus_wr <= 1'b0; bus_rd <= 1'b0; evt_pop <= 1'b0;
        if (rst || !active) begin
            bit_cnt <= 0; byte_cnt <= 0; idx <= 0; sh <= 8'd0; cmd <= 8'd0; held <= 1'b0;
            if (rst) begin sclk_s <= 3'b000; cs_s <= 3'b111; end
        end else begin
            if (rise) begin
                rx <= {rx[6:0], mosi_s[1]};
                nb = 8'd0;
                if (bit_cnt != 3'd7) begin
                    bit_cnt <= bit_cnt + 1'b1;
                    sh <= {sh[6:0], 1'b0};
                end else begin
                    // ---- the byte just clocked in is complete: work out the byte to send next ----
                    value = {rx[6:0], mosi_s[1]};
                    bit_cnt <= 0;
                    if (byte_cnt != 4'd15) byte_cnt <= byte_cnt + 1'b1;
                    if (byte_cnt == 0) begin
                        cmd <= value; bus_addr[11:8] <= value[3:0];
                    end else if (is_events) begin              // one record after another, low byte first
                        if (idx == 0) begin
                            rec <= evt_avail ? evt_q : 640'd0;
                            held <= evt_avail;
                            nb = (evt_avail ? evt_q : 640'd0) & 640'hff;
                        end else begin
                            nb = rec[8*idx +: 8];
                            if (idx == 7'd79) begin             // the whole record has been handed over
                                evt_pop <= held;                // pop only now: an aborted read loses nothing
                                held <= 1'b0;
                            end
                        end
                        idx <= idx == 7'd79 ? 7'd0 : idx + 1'b1;
                    end else if (byte_cnt == 1) begin
                        bus_addr[7:0] <= value; bus_rd <= !is_write;
                    end else if (is_write) begin
                        bus_wdata <= {bus_wdata[23:0], value};
                        if (byte_cnt == 5) bus_wr <= 1'b1;
                    end else case (byte_cnt)                   // read: the dummy byte gave the bus time to answer
                        2: nb = bus_rdata[31:24];
                        3: nb = bus_rdata[23:16];
                        4: nb = bus_rdata[15:8];
                        5: nb = bus_rdata[7:0];
                        default: nb = 8'd0;
                    endcase
                    sh <= nb;
                end
            end
        end
    end
endmodule
