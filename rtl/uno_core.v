// UNO capture board: register block, time counter and event sources, as defined by
// src/include/uno_capture.h (the constants come from uno_regs.vh, generated from that header).
//
// Implemented here: identity, interrupts, the nanosecond counter, control and status, GPIO, the two
// bit-banged I2C buses, the event-ring registers, the camera frame-sync generator, and five event
// sources: UART receive, GPIO edges, camera frame starts, frame-sync pulses and ultrasonic echo times. Each event becomes one 80-byte record on evt_*.
//
// Not implemented: the PCIe endpoint and the DMA engine that writes records into host memory (they
// need Lattice's IP and Radiant), CAN-FD (licensed IP), the IMU ports, UART transmit and the CSI-2
// receivers. `bus_*` is what the PCIe wrapper must present for BAR0; `evt_*` is what its DMA engine
// consumes.
`timescale 1ns/1ps
module uno_core #(
    parameter NS_PER_TICK  = 10,       // clock period in ns (100 MHz)
    parameter CLKS_PER_BIT = 868,      // 115200 baud at 100 MHz
    parameter PPS_TIMEOUT  = 150000000 // ticks without a PPS edge before the lock flag drops (1.5 s)
) (
    input  wire         clk,
    input  wire         rst,
    // BAR0 register bus: one cycle of read latency
    input  wire [11:0]  bus_addr,
    input  wire         bus_wr,
    input  wire         bus_rd,
    input  wire [31:0]  bus_wdata,
    output reg  [31:0]  bus_rdata,
    output wire         irq,
    // board pins
    input  wire [7:0]   uart_rxd,
    input  wire [7:0]   gpio_in,
    output reg  [7:0]   gpio_out,
    output reg  [7:0]   gpio_oe,
    input  wire [11:0]  frame_start,   // one pulse per frame from each camera's CSI-2 receiver
    input  wire [11:0]  us_echo,
    input  wire [1:0]   i2c_scl_in,
    input  wire [1:0]   i2c_sda_in,
    output wire [1:0]   i2c_scl_out,   // 1 = released, 0 = driven low
    output wire [1:0]   i2c_sda_out,
    input  wire         sens_fault_n,
    input  wire         adp_prsnt_n,
    input  wire         pps_in,
    output wire         sens_en,
    output wire         can_stb_a,
    output wire         can_stb_b,
    output wire         cam_rst_n,
    output reg          cam_fsync,     // frame-sync pulse to every camera, 100 us wide
    // event records for the DMA engine
    output reg          evt_valid,
    input  wire         evt_ready,
    output reg  [639:0] evt_data,      // struct uno_event, byte 0 in bits 7:0
    output reg  [31:0]  evt_wr,
    output reg  [63:0]  evt_ring_addr,
    output reg  [31:0]  evt_records
);
`include "uno_regs.vh"
    localparam NUART = 8, NCAM = 12, NUS = 12;
    localparam NSRC = NUART + 1 + NCAM + NUS + 1;  // one pending slot per source
    localparam GPIO_SLOT = NUART, CAM_SLOT = NUART + 1, US_SLOT = NUART + 1 + NCAM, SYNC_SLOT = NSRC - 1;

    // ---- time ----
    reg [63:0] time_ns;
    reg [31:0] time_hi_latch;
    always @(posedge clk) time_ns <= rst ? 64'd0 : time_ns + NS_PER_TICK;

    // ---- registers ----
    reg [3:0]  ctrl;
    reg [1:0]  irq_status, irq_enable;
    reg [1:0]  i2c_reg [0:1];
    reg [31:0] evt_rd, evt_dropped;
    reg [31:0] fsync_period, fsync_age, fsync_count;
    reg        evt_run;
    assign sens_en   = ctrl[0];
    assign can_stb_a = ctrl[1];
    assign can_stb_b = ctrl[2];
    assign cam_rst_n = ctrl[3];
    assign i2c_scl_out = {i2c_reg[1][0], i2c_reg[0][0]};
    assign i2c_sda_out = {i2c_reg[1][1], i2c_reg[0][1]};
    assign irq = |(irq_status & irq_enable);

    // ---- synchronisers and edge detectors ----
    reg [7:0]  gpio_s0, gpio_s1, gpio_s2;
    reg [11:0] fs_s0, fs_s1, fs_s2, us_s0, us_s1, us_s2;
    reg [2:0]  pps_s;
    reg [31:0] pps_age;
    wire       pps_lock = pps_age < PPS_TIMEOUT;
    always @(posedge clk) begin
        gpio_s0 <= gpio_in; gpio_s1 <= gpio_s0; gpio_s2 <= gpio_s1;
        fs_s0 <= frame_start; fs_s1 <= fs_s0; fs_s2 <= fs_s1;
        us_s0 <= us_echo; us_s1 <= us_s0; us_s2 <= us_s1;
        pps_s <= {pps_s[1:0], pps_in};
        if (rst) pps_age <= PPS_TIMEOUT;
        else if (pps_s[1] && !pps_s[2]) pps_age <= 32'd0;
        else if (pps_age < PPS_TIMEOUT) pps_age <= pps_age + 1'b1;
    end

    // ---- UART receivers ----
    wire [NUART-1:0]   uart_valid, uart_err;
    wire [8*NUART-1:0] uart_data;
    genvar g;
    generate for (g = 0; g < NUART; g = g + 1) begin : uart
        uno_uart_rx #(.CLKS_PER_BIT(CLKS_PER_BIT)) rx (.clk(clk), .rst(rst), .rxd(uart_rxd[g]),
            .valid(uart_valid[g]), .data(uart_data[8*g +: 8]), .err(uart_err[g]));
    end endgenerate

    // ---- pending events, one slot per source ----
    reg [NSRC-1:0] pending;
    reg [63:0]     p_time [0:NSRC-1];
    reg [31:0]     p_id   [0:NSRC-1];
    reg [7:0]      p_byte [0:NSRC-1];
    reg [7:0]      p_flag [0:NSRC-1];
    reg [31:0]     frame_count [0:NCAM-1];
    reg [63:0]     echo_start  [0:NUS-1];
    reg [5:0]      pick;
    reg            found;
    reg [7:0]      src, chan, len;
    reg [31:0]     lost;
    wire [31:0]    next_wr = (evt_wr + 1'b1) & (evt_records - 1'b1);
    wire           ring_full = next_wr == evt_rd;
    integer        i;

    task post(input integer slot, input [31:0] id, input [7:0] value, input [7:0] flags);
        begin
            if (pending[slot]) lost = lost + 1;        // the previous event of this source was not taken yet
            pending[slot] = 1'b1;
            p_time[slot] = time_ns; p_id[slot] = id; p_byte[slot] = value; p_flag[slot] = flags;
        end
    endtask

    always @(posedge clk) begin
        lost = 0;
        if (rst) begin
            pending = {NSRC{1'b0}}; evt_valid <= 1'b0; evt_wr <= 0; evt_dropped <= 0; irq_status <= 0;
            for (i = 0; i < NCAM; i = i + 1) frame_count[i] <= 0;
            fsync_age <= 0; fsync_count <= 0; cam_fsync <= 1'b0;
        end else begin
            // sources
            for (i = 0; i < NUART; i = i + 1)
                if (uart_valid[i]) post(i, 32'd0, uart_data[8*i +: 8], uart_err[i] ? FLAG_ERROR : 8'd0);
            if (gpio_s1 != gpio_s2) post(GPIO_SLOT, {24'd0, gpio_s1}, 8'd0, 8'd0);
            for (i = 0; i < NCAM; i = i + 1)
                if (fs_s1[i] && !fs_s2[i]) begin
                    post(CAM_SLOT + i, frame_count[i], 8'd0, 8'd0);
                    frame_count[i] <= frame_count[i] + 1'b1;
                end
            for (i = 0; i < NUS; i = i + 1) begin
                if (us_s1[i] && !us_s2[i]) echo_start[i] <= time_ns;
                if (!us_s1[i] && us_s2[i]) post(US_SLOT + i, time_ns[31:0] - echo_start[i][31:0], 8'd0, 8'd0);
            end
            // frame sync: the cameras expose on this edge, so its time is the time of the frame
            if (fsync_period == 0) begin fsync_age <= 0; cam_fsync <= 1'b0; end
            else if (fsync_age + NS_PER_TICK >= fsync_period) begin
                fsync_age <= 0; cam_fsync <= 1'b1; fsync_count <= fsync_count + 1'b1;
                post(SYNC_SLOT, fsync_count, 8'd0, 8'd0);
            end else begin
                fsync_age <= fsync_age + NS_PER_TICK;
                if (fsync_age >= 100000 || fsync_age + NS_PER_TICK >= fsync_period / 2) cam_fsync <= 1'b0;
            end
            // write 1 to clear, before the event below can set the bit again
            if (bus_wr && bus_addr == REG_IRQ_STATUS[11:0]) irq_status <= irq_status & ~bus_wdata[1:0];
            // one record at a time to the DMA engine
            if (evt_valid) begin
                if (evt_ready) begin
                    evt_valid <= 1'b0; evt_wr <= next_wr; irq_status[0] <= 1'b1;
                end
            end else begin
                found = 1'b0; pick = 0;
                for (i = NSRC - 1; i >= 0; i = i - 1)
                    if (pending[i]) begin found = 1'b1; pick = i[5:0]; end
                if (found) begin
                    pending[pick] = 1'b0;
                    if (!evt_run || ring_full) lost = lost + 1;
                    else begin
                        if (pick < GPIO_SLOT)     begin src = SRC_UART; chan = pick; len = 8'd1; end
                        else if (pick < CAM_SLOT) begin src = SRC_GPIO; chan = 8'd0; len = 8'd0; end
                        else if (pick < US_SLOT)  begin src = SRC_FRAME; chan = pick - CAM_SLOT; len = 8'd0; end
                        else if (pick < SYNC_SLOT) begin src = SRC_ULTRASONIC; chan = pick - US_SLOT; len = 8'd0; end
                        else                      begin src = SRC_FRAME; chan = FRAME_SYNC; len = 8'd0; end
                        evt_data <= {504'd0, p_byte[pick], p_id[pick], p_flag[pick], len, chan, src, p_time[pick]};
                        evt_valid <= 1'b1;
                    end
                end
            end
            evt_dropped <= evt_dropped + lost;
        end
    end

    // ---- register bus ----
    always @(posedge clk) begin
        if (rst) begin
            ctrl <= 4'b0110;                       // CAN transceivers in standby, cameras in reset, sensors off
            irq_enable <= 0; gpio_out <= 0; gpio_oe <= 0; i2c_reg[0] <= 2'b11; i2c_reg[1] <= 2'b11;
            fsync_period <= 0; evt_ring_addr <= 0; evt_records <= 32'd1; evt_rd <= 0; evt_run <= 1'b0; bus_rdata <= 0; time_hi_latch <= 0;
        end else begin
            if (bus_wr) case (bus_addr)
                REG_IRQ_ENABLE[11:0]:   irq_enable <= bus_wdata[1:0];
                REG_CTRL[11:0]:         ctrl <= bus_wdata[3:0];
                REG_FSYNC_PERIOD[11:0]: fsync_period <= bus_wdata;
                REG_GPIO_OUT[11:0]:     gpio_out <= bus_wdata[7:0];
                REG_GPIO_OE[11:0]:      gpio_oe <= bus_wdata[7:0];
                REG_I2C0[11:0]:         i2c_reg[0] <= bus_wdata[1:0];
                REG_I2C0[11:0] + 12'd4: i2c_reg[1] <= bus_wdata[1:0];
                REG_EVT_ADDR_LO[11:0]:  evt_ring_addr[31:0] <= bus_wdata;
                REG_EVT_ADDR_HI[11:0]:  evt_ring_addr[63:32] <= bus_wdata;
                REG_EVT_RECORDS[11:0]:  evt_records <= bus_wdata;
                REG_EVT_RD[11:0]:       evt_rd <= bus_wdata;
                REG_EVT_CTRL[11:0]:     evt_run <= bus_wdata[0];
                default: ;
            endcase
            if (bus_rd) begin
                case (bus_addr)
                    REG_ID[11:0]:           bus_rdata <= ID_MAGIC;
                    REG_VERSION[11:0]:      bus_rdata <= {VERSION_MAJOR[15:0], 16'd0};
                    REG_IRQ_STATUS[11:0]:   bus_rdata <= {30'd0, irq_status};
                    REG_IRQ_ENABLE[11:0]:   bus_rdata <= {30'd0, irq_enable};
                    REG_TIME_LO[11:0]:      begin bus_rdata <= time_ns[31:0]; time_hi_latch <= time_ns[63:32]; end
                    REG_TIME_HI[11:0]:      bus_rdata <= time_hi_latch;
                    REG_CTRL[11:0]:         bus_rdata <= {28'd0, ctrl};
                    REG_FSYNC_PERIOD[11:0]: bus_rdata <= fsync_period;
                    REG_STATUS[11:0]:       bus_rdata <= {29'd0, pps_lock, !adp_prsnt_n, !sens_fault_n};
                    REG_GPIO_IN[11:0]:      bus_rdata <= {24'd0, gpio_s1};
                    REG_GPIO_OUT[11:0]:     bus_rdata <= {24'd0, gpio_out};
                    REG_GPIO_OE[11:0]:      bus_rdata <= {24'd0, gpio_oe};
                    REG_I2C0[11:0]:         bus_rdata <= {22'd0, i2c_sda_in[0], i2c_scl_in[0], 6'd0, i2c_reg[0]};
                    REG_I2C0[11:0] + 12'd4: bus_rdata <= {22'd0, i2c_sda_in[1], i2c_scl_in[1], 6'd0, i2c_reg[1]};
                    REG_EVT_ADDR_LO[11:0]:  bus_rdata <= evt_ring_addr[31:0];
                    REG_EVT_ADDR_HI[11:0]:  bus_rdata <= evt_ring_addr[63:32];
                    REG_EVT_RECORDS[11:0]:  bus_rdata <= evt_records;
                    REG_EVT_WR[11:0]:       bus_rdata <= evt_wr;
                    REG_EVT_RD[11:0]:       bus_rdata <= evt_rd;
                    REG_EVT_CTRL[11:0]:     bus_rdata <= {31'd0, evt_run};
                    REG_EVT_DROPPED[11:0]:  bus_rdata <= evt_dropped;
                    default:                bus_rdata <= 32'd0;
                endcase
            end
        end
    end
endmodule
