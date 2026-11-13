// Self-checking testbench for uno_core: drives the register bus the way the Linux driver does and
// checks every record against src/include/uno_capture.h.   make rtl
`timescale 1ns/1ps
module uno_core_tb;
`include "uno_regs.vh"
    localparam CLKS_PER_BIT = 16;
    reg clk = 0, rst = 1;
    always #5 clk = ~clk;                                    // 100 MHz

    reg  [11:0] bus_addr = 0; reg bus_wr = 0, bus_rd = 0; reg [31:0] bus_wdata = 0; wire [31:0] bus_rdata;
    reg  [7:0]  uart_rxd = 8'hff, gpio_in = 0; reg [11:0] frame_start = 0, us_echo = 0;
    reg  [1:0]  i2c_scl_in = 2'b11, i2c_sda_in = 2'b11; reg sens_fault_n = 1, adp_prsnt_n = 1, pps_in = 0;
    wire [7:0]  gpio_out, gpio_oe; wire [1:0] i2c_scl_out, i2c_sda_out;
    wire irq, sens_en, can_stb_a, can_stb_b, cam_rst_n, cam_fsync, evt_valid; wire [639:0] evt_data;
    wire [31:0] evt_wr, evt_records; wire [63:0] evt_ring_addr;
    reg evt_ready = 1;

    uno_core #(.CLKS_PER_BIT(CLKS_PER_BIT), .PPS_TIMEOUT(2000)) dut (.*);

    integer checks = 0, failures = 0, got = 0;
    reg [639:0] rec [0:63];
    always @(posedge clk) if (evt_valid && evt_ready) begin rec[got] = evt_data; got = got + 1; end

    task check(input ok, input [8*48-1:0] what);
        begin checks = checks + 1; if (!ok) begin failures = failures + 1; $display("FAIL: %0s", what); end end
    endtask
    task wr(input [31:0] a, input [31:0] d);
        begin @(posedge clk); bus_addr <= a[11:0]; bus_wdata <= d; bus_wr <= 1; @(posedge clk); bus_wr <= 0; end
    endtask
    reg [31:0] q;
    task rd(input [31:0] a);
        begin @(posedge clk); bus_addr <= a[11:0]; bus_rd <= 1; @(posedge clk); bus_rd <= 0; @(posedge clk); q = bus_rdata; end
    endtask
    task uart_send(input integer ch, input [7:0] b);
        integer k;
        begin
            uart_rxd[ch] = 0; repeat (CLKS_PER_BIT) @(posedge clk);
            for (k = 0; k < 8; k = k + 1) begin uart_rxd[ch] = b[k]; repeat (CLKS_PER_BIT) @(posedge clk); end
            uart_rxd[ch] = 1; repeat (2 * CLKS_PER_BIT) @(posedge clk);
        end
    endtask
    `define SRC(r)  r[71:64]
    `define CHAN(r) r[79:72]
    `define LEN(r)  r[87:80]
    `define ID(r)   r[127:96]
    `define BYTE0(r) r[135:128]
    `define TIME(r) r[63:0]

    reg [63:0] t0, t1;
    integer n0;
    initial begin
        repeat (4) @(posedge clk); rst = 0;

        // identity and reset state
        rd(REG_ID);      check(q == ID_MAGIC, "ID register reads the magic number");
        rd(REG_VERSION); check(q == {VERSION_MAJOR[15:0], 16'd0}, "version register");
        rd(REG_CTRL);    check(q == 32'h6, "reset: CAN in standby, cameras in reset");
        check(can_stb_a && can_stb_b && !cam_rst_n && !sens_en, "reset state of the control pins");
        rd(REG_STATUS);  check(q == 0, "status clear: no card, no fault, no PPS");
        rd(REG_I2C0);    check(q[1:0] == 2'b11 && q[9:8] == 2'b11, "I2C bus 0 released after reset");

        // time counter: 64 bit, low word latches the high word
        rd(REG_TIME_LO); t0 = q; rd(REG_TIME_HI); t0[63:32] = q;
        repeat (50) @(posedge clk);
        rd(REG_TIME_LO); t1 = q; rd(REG_TIME_HI); t1[63:32] = q;
        check(t1 > t0 && (t1 - t0) % 10 == 0 && t1 - t0 >= 500, "time counter counts 10 ns per clock");

        // control, status, GPIO, I2C
        wr(REG_CTRL, CTRL_SENS_EN | CTRL_CAM_RUN);
        @(posedge clk); check(sens_en && cam_rst_n && !can_stb_a && !can_stb_b, "control bits drive their pins");
        adp_prsnt_n = 0; sens_fault_n = 0; rd(REG_STATUS);
        check(q == (STATUS_ADAPTER | STATUS_SENS_FAULT), "status shows adapter card and sensor fault");
        sens_fault_n = 1;
        pps_in = 1; repeat (5) @(posedge clk); pps_in = 0; rd(REG_STATUS);
        check((q & STATUS_PPS_LOCK) != 0, "PPS edge sets the lock flag");
        repeat (2100) @(posedge clk); rd(REG_STATUS);
        check((q & STATUS_PPS_LOCK) == 0, "lock flag drops when PPS stops");
        wr(REG_GPIO_OUT, 32'ha5); wr(REG_GPIO_OE, 32'h0f); @(posedge clk);
        check(gpio_out == 8'ha5 && gpio_oe == 8'h0f, "GPIO output and direction");
        wr(REG_I2C0 + 4, 32'h1); @(posedge clk);
        check(i2c_sda_out == 2'b01 && i2c_scl_out == 2'b11, "I2C bus 1: SDA driven low, SCL released");
        i2c_sda_in = 2'b01; rd(REG_I2C0 + 4); check(q[9] == 0 && q[8] == 1, "I2C bus 1 reads its pins back");
        wr(REG_I2C0 + 4, 32'h3); i2c_sda_in = 2'b11;

        // events are dropped, and counted, while capture is stopped
        uart_send(0, 8'h11); repeat (4) @(posedge clk);
        rd(REG_EVT_DROPPED); check(q == 1 && got == 0, "event dropped and counted while capture is stopped");

        // start capture as the driver does: ring address, size, read pointer, run, interrupt enable
        wr(REG_EVT_ADDR_LO, 32'h1234_5000); wr(REG_EVT_ADDR_HI, 32'h1); wr(REG_EVT_RECORDS, 32'd8);
        wr(REG_EVT_RD, 0); wr(REG_IRQ_ENABLE, IRQ_EVENT); wr(REG_EVT_CTRL, 1);
        check(evt_ring_addr == 64'h1_1234_5000 && evt_records == 8, "ring address and size reach the DMA engine");
        check(!irq, "no interrupt before the first record");

        // UART byte on channel 3
        rd(REG_TIME_LO); t0 = q;
        uart_send(3, 8'ha5); repeat (4) @(posedge clk);
        check(got == 1, "one record for one UART byte");
        check(`SRC(rec[0]) == SRC_UART && `CHAN(rec[0]) == 3 && `LEN(rec[0]) == 1 && `BYTE0(rec[0]) == 8'ha5,
              "UART record: source, channel, length, data");
        check(`TIME(rec[0]) > t0 && `TIME(rec[0]) < t0 + 64'd4000, "UART record carries the time of the byte");
        rd(REG_EVT_WR); check(q == 1, "write pointer advanced");
        check(irq, "interrupt raised for the new record");
        wr(REG_IRQ_STATUS, IRQ_EVENT); @(posedge clk); check(!irq, "write 1 clears the interrupt");
        wr(REG_EVT_RD, 1);

        // camera 11 (12-camera card): two frame starts, numbered 0 and 1
        n0 = got;
        frame_start[11] = 1; repeat (3) @(posedge clk); frame_start[11] = 0; repeat (8) @(posedge clk);
        frame_start[11] = 1; repeat (3) @(posedge clk); frame_start[11] = 0; repeat (8) @(posedge clk);
        check(got == n0 + 2 && `SRC(rec[n0]) == SRC_FRAME && `CHAN(rec[n0]) == 11 && `ID(rec[n0]) == 0
              && `ID(rec[n0 + 1]) == 1, "frame starts of camera 11 are numbered");
        wr(REG_EVT_RD, 3);

        // ultrasonic echo of 10 us on channel 5
        n0 = got;
        us_echo[5] = 1; repeat (1000) @(posedge clk); us_echo[5] = 0; repeat (8) @(posedge clk);
        check(got == n0 + 1 && `SRC(rec[n0]) == SRC_ULTRASONIC && `CHAN(rec[n0]) == 5 && `ID(rec[n0]) == 10000,
              "ultrasonic echo time in nanoseconds");
        wr(REG_EVT_RD, 4);

        // GPIO edge
        n0 = got;
        gpio_in = 8'h81; repeat (8) @(posedge clk);
        check(got == n0 + 1 && `SRC(rec[n0]) == SRC_GPIO && `ID(rec[n0]) == 32'h81, "GPIO edge reports the pin levels");
        rd(REG_GPIO_IN); check(q == 32'h81, "GPIO input register");
        wr(REG_EVT_RD, 5);

        // three sources in the same clock: all three are delivered
        n0 = got;
        frame_start[2:0] = 3'b111; repeat (3) @(posedge clk); frame_start[2:0] = 0; repeat (12) @(posedge clk);
        check(got == n0 + 3 && `CHAN(rec[n0]) == 0 && `CHAN(rec[n0 + 1]) == 1 && `CHAN(rec[n0 + 2]) == 2,
              "simultaneous events are all delivered");

        // ring of 8 with the read pointer left behind: it fills, then events are dropped, never overwritten
        rd(REG_EVT_DROPPED); n0 = q;
        repeat (12) begin frame_start[4] = 1; repeat (3) @(posedge clk); frame_start[4] = 0; repeat (8) @(posedge clk); end
        rd(REG_EVT_WR); check(q == 4, "ring stops one record short of the read pointer");
        rd(REG_EVT_DROPPED); check(q - n0 == 8, "records lost to a full ring are counted");

        // UART framing error is flagged
        wr(REG_EVT_RD, 4); n0 = got;
        uart_rxd[1] = 0; repeat (11 * CLKS_PER_BIT) @(posedge clk); uart_rxd[1] = 1; repeat (2 * CLKS_PER_BIT) @(posedge clk);
        check(got == n0 + 1 && rec[n0][95:88] == FLAG_ERROR, "break on a UART line sets the error flag");

        // frame sync every 20 us: three pulses, three records, exactly one period apart
        wr(REG_EVT_RD, 5); n0 = got;
        wr(REG_FSYNC_PERIOD, 32'd20000);
        @(posedge cam_fsync); @(posedge cam_fsync); @(posedge cam_fsync); repeat (8) @(posedge clk);
        wr(REG_FSYNC_PERIOD, 0); repeat (8) @(posedge clk);
        check(got == n0 + 3 && `SRC(rec[n0]) == SRC_FRAME && `CHAN(rec[n0]) == FRAME_SYNC && `ID(rec[n0 + 2]) == 2,
              "frame-sync pulses are recorded and numbered");
        check(`TIME(rec[n0 + 1]) - `TIME(rec[n0]) == 20000 && `TIME(rec[n0 + 2]) - `TIME(rec[n0 + 1]) == 20000,
              "frame-sync records are exactly one period apart");
        check(!cam_fsync, "frame sync stops when the period is zero");

        if (failures == 0) $display("PASS: %0d checks", checks);
        else $display("FAILED: %0d of %0d checks", failures, checks);
        $finish;
    end
    initial begin #20000000; $display("FAILED: timeout"); $finish; end
endmodule
