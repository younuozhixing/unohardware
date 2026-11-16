// SPI master (mode 0) for the two sensor ports of the UNO capture board: the on-board TDK
// ICM-45686 6-axis IMU on IMU0_SCLK/MOSI/MISO/CS_N, and the external IMU on connector J3
// (IMU1_SCLK_SCL / IMU1_MOSI_SDA / IMU1_MISO_RXD / IMU1_CS_TXD).
//
// The host programs one frame: the register byte, then `len` data bytes (tx bytes when `write`,
// zeros when reading). The selected chip select goes low, waits 1 us, the byte clocks go out,
// and the chip select waits 1 us more before it is released. Received data bytes are collected
// in a scratch word and copied to rx once, after the select is released, so the host never reads
// a half-filled word. busy covers the whole frame and falls one clock after the release; a `go`
// while busy is ignored.
//
// SCLK is a register toggled by a counter, never a gated clock, so its period is exactly
// SCLK_DIV clocks. An even SCLK_DIV gives equal halves; an odd one gives 12/13 clocks low/high
// at the board's setting of 25. MOSI is loaded as SCLK falls, so it is stable for the whole low
// phase before the slave reads it on the rising edge.
//
// MISO passes through a two-flop synchroniser and is captured on the clock where SCLK falls,
// i.e. at the end of the bit's high phase, rather than a few clocks earlier at the rising edge.
// With SCLK_DIV = 25 the two points pick the same bit (the bit has been stable for twelve clocks
// by the rising edge), but at the short divider the testbench uses the two clocks of
// synchroniser latency would make a rising-edge sample repeat the previous bit.
//
// `reg` is a Verilog keyword, so that port is spelled with the escaped identifier \reg in the
// declaration and in instantiations; its name and position are unchanged. `len` is seven bits
// because 64 data bytes do not fit in six; it is clamped to 64.
`timescale 1ns/1ps
module uno_sensor_spi #(
    parameter CLK_HZ   = 25_000_000,   // clk rate, used for the 1 us chip-select setup and hold
    parameter SCLK_DIV = 25            // SCLK = clk / SCLK_DIV, at least 2
) (
    input  wire         clk,
    input  wire         rst,          // synchronous, active high
    input  wire         go,           // one-clock pulse: start the transfer described below
    input  wire         write,        // 1 = write, 0 = read
    input  wire [7:0]   \reg ,        // first byte sent, exactly as given (read bit is the caller's)
    input  wire [6:0]   len,          // data bytes, 1..64; 0 is treated as 1
    input  wire [511:0] tx,           // tx[7:0] is data byte 0, tx[15:8] byte 1, ...
    input  wire         port,         // 0 = on-board IMU0, 1 = external J3
    input  wire         miso,         // raw MISO pin
    output reg  [511:0] rx,           // rx[7:0] = first data byte clocked in
    output reg          busy,         // 1 from go until the last byte is complete
    output reg          sclk,         // SPI mode 0: idle low, changes on the falling edge
    output reg          mosi,
    output reg  [1:0]   cs_n          // cs_n[0] = IMU0, cs_n[1] = J3; idle high
);

    // One microsecond of chip-select setup and hold at the clk pin, and the two halves of an
    // SCLK period. Both counters are eight bits wide, so both must fit in 255.
    localparam [7:0] SETUP_CYC = (CLK_HZ / 1000000) > 0 ? (CLK_HZ / 1000000) : 1;
    localparam [7:0] HALF_LO   = SCLK_DIV / 2;
    localparam [7:0] HALF_HI   = SCLK_DIV - SCLK_DIV / 2;

    localparam [2:0] S_IDLE  = 3'd0,
                     S_SETUP = 3'd1,
                     S_LOW   = 3'd2,
                     S_HIGH  = 3'd3,
                     S_HOLD  = 3'd4,
                     S_DONE  = 3'd5;

    reg [2:0]   state;
    reg [7:0]   cnt;                    // clocks left in the current phase of the frame
    reg [2:0]   bit_idx;                // bit within the byte on MOSI
    reg [6:0]   byte_idx;               // data byte being clocked
    reg [6:0]   nbytes;                 // data bytes asked for, at least 1, at most 64
    reg [7:0]   sh;                     // byte on MOSI, bit 7 first
    reg [7:0]   rxb;                    // bits clocked in, MSB first
    reg [511:0] tx_sh;                  // tx, shifted out one byte per data byte
    reg [511:0] rx_acc;                 // received data bytes, byte k at [8*k +: 8]
    reg         is_data;                // past the register byte
    reg         miso_s1, miso_s2;       // MISO synchroniser

    wire [7:0]  reg_byte = \reg ;
    wire        miso_s   = miso_s2;

    always @(posedge clk) begin
        miso_s1 <= miso;
        miso_s2 <= miso_s1;

        if (rst) begin
            state    <= S_IDLE;
            busy     <= 1'b0;
            sclk     <= 1'b0;
            mosi     <= 1'b0;
            cs_n     <= 2'b11;
            rx       <= 512'd0;
            cnt      <= 8'd0;
            bit_idx  <= 3'd0;
            byte_idx <= 7'd0;
            nbytes   <= 7'd1;
            sh       <= 8'd0;
            rxb      <= 8'd0;
            tx_sh    <= 512'd0;
            rx_acc   <= 512'd0;
            is_data  <= 1'b0;
        end else begin
            case (state)
                // ---- idle: everything parked, waiting for a transfer ----
                S_IDLE: begin
                    sclk <= 1'b0;
                    mosi <= 1'b0;
                    cs_n <= 2'b11;
                    busy <= 1'b0;
                    if (go) begin
                        busy     <= 1'b1;
                        cs_n     <= port ? 2'b01 : 2'b10;   // bit 0 = IMU0, bit 1 = J3
                        sh       <= reg_byte;
                        mosi     <= reg_byte[7];
                        tx_sh    <= write ? tx : 512'd0;
                        nbytes   <= (len == 7'd0) ? 7'd1 : (len > 7'd64 ? 7'd64 : len);
                        rx_acc   <= 512'd0;
                        bit_idx  <= 3'd0;
                        byte_idx <= 7'd0;
                        is_data  <= 1'b0;
                        cnt      <= SETUP_CYC;
                        state    <= S_SETUP;
                    end
                end
                // ---- chip-select setup, MOSI already carries bit 7 ----
                S_SETUP: begin
                    if (cnt == 8'd1) begin
                        cnt   <= HALF_LO;
                        state <= S_LOW;
                    end else begin
                        cnt <= cnt - 8'd1;
                    end
                end
                // ---- low half of a bit; SCLK rises at its end ----
                S_LOW: begin
                    if (cnt == 8'd1) begin
                        sclk  <= 1'b1;
                        cnt   <= HALF_HI;
                        state <= S_HIGH;
                    end else begin
                        cnt <= cnt - 8'd1;
                    end
                end
                // ---- high half of a bit; sample MISO and set the next bit as SCLK falls ----
                S_HIGH: begin
                    if (cnt != 8'd1) begin
                        cnt <= cnt - 8'd1;
                    end else begin
                        sclk <= 1'b0;
                        cnt  <= HALF_LO;
                        rxb  <= {rxb[6:0], miso_s};
                        if (bit_idx != 3'd7) begin
                            // next bit of the same byte
                            bit_idx <= bit_idx + 3'd1;
                            mosi    <= sh[6];
                            sh      <= {sh[6:0], 1'b0};
                            state   <= S_LOW;
                        end else if (!is_data) begin
                            // register byte done: first data byte onto MOSI
                            bit_idx <= 3'd0;
                            is_data <= 1'b1;
                            sh      <= tx_sh[7:0];
                            mosi    <= tx_sh[7];
                            tx_sh   <= tx_sh >> 8;
                            state   <= S_LOW;
                        end else begin
                            // data byte k complete; the last shift is not yet in rxb
                            bit_idx <= 3'd0;
                            rx_acc[8*byte_idx +: 8] <= {rxb[6:0], miso_s};
                            if (byte_idx == nbytes - 7'd1) begin
                                // last data byte: park MOSI and wait out the hold time
                                mosi  <= 1'b0;
                                cnt   <= SETUP_CYC;
                                state <= S_HOLD;
                            end else begin
                                byte_idx <= byte_idx + 7'd1;
                                sh       <= tx_sh[7:0];
                                mosi     <= tx_sh[7];
                                tx_sh    <= tx_sh >> 8;
                                state    <= S_LOW;
                            end
                        end
                    end
                end
                // ---- chip-select hold time, then release the select ----
                S_HOLD: begin
                    if (cnt == 8'd1) begin
                        cs_n  <= 2'b11;
                        state <= S_DONE;
                    end else begin
                        cnt <= cnt - 8'd1;
                    end
                end
                // ---- publish the received word, then fall busy and sit idle ----
                S_DONE: begin
                    rx    <= rx_acc;
                    busy  <= 1'b0;
                    state <= S_IDLE;
                end
                default: begin
                    state <= S_IDLE;
                    cs_n  <= 2'b11;
                    sclk  <= 1'b0;
                    mosi  <= 1'b0;
                    busy  <= 1'b0;
                end
            endcase
        end
    end

endmodule
