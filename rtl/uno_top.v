// Top level of the UNO capture FPGA: the SPI slave in front of the register block and event queue.
`timescale 1ns/1ps
module uno_top #(
    parameter CLKS_PER_BIT = 868,
    parameter PPS_TIMEOUT  = 150000000,
    parameter FIFO_DEPTH   = 256      // UNO_EVT_QUEUE in the driver's header
) (
    input  wire        clk,
    input  wire        rst,
    input  wire        spi_sclk,
    input  wire        spi_cs_n,
    input  wire        spi_mosi,
    output wire        spi_miso,
    output wire        host_irq_n,
    input  wire [7:0]  uart_rxd,
    input  wire [7:0]  gpio_in,
    output wire [7:0]  gpio_out,
    output wire [7:0]  gpio_oe,
    input  wire [11:0] frame_start,
    input  wire [11:0] us_echo,
    input  wire [1:0]  i2c_scl_in,
    input  wire [1:0]  i2c_sda_in,
    output wire [1:0]  i2c_scl_out,
    output wire [1:0]  i2c_sda_out,
    input  wire        sens_fault_n,
    input  wire        adp_prsnt_n,
    input  wire        pps_in,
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
    assign host_irq_n = !irq;

    uno_spi spi (.clk(clk), .rst(rst), .spi_sclk(spi_sclk), .spi_cs_n(spi_cs_n), .spi_mosi(spi_mosi),
        .spi_miso(spi_miso), .bus_addr(bus_addr), .bus_wr(bus_wr), .bus_rd(bus_rd), .bus_wdata(bus_wdata),
        .bus_rdata(bus_rdata), .evt_pop(evt_pop), .evt_q(evt_q), .evt_avail(evt_avail));

    uno_core #(.CLKS_PER_BIT(CLKS_PER_BIT), .PPS_TIMEOUT(PPS_TIMEOUT), .FIFO_DEPTH(FIFO_DEPTH)) core (
        .clk(clk), .rst(rst), .bus_addr(bus_addr), .bus_wr(bus_wr), .bus_rd(bus_rd), .bus_wdata(bus_wdata),
        .bus_rdata(bus_rdata), .irq(irq), .uart_rxd(uart_rxd), .gpio_in(gpio_in), .gpio_out(gpio_out),
        .gpio_oe(gpio_oe), .frame_start(frame_start), .us_echo(us_echo), .i2c_scl_in(i2c_scl_in),
        .i2c_sda_in(i2c_sda_in), .i2c_scl_out(i2c_scl_out), .i2c_sda_out(i2c_sda_out),
        .sens_fault_n(sens_fault_n), .adp_prsnt_n(adp_prsnt_n), .pps_in(pps_in), .sens_en(sens_en),
        .can_stb_a(can_stb_a), .can_stb_b(can_stb_b), .cam_rst_n(cam_rst_n), .cam_fsync(cam_fsync),
        .evt_pop(evt_pop), .evt_q(evt_q), .evt_avail(evt_avail));
endmodule
