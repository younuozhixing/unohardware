// Top level of the UNO capture FPGA: the SPI slave in front of the register block and event queue.
//
// The ports are the board's pins, named as the logic sees them; capture-board/uno_capture.xdc maps
// each one to its ball. GPIO and the three I2C buses are real bidirectional pads, so they are inout
// here and the tristate is done at this level. The sensor SPI ports are master outputs built from
// the sensor SPI cores: SCLK, MOSI and CS_N are always driven, MISO is always an input.
//
// The board has no reset pin: reset comes from the FPGA's own power-on state plus an optional
// external `rst`, and reaches the logic through a synchroniser (assert at once, release in step).
`timescale 1ns/1ps
`include "uno_regs.vh"
module uno_top #(
    parameter CLK_HZ       = 25_000_000,      // the TCXO on CLK25_TCXO (Y1, ball P17, MRCC in bank 14)
    parameter FIFO_DEPTH   = EVT_QUEUE,       // from the driver's header, not a second literal
    parameter SCLK_DIV     = 25,              // sensor SPI clock = clk / SCLK_DIV
    // The testbench shortens these two so a simulation stays short; 0 means "derive from CLK_HZ".
    parameter CLKS_PER_BIT_OVERRIDE = 0,
    parameter PPS_TIMEOUT_OVERRIDE  = 0
) (
    input  wire        clk,
    input  wire        rst,
    input  wire        spi_sclk,
    input  wire        spi_cs_n,
    input  wire        spi_mosi,
    output wire        spi_miso,
    output wire        host_irq_n,
    input  wire [7:0]  uart_rxd,
    output wire [7:0]  uart_txd,
    output wire [3:0]  rs485_de,         // RS-485 driver enables of UART 4-7
    input  wire [9:0]  can_rxd,
    output wire [9:0]  can_txd,
    output wire        imu0_sclk,        // SPI master to the on-board ICM-45686
    output wire        imu0_mosi,
    output wire        imu0_cs_n,
    input  wire        imu0_miso,
    output wire        imu1_sclk_scl,    // SPI master to the IMU on J3
    output wire        imu1_mosi_sda,
    output wire        imu1_cs_txd,
    input  wire        imu1_miso_rxd,
    inout  wire [7:0]  gpio,             // one pad per line; output enable and level from the logic
    input  wire [11:0] frame_start,
    input  wire [11:0] us_echo,
    output wire [11:0] us_trig,
    inout  wire        i2c0_scl,
    inout  wire        i2c0_sda,
    inout  wire        i2c1_scl,
    inout  wire        i2c1_sda,
    inout  wire        i2c2_scl,         // the on-board sensor bus: magnetometer and barometer
    inout  wire        i2c2_sda,
    input  wire        sens_fault_n,
    input  wire        adp_prsnt_n,
    input  wire        pps_in,
    output wire        pps_out,
    output wire        led_status,
    input  wire [3:0]  sens_int,         // IMU0_INT1, MAG_INT, BARO_INT, IMU1_INT
    output wire        imu0_clkin,
    output wire        imu1_sync,
    output wire        sens_en,
    output wire        can_stb_a,
    output wire        can_stb_b,
    output wire        cam_rst_n,
    output wire        cam_fsync
);
    wire [11:0]  bus_addr;
    wire [31:0]  bus_wdata, bus_rdata;
    wire [639:0] evt_q;
    wire         bus_wr, bus_rd, evt_pop, evt_avail, irq;
    wire [7:0]   gpio_in, gpio_out, gpio_oe;
    wire [2:0]   i2c_scl_in, i2c_sda_in, i2c_scl_out, i2c_sda_out;
    assign host_irq_n = !irq;

    // ---- pads ----
    assign gpio = gpio_oe ? gpio_out : 8'hzz;
    assign gpio_in = gpio;
    assign i2c0_scl = i2c_scl_out[0] ? 1'bz : 1'b0;       // the logic's 1 means "released"
    assign i2c0_sda = i2c_sda_out[0] ? 1'bz : 1'b0;
    assign i2c1_scl = i2c_scl_out[1] ? 1'bz : 1'b0;
    assign i2c1_sda = i2c_sda_out[1] ? 1'bz : 1'b0;
    assign i2c2_scl = i2c_scl_out[2] ? 1'bz : 1'b0;
    assign i2c2_sda = i2c_sda_out[2] ? 1'bz : 1'b0;
    assign i2c_scl_in = {i2c2_scl, i2c1_scl, i2c0_scl};
    assign i2c_sda_in = {i2c2_sda, i2c1_sda, i2c0_sda};

    // ---- reset: power-on counter, then assert now and release synchronously ----
    reg [7:0]  por_cnt = 8'd0;
    reg [1:0]  rst_sync = 2'b11;
    wire       por_done = &por_cnt;                        // high 256 clocks after configuration
    always @(posedge clk) if (!por_done) por_cnt <= por_cnt + 1'b1;
    // The asynchronous reset is one signal. A tool that maps the flop to a primitive with a single
    // set/reset pin (yosys synth_xilinx, the open 7-series flow) cannot take `rst || !por_done` in the
    // sensitivity list; por_done only ever rises, once, so the OR cannot pulse it low by accident.
    wire       rst_async = rst | ~por_done;                // held while configured or counting
    always @(posedge clk or posedge rst_async) begin
        if (rst_async) rst_sync <= 2'b11;
        else rst_sync <= {rst_sync[0], 1'b0};              // release two clocks after the count
    end
    wire rst_i = rst_sync[1];

    uno_spi spi (.clk(clk), .rst(rst_i), .spi_sclk(spi_sclk), .spi_cs_n(spi_cs_n), .spi_mosi(spi_mosi),
        .spi_miso(spi_miso), .bus_addr(bus_addr), .bus_wr(bus_wr), .bus_rd(bus_rd), .bus_wdata(bus_wdata),
        .bus_rdata(bus_rdata), .evt_pop(evt_pop), .evt_q(evt_q), .evt_avail(evt_avail));

    uno_core #(.CLK_HZ(CLK_HZ), .FIFO_DEPTH(FIFO_DEPTH), .SCLK_DIV(SCLK_DIV),
               .CLKS_PER_BIT_OVERRIDE(CLKS_PER_BIT_OVERRIDE), .PPS_TIMEOUT_OVERRIDE(PPS_TIMEOUT_OVERRIDE)) core (
        .clk(clk), .rst(rst_i), .bus_addr(bus_addr), .bus_wr(bus_wr), .bus_rd(bus_rd), .bus_wdata(bus_wdata),
        .bus_rdata(bus_rdata), .irq(irq), .uart_rxd(uart_rxd), .uart_txd(uart_txd), .rs485_de(rs485_de), .can_rxd(can_rxd), .can_txd(can_txd),
        .imu0_sclk(imu0_sclk), .imu0_mosi(imu0_mosi), .imu0_cs_n(imu0_cs_n), .imu0_miso(imu0_miso),
        .imu1_sclk_scl(imu1_sclk_scl), .imu1_mosi_sda(imu1_mosi_sda), .imu1_cs_txd(imu1_cs_txd),
        .imu1_miso_rxd(imu1_miso_rxd),
        .gpio_in(gpio_in), .gpio_out(gpio_out), .gpio_oe(gpio_oe), .frame_start(frame_start),
        .us_echo(us_echo), .us_trig(us_trig), .i2c_scl_in(i2c_scl_in), .i2c_sda_in(i2c_sda_in),
        .i2c_scl_out(i2c_scl_out), .i2c_sda_out(i2c_sda_out),
        .sens_fault_n(sens_fault_n), .adp_prsnt_n(adp_prsnt_n), .pps_in(pps_in), .pps_out(pps_out), .led_status(led_status), .sens_int(sens_int),
        .imu0_clkin(imu0_clkin), .imu1_sync(imu1_sync), .sens_en(sens_en),
        .can_stb_a(can_stb_a), .can_stb_b(can_stb_b), .cam_rst_n(cam_rst_n), .cam_fsync(cam_fsync),
        .evt_pop(evt_pop), .evt_q(evt_q), .evt_avail(evt_avail));
endmodule
