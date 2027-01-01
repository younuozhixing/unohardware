// UNO capture board: register block, time counter and event sources, as defined by
// src/include/uno_capture.h (the constants come from uno_regs.vh, generated from that header).
//
// Implemented here: identity, interrupts, the nanosecond counter, control and status, GPIO, the
// three bit-banged I2C buses, the event-ring registers, the camera frame-sync generator, the
// ultrasonic trigger generator, and seven event sources: UART receive, CAN receive, GPIO edges,
// camera frame starts, frame-sync pulses, ultrasonic echo times and IMU samples. Each event becomes
// one 80-byte record on evt_*.
//
// Records wait in a queue here until the host reads them over SPI (uno_spi.v, joined in uno_top.v).
//
// UART transmit: one record of up to 64 bytes at a time through REG_TX_*, 8N1 at the channel's bit
// rate (REG_UART_DIV, 115200 after reset) like its receiver, with the RS-485 driver enable of UART 4-7 held for the record.
// CAN transmit: classic data frames through the same REG_TX_* (uno_can_tx.v), on the channels that
// are not listen-only.
// Not implemented: CAN-FD (licensed IP).
`timescale 1ns/1ps
module uno_core #(
    // The capture board's only clock is the 25 MHz TCXO on CLK25_TCXO (Y1, ball P17). The three
    // constants below are derived from it rather than written out, so the time counter, the UART
    // divisor and the PPS timeout cannot drift from the oscillator that actually drives the logic.
    parameter CLK_HZ      = 25_000_000,
    parameter FIFO_DEPTH  = 256,       // records the queue holds; a power of two
    parameter SCLK_DIV    = 25,        // sensor SPI clock = clk / SCLK_DIV
    // The testbench shortens the UART divisor and the PPS timeout so a run stays short.
    parameter CLKS_PER_BIT_OVERRIDE = 0,
    parameter PPS_TIMEOUT_OVERRIDE  = 0
) (
    input  wire         clk,
    input  wire         rst,
    // register bus from the SPI slave: one cycle of read latency
    input  wire [11:0]  bus_addr,
    input  wire         bus_wr,
    input  wire         bus_rd,
    input  wire [31:0]  bus_wdata,
    output reg  [31:0]  bus_rdata,
    output wire         irq,
    // board pins
    input  wire [7:0]   uart_rxd,
    output wire [7:0]   uart_txd,      // UART transmit lines, idle high; driven by uno_uart_tx
    output wire [3:0]   rs485_de,      // UART 4-7 are RS-485 half duplex: high drives the bus (and turns the
                                       // receiver off, DE and RE# being one net), for exactly one record
    input  wire [9:0]   can_rxd,
    output wire [9:0]   can_txd,
    input  wire         imu0_miso,     // on-board ICM-45686
    input  wire         imu1_miso_rxd, // external IMU on J3
    output wire         imu0_sclk,
    output wire         imu0_mosi,
    output wire         imu0_cs_n,
    output wire         imu1_sclk_scl,
    output wire         imu1_mosi_sda,
    output wire         imu1_cs_txd,
    input  wire [7:0]   gpio_in,
    output reg  [7:0]   gpio_out,
    output reg  [7:0]   gpio_oe,
    input  wire [11:0]  frame_start,   // one pulse per frame from each camera's CSI-2 receiver.
                                       // The board carries one shared CAM_FSYNC_INT pad, not twelve:
                                       // per-camera frame starts need a pin on each deserializer, which
                                       // J2 does not yet bring out (see audit.md, open items).
    input  wire [11:0]  us_echo,
    output reg  [11:0]  us_trig,       // trigger pulse to each ultrasonic, width from UNO_REG_US_WIDTH
    input  wire [2:0]   i2c_scl_in,    // bus 0 and 1 to the cameras, 2 to the on-board sensor bus
    input  wire [2:0]   i2c_sda_in,
    output wire [2:0]   i2c_scl_out,   // 1 = released, 0 = driven low
    output wire [2:0]   i2c_sda_out,
    input  wire         sens_fault_n,
    input  wire         adp_prsnt_n,
    input  wire         pps_in,
    output wire         pps_out,       // one 100 ms pulse per second of this board's time counter
    output wire         led_status,    // D20, from UNO_CTRL_LED
    input  wire [3:0]   sens_int,      // IMU0_INT1, MAG_INT, BARO_INT, IMU1_INT: read as they are
    output wire         imu0_clkin,    // held low: the ICM-45686 runs on its own oscillator
    output wire         imu1_sync,     // held low: no sync pulse to the J3 IMU yet
    output wire         sens_en,
    output wire         can_stb_a,
    output wire         can_stb_b,
    output wire         cam_rst_n,
    output reg          cam_fsync,     // frame-sync pulse to every camera, 100 us wide
    // event queue to the SPI slave
    input  wire         evt_pop,
    output wire [639:0] evt_q,         // struct uno_event at the head of the queue, byte 0 in bits 7:0
    output wire         evt_avail
);
`include "uno_regs.vh"
    localparam NS_PER_TICK  = 1_000_000_000 / CLK_HZ;                        // ns per clock: 40 at 25 MHz
    localparam CLKS_PER_BIT = CLKS_PER_BIT_OVERRIDE != 0 ? CLKS_PER_BIT_OVERRIDE : CLK_HZ / 115200;
    localparam PPS_TIMEOUT  = PPS_TIMEOUT_OVERRIDE != 0 ? PPS_TIMEOUT_OVERRIDE : CLK_HZ * 3 / 2;
    localparam NUART = 8, NCAN = 10, NCAM = 12, NUS = 12, NIMU = 2;
    localparam NSRC = NUART + NCAN + NCAM + NUS + NIMU + 1 + 1;   // one pending slot per source
    localparam UART_SLOT = 0, CAN_SLOT = NUART, CAM_SLOT = NUART + NCAN,
               US_SLOT = CAM_SLOT + NCAM, IMU_SLOT = US_SLOT + NUS,
               GPIO_SLOT = IMU_SLOT + NIMU, SYNC_SLOT = NSRC - 1;

    // ---- time ----
    reg [63:0] time_ns;
    reg [31:0] time_hi_latch;
    always @(posedge clk) time_ns <= rst ? 64'd0 : time_ns + NS_PER_TICK;

    // ---- registers ----
    reg [4:0]  ctrl;
    reg [1:0]  irq_status, irq_enable;
    reg [1:0]  i2c_reg [0:2];
    reg [31:0] evt_dropped;
    reg [31:0] fsync_period, fsync_age, fsync_count;
    reg [31:0] us_period, us_age, us_width, us_left;
    reg [11:0] us_mask, us_burst;
    reg [31:0] can_timing;
    reg [9:0]  can_mask, can_listen;
    reg [7:0]  tx_flags;
    reg        can_fail;             // the last record handed over was not sent
    // sensor SPI: one transfer descriptor, used by the one-shot trigger and by the automatic poll
    reg [1:0]  imu_port;
    reg        imu_write, imu_go_pulse;
    reg [6:0]  imu_len;               // 64 needs seven bits
    reg [7:0]  imu_addr;
    reg [31:0] imu_poll, imu_poll_age;
    reg [511:0] imu_tx_r [0:1];
    reg [511:0] imu_rx_r [0:1];
    reg [1:0]  imu_done;
    reg        evt_run;
    // UART transmit: one descriptor
    reg [7:0]  tx_source, tx_channel, tx_len;
    reg [31:0] tx_id;
    reg [511:0] tx_data_buf;
    reg        tx_go;
    reg        tx_active;          // the sequencer is feeding bytes of one record to a UART
    reg [6:0]  tx_pos;             // next byte of the record to hand to the UART
    reg        tx_sent;            // a byte was handed over and the transmitter has not raised busy yet
    assign sens_en   = ctrl[0];
    assign can_stb_a = ctrl[1];
    assign can_stb_b = ctrl[2];
    assign cam_rst_n = ctrl[3];
    assign led_status = ctrl[4];
    assign imu0_clkin = 1'b0;
    assign imu1_sync = 1'b0;
    reg [31:0] pps_cnt;
    assign pps_out = pps_cnt < CLK_HZ / 10;
    always @(posedge clk) pps_cnt <= rst || pps_cnt == CLK_HZ - 1 ? 32'd0 : pps_cnt + 1'b1;
    reg [3:0]  si_s0, si_s1;
    always @(posedge clk) begin si_s0 <= sens_int; si_s1 <= si_s0; end
    assign i2c_scl_out = {i2c_reg[2][0], i2c_reg[1][0], i2c_reg[0][0]};
    assign i2c_sda_out = {i2c_reg[2][1], i2c_reg[1][1], i2c_reg[0][1]};
    assign irq = |(irq_status & irq_enable);

    // ---- synchronisers and edge detectors ----
    // Every board input crosses into this clock domain through two flops. The status pins feed the
    // register block and the adapter card is read once at probe, so an unsynchronised sample there
    // would decide "no card" on a single metastable read.
    reg [7:0]  gpio_s0, gpio_s1, gpio_s2;
    reg [11:0] fs_s0, fs_s1, fs_s2, us_s0, us_s1, us_s2;
    reg [2:0]  pps_s;
    reg [1:0]  sens_s, adp_s, scl0_s, sda0_s, scl1_s, sda1_s, scl2_s, sda2_s;
    reg [31:0] pps_age;
    wire       pps_lock = pps_age < PPS_TIMEOUT;
    // The three status bits of UNO_REG_STATUS, which the fault interrupt watches for changes.
    wire [2:0] status_all = {pps_lock, !adp_s[1], !sens_s[1]};
    reg  [2:0] status_seen;
    reg  [2:0] settle;                      // clocks after reset before the fault watch starts
    always @(posedge clk) begin
        gpio_s0 <= gpio_in; gpio_s1 <= gpio_s0; gpio_s2 <= gpio_s1;
        fs_s0 <= frame_start; fs_s1 <= fs_s0; fs_s2 <= fs_s1;
        us_s0 <= us_echo; us_s1 <= us_s0; us_s2 <= us_s1;
        pps_s <= {pps_s[1:0], pps_in};
        sens_s <= {sens_s[0], sens_fault_n};  adp_s <= {adp_s[0], adp_prsnt_n};
        scl0_s <= {scl0_s[0], i2c_scl_in[0]}; sda0_s <= {sda0_s[0], i2c_sda_in[0]};
        scl1_s <= {scl1_s[0], i2c_scl_in[1]}; sda1_s <= {sda1_s[0], i2c_sda_in[1]};
        scl2_s <= {scl2_s[0], i2c_scl_in[2]}; sda2_s <= {sda2_s[0], i2c_sda_in[2]};
        if (rst) begin
            pps_age <= PPS_TIMEOUT; sens_s <= 2'b11; adp_s <= 2'b11; status_seen <= 3'b000;
            settle <= 3'd0;
        end else begin
            if (settle != 3'd7) settle <= settle + 1'b1;   // let the synchronisers fill
            status_seen <= status_all;
            if (pps_s[1] && !pps_s[2]) pps_age <= 32'd0;
            else if (pps_age < PPS_TIMEOUT) pps_age <= pps_age + 1'b1;
        end
    end

    // ---- UART receivers ----
    reg [15:0] uart_div [0:NUART-1];   // clocks per bit, per channel: UNO_REG_UART_DIV
    wire [NUART-1:0]   uart_valid, uart_err;
    wire [8*NUART-1:0] uart_data;
    genvar g;
    generate for (g = 0; g < NUART; g = g + 1) begin : uart
        uno_uart_rx #(.CLKS_PER_BIT(CLKS_PER_BIT)) rx (.clk(clk), .rst(rst), .rxd(uart_rxd[g]), .div(uart_div[g]),
            .valid(uart_valid[g]), .data(uart_data[8*g +: 8]), .err(uart_err[g]));
    end endgenerate

    // ---- UART transmitters ----
    assign rs485_de = {4{tx_active}} & {tx_channel == 8'd7, tx_channel == 8'd6, tx_channel == 8'd5, tx_channel == 8'd4};
    reg [7:0]          tx_start;
    reg [8*NUART-1:0]  tx_data_r;
    wire [NUART-1:0]   tx_busy;
    generate for (g = 0; g < NUART; g = g + 1) begin : uarttx
        uno_uart_tx #(.CLKS_PER_BIT(CLKS_PER_BIT)) tx (.clk(clk), .rst(rst),
            .start(tx_start[g]), .data(tx_data_r[8*g +: 8]), .div(uart_div[g]),
            .txd(uart_txd[g]), .busy(tx_busy[g]));
    end endgenerate

    // ---- CAN receivers: one per transceiver, classic frames ----
    wire [NCAN-1:0]     can_frame, can_ext, can_err;
    wire [29*NCAN-1:0]  can_id;
    wire [8*NCAN-1:0]   can_len;
    wire [64*NCAN-1:0]  can_data;
    wire [4*NCAN-1:0]   can_dlc;
    wire [NCAN-1:0]     can_rx_txd, can_tx_txd, can_tx_busy, can_tx_sending, can_tx_mine, can_tx_done, can_tx_ok;
    reg  [NCAN-1:0]     can_tx_start;
    generate for (g = 0; g < NCAN; g = g + 1) begin : can
        uno_can_rx #(.CLK_HZ(CLK_HZ)) rx (.clk(clk), .rst(rst),
            .enable(can_timing[31] && can_mask[g]), .bit_clks(can_timing[15:0]),
            .rxd(can_rxd[g]), .frame(can_frame[g]), .id(can_id[29*g +: 29]), .ext(can_ext[g]),
            .dlc(can_dlc[4*g +: 4]), .len(can_len[8*g +: 8]), .data(can_data[64*g +: 64]),
            .err(can_err[g]), .tx_dom(), .txd(can_rx_txd[g]));
        uno_can_tx #(.CLK_HZ(CLK_HZ)) tx (.clk(clk), .rst(rst),
            .enable(can_timing[31] && can_mask[g] && !can_listen[g]), .bit_clks(can_timing[15:0]),
            .rxd(can_rxd[g]), .start(can_tx_start[g]), .id(tx_id[28:0]), .ext(tx_flags[0]),
            .dlc(tx_len[3:0]), .data(tx_data_buf[63:0]), .txd(can_tx_txd[g]), .busy(can_tx_busy[g]),
            .sending(can_tx_sending[g]), .mine(can_tx_mine[g]), .done(can_tx_done[g]), .ok(can_tx_ok[g]));
        // A listening channel drives nothing. A node acknowledges other nodes' frames through its
        // receiver, but not its own: while it sends, the line is the transmitter's alone, or a
        // frame nobody else hears would count as acknowledged.
        assign can_txd[g] = can_listen[g] ? 1'b1 : can_tx_sending[g] ? can_tx_txd[g] : can_rx_txd[g];
    end endgenerate

    // ---- sensor SPI masters: on-board IMU (port 0) and the J3 IMU (port 1) ----
    reg  [1:0]    imu_go;
    wire [511:0]  imu0_rx, imu1_rx;
    wire          imu0_busy, imu1_busy;
    wire [1:0]    imu0_cs, imu1_cs;
    wire          imu0_sclk_w, imu0_mosi_w, imu1_sclk_w, imu1_mosi_w;
    assign imu0_sclk = imu0_sclk_w; assign imu0_mosi = imu0_mosi_w; assign imu0_cs_n = imu0_cs[0];
    assign imu1_sclk_scl = imu1_sclk_w; assign imu1_mosi_sda = imu1_mosi_w;
    assign imu1_cs_txd = imu1_cs[1];
    wire imu_busy_any = imu0_busy | imu1_busy;
    uno_sensor_spi #(.CLK_HZ(CLK_HZ), .SCLK_DIV(SCLK_DIV)) spi0 (
        .clk(clk), .rst(rst), .go(imu_go[0]), .write(imu_write), .\reg (imu_addr), .len(imu_len),
        .tx(imu_tx_r[0]), .port(1'b0), .miso(imu0_miso), .rx(imu0_rx), .busy(imu0_busy),
        .sclk(imu0_sclk_w), .mosi(imu0_mosi_w), .cs_n(imu0_cs));
    uno_sensor_spi #(.CLK_HZ(CLK_HZ), .SCLK_DIV(SCLK_DIV)) spi1 (
        .clk(clk), .rst(rst), .go(imu_go[1]), .write(imu_write), .\reg (imu_addr), .len(imu_len),
        .tx(imu_tx_r[1]), .port(1'b1), .miso(imu1_miso_rxd), .rx(imu1_rx), .busy(imu1_busy),
        .sclk(imu1_sclk_w), .mosi(imu1_mosi_w), .cs_n(imu1_cs));
    // The automatic poll asks for the same descriptor again, on the port the descriptor names. It
    // waits while a transfer runs or while the previous IMU record is still queued, so the receive
    // register is not overwritten before the record that carries it is emitted.
    // One request at a time. `imu_go_pulse` is the register write; `imu_req` is the poll asking for
    // another transfer. Both are consumed here and nowhere else, so `imu_go` has one driver.
    reg imu_req;
    always @(posedge clk) begin
        if (rst) imu_go <= 2'b00;
        else begin
            imu_go <= 2'b00;
            if (imu_go_pulse || imu_req)
                imu_go[imu_port] <= 1'b1;
        end
    end

    // ---- pending events, one slot per source ----
    reg [NSRC-1:0] pending;
    reg [63:0]     p_time [0:NSRC-1];
    reg [31:0]     p_id   [0:NSRC-1];
    reg [7:0]      p_len  [0:NSRC-1];
    reg [7:0]      p_flag [0:NSRC-1];
    reg [63:0]     p_data [0:NSRC-1];   // up to eight bytes, p_data[7:0] is data byte 0
    reg [31:0]     frame_count [0:NCAM-1];
    reg [63:0]     echo_start  [0:NUS-1];
    reg [5:0]      pick;
    reg            found;
    reg [7:0]      src, chan, len;
    reg [31:0]     lost;
    localparam AW = $clog2(FIFO_DEPTH);
    reg [639:0]    fifo [0:FIFO_DEPTH-1];
    reg [AW-1:0]   fifo_wr, fifo_rd;
    reg [AW:0]     level;
    reg            push;
    reg [1:0]      imu_busy_d;
    reg [NIMU-1:0] imu_pend;          // a received sample waiting to become a record
    wire           pop = evt_pop && level != 0;
    assign evt_q = fifo[fifo_rd];
    assign evt_avail = level != 0;
    integer        i, j;

    // A record with a byte string: the sources that carry more than one byte (CAN) use this.
    task postb(input integer slot, input [31:0] id, input [7:0] n, input [63:0] d, input [7:0] flags);
        begin
            if (pending[slot]) lost = lost + 1;   // the previous event of this source was not taken yet
            pending[slot] = 1'b1;
            p_time[slot] = time_ns; p_id[slot] = id; p_flag[slot] = flags;
            p_len[slot] = n; p_data[slot] = d;
        end
    endtask

    // A record whose payload stays in the IMU receive register until it is emitted.
    task posti(input integer slot, input [7:0] n);
        begin
            if (pending[slot]) lost = lost + 1;
            pending[slot] = 1'b1;
            p_time[slot] = time_ns; p_id[slot] = 32'd0; p_flag[slot] = 8'd0;
            p_len[slot] = n; p_data[slot] = 64'd0;
        end
    endtask

    // A record with no data at all (frame start, frame sync, GPIO, ultrasonic echo).
    task postecho(input integer slot, input [31:0] id);
        begin
            if (pending[slot]) lost = lost + 1;
            pending[slot] = 1'b1;
            p_time[slot] = time_ns; p_id[slot] = id; p_flag[slot] = 8'd0;
            p_len[slot] = 8'd0; p_data[slot] = 64'd0;
        end
    endtask

    // 1 = the slot's payload is the IMU receive register rather than p_data. The payload is chosen
    // procedurally, where it is used: a continuous assign on `pick` would race the blocking
    // assignment of `pick` earlier in the same always block and could emit the previous source's
    // bytes.
    reg [511:0] emit_data;

    always @(posedge clk) begin
        lost = 0;
        if (rst) begin
            pending = {NSRC{1'b0}}; fifo_wr <= 0; fifo_rd <= 0; level <= 0; evt_dropped <= 0; irq_status <= 0;
            for (i = 0; i < NCAM; i = i + 1) frame_count[i] <= 0;
            fsync_age <= 0; fsync_count <= 0; cam_fsync <= 1'b0;
            us_age <= 0; us_left <= 0; us_burst <= 0;
            imu_poll_age <= 0; imu_rx_r[0] <= 0; imu_rx_r[1] <= 0; imu_done <= 0; imu_busy_d <= 0;
            imu_pend <= 2'd0; imu_req <= 1'b0;
        end else begin
            // sources
            for (i = 0; i < NUART; i = i + 1)
                if (uart_valid[i]) begin
                    if (pending[i]) lost = lost + 1;
                    pending[i] = 1'b1; p_time[i] = time_ns; p_id[i] = 32'd0;
                    p_len[i] = 8'd1; p_data[i] = {56'd0, uart_data[8*i +: 8]};
                    p_flag[i] = uart_err[i] ? FLAG_ERROR : 8'd0;
                end
            if (gpio_s1 != gpio_s2) postecho(GPIO_SLOT, {24'd0, gpio_s1});
            for (i = 0; i < NCAM; i = i + 1)
                if (fs_s1[i] && !fs_s2[i]) begin
                    postecho(CAM_SLOT + i, frame_count[i]);
                    frame_count[i] <= frame_count[i] + 1'b1;
                end
            for (i = 0; i < NUS; i = i + 1) begin
                if (us_s1[i] && !us_s2[i]) echo_start[i] <= time_ns;
                if (!us_s1[i] && us_s2[i]) postecho(US_SLOT + i, time_ns[31:0] - echo_start[i][31:0]);
            end
            // CAN: a received classic frame, id and up to eight payload bytes. The channel's own frame
            // is recorded only if it was acknowledged (the transmitter is still on its last bits);
            // one that nobody acknowledged reads as a good frame to the receiver and is left out.
            for (i = 0; i < NCAN; i = i + 1)
                if (can_frame[i] && !(can_tx_mine[i] && !can_tx_sending[i])) postb(CAN_SLOT + i, {{3{1'b0}}, can_id[29*i +: 29]}, can_len[8*i +: 8],
                                        can_data[64*i +: 64], {4'd0, can_tx_sending[i], 2'd0, can_ext[i]});
            // IMU: a read transfer finished. The bytes are copied into the receive register here and
            // the record is posted on the next clock: the emitter reads imu_rx_r through the pending
            // slot, and a nonblocking write to imu_rx_r in the same clock would still be the old
            // sample when the record is built, so every record would carry the previous one.
            imu_busy_d <= {imu1_busy, imu0_busy};
            for (i = 0; i < NIMU; i = i + 1) begin
                if (imu_busy_d[i] && !(i == 0 ? imu0_busy : imu1_busy)) begin
                    imu_rx_r[i] <= i == 0 ? imu0_rx : imu1_rx;
                    imu_done[i] <= 1'b1;
                    if (!imu_write && imu_len != 7'd0) imu_pend[i] <= 1'b1;
                end
                if (imu_pend[i] && !pending[IMU_SLOT + i]) begin
                    posti(IMU_SLOT + i, imu_len);
                    imu_pend[i] <= 1'b0;
                end
            end
            // automatic poll of the sensor SPI
            if (imu_poll == 0) imu_poll_age <= 0;
            else begin
                if (imu_poll_age + NS_PER_TICK >= imu_poll) imu_poll_age <= 0;
                else imu_poll_age <= imu_poll_age + NS_PER_TICK;
                if (imu_poll_age + NS_PER_TICK >= imu_poll && !imu_write && imu_len != 7'd0 &&
                    !imu_busy_any && !imu_go_pulse && !imu_pend[imu_port] &&
                    !pending[IMU_SLOT + imu_port])
                    imu_req <= 1'b1;
                else imu_req <= 1'b0;
            end
            // ultrasonic triggers: one burst of pulses every us_period, us_width wide
            if (us_period == 0 || us_mask == 0) begin us_age <= 0; us_left <= 0; us_trig <= 12'd0; end
            else if (us_left != 0) begin us_trig <= us_burst; us_left <= us_left - 1'b1; end
            else begin
                us_trig <= 12'd0;
                if (us_age + NS_PER_TICK >= us_period) begin
                    us_age <= 0; us_burst <= us_mask; us_left <= us_width / NS_PER_TICK;
                end else us_age <= us_age + NS_PER_TICK;
            end
            // frame sync: the cameras expose on this edge, so its time is the time of the frame
            if (fsync_period == 0) begin fsync_age <= 0; cam_fsync <= 1'b0; end
            else if (fsync_age + NS_PER_TICK >= fsync_period) begin
                fsync_age <= 0; cam_fsync <= 1'b1; fsync_count <= fsync_count + 1'b1;
                postecho(SYNC_SLOT, fsync_count);
            end else begin
                fsync_age <= fsync_age + NS_PER_TICK;
                if (fsync_age >= 100000 || fsync_age + NS_PER_TICK >= fsync_period / 2) cam_fsync <= 1'b0;
            end
            // write 1 to clear, before the event below can set the bit again
            if (bus_wr && bus_addr == REG_IRQ_STATUS[11:0]) irq_status <= irq_status & ~bus_wdata[1:0];
            // a change of any status bit raises IRQ_FAULT, which the driver's header documents
            else if (settle == 3'd7 && status_all != status_seen) irq_status[1] <= 1'b1;
            // one record per clock into the queue
            push = 1'b0; found = 1'b0; pick = 0;
            for (i = NSRC - 1; i >= 0; i = i - 1)
                if (pending[i]) begin found = 1'b1; pick = i[5:0]; end
            if (found) begin
                pending[pick] = 1'b0;
                if (!evt_run || level == FIFO_DEPTH) lost = lost + 1;
                else begin
                    if (pick < CAN_SLOT)       begin src = SRC_UART;       chan = pick;              end
                    else if (pick < CAM_SLOT)  begin src = SRC_CAN;        chan = pick - CAN_SLOT;   end
                    else if (pick < US_SLOT)   begin src = SRC_FRAME;      chan = pick - CAM_SLOT;   end
                    else if (pick < IMU_SLOT)  begin src = SRC_ULTRASONIC; chan = pick - US_SLOT;    end
                    else if (pick < GPIO_SLOT) begin src = SRC_IMU;        chan = pick - IMU_SLOT;   end
                    else if (pick < SYNC_SLOT) begin src = SRC_GPIO;       chan = 8'd0;              end
                    else                       begin src = SRC_FRAME;      chan = FRAME_SYNC;        end
                    len = p_len[pick];
                    if (pick >= IMU_SLOT && pick < GPIO_SLOT) emit_data = imu_rx_r[pick - IMU_SLOT];
                    else emit_data = {448'd0, p_data[pick]};
                    fifo[fifo_wr] <= {emit_data, p_id[pick], p_flag[pick], len, chan, src, p_time[pick]};
                    fifo_wr <= fifo_wr + 1'b1; push = 1'b1; irq_status[0] <= 1'b1;
                end
            end
            if (pop) fifo_rd <= fifo_rd + 1'b1;
            level <= level + push - pop;
            evt_dropped <= evt_dropped + lost;
        end
    end

    // ---- register bus ----
    always @(posedge clk) begin
        if (rst) begin
            ctrl <= 5'b00110;                       // CAN transceivers in standby, cameras in reset, sensors off
            irq_enable <= 0; gpio_out <= 0; gpio_oe <= 0;
            i2c_reg[0] <= 2'b11; i2c_reg[1] <= 2'b11; i2c_reg[2] <= 2'b11;
            fsync_period <= 0; evt_run <= 1'b0; bus_rdata <= 0; time_hi_latch <= 0;
            us_period <= 0; us_mask <= 12'hfff; us_width <= 32'd10000;
            can_mask <= 10'h3ff; can_timing <= 0; can_listen <= 10'h3ff;
            tx_flags <= 0; can_fail <= 1'b0; can_tx_start <= 0;
            for (j = 0; j < NUART; j = j + 1) uart_div[j] <= CLKS_PER_BIT[15:0];
            imu_port <= 0; imu_write <= 0; imu_len <= 7'd0; imu_addr <= 0; imu_poll <= 0;
            imu_go_pulse <= 0; imu_tx_r[0] <= 0; imu_tx_r[1] <= 0;
            tx_source <= 0; tx_channel <= 0; tx_len <= 0; tx_id <= 0; tx_data_buf <= 0;
            tx_go <= 0; tx_active <= 0; tx_pos <= 0; tx_sent <= 0; tx_start <= 0; tx_data_r <= 0;
        end else begin
            imu_go_pulse <= 1'b0;
            tx_start <= 8'd0;
            // UART transmit sequencer: TX_GO sends tx_len bytes of tx_data_buf on the UART tx_channel.
            // A byte is handed over with a one-clock start pulse, and the next one waits until the
            // transmitter has taken it (busy up) and finished it (busy down): the transmitter raises
            // busy a clock after the pulse, so "not busy" alone would hand over two bytes at once and
            // lose the second. tx_active stays up until the last stop bit is out, which is what
            // REG_TX_GO reads and what holds an RS-485 driver enabled.
            if (tx_go && !tx_active && tx_source == SRC_UART[7:0] && tx_channel < NUART && tx_len != 0 && tx_len <= 64) begin
                tx_active <= 1'b1; tx_pos <= 0; tx_sent <= 1'b0;
            end else if (tx_active) begin
                if (tx_sent) begin
                    if (tx_busy[tx_channel[2:0]]) tx_sent <= 1'b0;
                end else if (!tx_busy[tx_channel[2:0]]) begin
                    if (tx_pos < tx_len) begin
                        tx_start[tx_channel[2:0]] <= 1'b1;
                        tx_data_r[8*tx_channel[2:0] +: 8] <= tx_data_buf[8*tx_pos +: 8];
                        tx_pos <= tx_pos + 1'b1; tx_sent <= 1'b1;
                    end else tx_active <= 1'b0;
                end
            end
            // A CAN record goes to its channel's transmitter, which keeps its own copy of the frame.
            can_tx_start <= {NCAN{1'b0}};
            if (tx_go && !tx_active && tx_source == SRC_CAN[7:0]) begin
                if (tx_channel < NCAN && tx_len <= 8 && !can_tx_busy[tx_channel[3:0]]) begin
                    can_tx_start[tx_channel[3:0]] <= 1'b1; can_fail <= 1'b0;
                end else can_fail <= 1'b1;
            end else if (tx_go && !tx_active)
                can_fail <= !(tx_source == SRC_UART[7:0] && tx_channel < NUART && tx_len != 0 && tx_len <= 64);
            if (|can_tx_done) can_fail <= |(can_tx_done & ~can_tx_ok);
            tx_go <= 1'b0;
            if (bus_wr) case (bus_addr)
                REG_IRQ_ENABLE[11:0]:   irq_enable <= bus_wdata[1:0];
                REG_CTRL[11:0]:         ctrl <= bus_wdata[4:0];
                REG_FSYNC_PERIOD[11:0]: fsync_period <= bus_wdata;
                REG_GPIO_OUT[11:0]:     gpio_out <= bus_wdata[7:0];
                REG_GPIO_OE[11:0]:      gpio_oe <= bus_wdata[7:0];
                REG_I2C0[11:0]:         i2c_reg[0] <= bus_wdata[1:0];
                REG_I2C0[11:0] + 12'd4: i2c_reg[1] <= bus_wdata[1:0];
                REG_I2C0[11:0] + 12'd8: i2c_reg[2] <= bus_wdata[1:0];
                REG_EVT_CTRL[11:0]:     evt_run <= bus_wdata[0];
                REG_US_PERIOD[11:0]:    us_period <= bus_wdata;
                REG_US_MASK[11:0]:      us_mask <= bus_wdata[11:0];
                REG_US_WIDTH[11:0]:     us_width <= bus_wdata;
                REG_CAN_MASK[11:0]:     can_mask <= bus_wdata[9:0];
                REG_CAN_TIMING[11:0]:   can_timing <= {bus_wdata[31], 15'd0, bus_wdata[15:0]};
                REG_IMU_CTRL[11:0]: begin
                    imu_port <= bus_wdata[9:8]; imu_write <= bus_wdata[1];
                    imu_len <= bus_wdata[22:16];
                    if (bus_wdata[0]) begin imu_go_pulse <= 1'b1; imu_done <= 2'b00; end
                end
                REG_IMU_ADDR[11:0]:     imu_addr <= bus_wdata[7:0];
                REG_IMU_POLL[11:0]:     imu_poll <= bus_wdata;
                REG_TX_HDR[11:0]:       {tx_flags, tx_len, tx_channel, tx_source} <= bus_wdata;
                REG_CAN_LISTEN[11:0]:   can_listen <= bus_wdata[9:0];
                REG_TX_ID[11:0]:        tx_id <= bus_wdata;
                REG_TX_GO[11:0]:        if (bus_wdata[0]) tx_go <= 1'b1;
                default:
                    if (bus_addr >= REG_IMU_TX[11:0] && bus_addr < REG_IMU_TX[11:0] + 12'd64)
                        imu_tx_r[imu_port][32 * ((bus_addr - REG_IMU_TX[11:0]) >> 2) +: 32] <= bus_wdata;
                    else if (bus_addr >= REG_TX_DATA[11:0] && bus_addr < REG_TX_DATA[11:0] + 12'd64)
                        tx_data_buf[32 * ((bus_addr - REG_TX_DATA[11:0]) >> 2) +: 32] <= bus_wdata;
                    else if (bus_addr >= REG_UART_DIV0[11:0] && bus_addr < REG_UART_DIV0[11:0] + 12'd32) begin
                        // fewer than eight clocks to a bit cannot be sampled: such a write is ignored
                        if (bus_wdata[15:0] >= UART_DIV_MIN[15:0] && bus_wdata[31:16] == 16'd0)
                            uart_div[(bus_addr - REG_UART_DIV0[11:0]) >> 2] <= bus_wdata[15:0];
                    end
            endcase
            if (bus_rd) begin
                case (bus_addr)
                    REG_ID[11:0]:           bus_rdata <= ID_MAGIC;
                    REG_VERSION[11:0]:      bus_rdata <= {VERSION_MAJOR[15:0], 16'd0};
                    REG_IRQ_STATUS[11:0]:   begin bus_rdata <= {30'd0, irq_status}; end
                    REG_IRQ_ENABLE[11:0]:   bus_rdata <= {30'd0, irq_enable};
                    REG_TIME_LO[11:0]:      begin bus_rdata <= time_ns[31:0]; time_hi_latch <= time_ns[63:32]; end
                    REG_TIME_HI[11:0]:      bus_rdata <= time_hi_latch;
                    REG_CTRL[11:0]:         bus_rdata <= {27'd0, ctrl};
                    REG_SENS_INT[11:0]:     bus_rdata <= {28'd0, si_s1};
                    REG_CAN_LISTEN[11:0]:   bus_rdata <= {22'd0, can_listen};
                    REG_FSYNC_PERIOD[11:0]: bus_rdata <= fsync_period;
                    REG_STATUS[11:0]:       bus_rdata <= {29'd0, status_all};
                    REG_GPIO_IN[11:0]:      bus_rdata <= {24'd0, gpio_s1};
                    REG_GPIO_OUT[11:0]:     bus_rdata <= {24'd0, gpio_out};
                    REG_GPIO_OE[11:0]:      bus_rdata <= {24'd0, gpio_oe};
                    REG_I2C0[11:0]:         bus_rdata <= {22'd0, sda0_s[1], scl0_s[1], 6'd0, i2c_reg[0]};
                    REG_I2C0[11:0] + 12'd4: bus_rdata <= {22'd0, sda1_s[1], scl1_s[1], 6'd0, i2c_reg[1]};
                    REG_I2C0[11:0] + 12'd8: bus_rdata <= {22'd0, sda2_s[1], scl2_s[1], 6'd0, i2c_reg[2]};
                    REG_US_PERIOD[11:0]:    bus_rdata <= us_period;
                    REG_US_MASK[11:0]:      bus_rdata <= {20'd0, us_mask};
                    REG_US_WIDTH[11:0]:     bus_rdata <= us_width;
                    REG_CAN_MASK[11:0]:     bus_rdata <= {22'd0, can_mask};
                    REG_CAN_TIMING[11:0]:   bus_rdata <= {can_timing[31], 15'd0, can_timing[15:0]};
                    REG_IMU_CTRL[11:0]:     begin
                        bus_rdata <= {9'd0, imu_len, 6'd0, imu_port, 5'd0, imu_done, imu_busy_any};
                        imu_done <= 2'b00;
                    end
                    REG_IMU_ADDR[11:0]:     bus_rdata <= {24'd0, imu_addr};
                    REG_IMU_POLL[11:0]:     bus_rdata <= imu_poll;
                    REG_EVT_LEVEL[11:0]:    bus_rdata <= level;
                    REG_EVT_CTRL[11:0]:     bus_rdata <= {31'd0, evt_run};
                    REG_EVT_DROPPED[11:0]:  bus_rdata <= evt_dropped;
                    REG_TX_HDR[11:0]:       bus_rdata <= {tx_flags, tx_len, tx_channel, tx_source};
                    REG_TX_ID[11:0]:        bus_rdata <= tx_id;
                    REG_TX_GO[11:0]:        bus_rdata <= {30'd0, can_fail && !(|can_tx_busy), tx_active | tx_go | (|can_tx_busy) | (|can_tx_start)};
                    default:
                        if (bus_addr >= REG_IMU_RX[11:0] && bus_addr < REG_IMU_RX[11:0] + 12'd64)
                            bus_rdata <= imu_rx_r[imu_port][32 * ((bus_addr - REG_IMU_RX[11:0]) >> 2) +: 32];
                        else if (bus_addr >= REG_TX_DATA[11:0] && bus_addr < REG_TX_DATA[11:0] + 12'd64)
                            bus_rdata <= tx_data_buf[32 * ((bus_addr - REG_TX_DATA[11:0]) >> 2) +: 32];
                        else if (bus_addr >= REG_UART_DIV0[11:0] && bus_addr < REG_UART_DIV0[11:0] + 12'd32)
                            bus_rdata <= {16'd0, uart_div[(bus_addr - REG_UART_DIV0[11:0]) >> 2]};
                        else bus_rdata <= 32'd0;
                endcase
            end
        end
    end
endmodule
