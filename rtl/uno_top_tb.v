// Self-checking testbench for the UNO capture FPGA: an SPI master does what the Linux driver does,
// and every answer is checked against src/include/uno_capture.h.   make rtl
`timescale 1ns/1ps
module uno_top_tb;
`include "uno_regs.vh"
    localparam CLKS_PER_BIT = 16, HALF = 3;                  // SCLK = clock / 6: faster than the 25 MHz board can offer (clk/5)
    reg clk = 0, rst = 1;
    always #5 clk = ~clk;                                    // 100 MHz in simulation only

    reg  spi_sclk = 0, spi_cs_n = 1, spi_mosi = 0; wire spi_miso, host_irq_n;
    reg  [7:0]  uart_rxd = 8'hff; wire [7:0] uart_txd; wire [3:0] rs485_de; reg [11:0] frame_start = 0, us_echo = 0;

    // The board's pads. This models the outside world: pull-ups on the I2C lines, an external driver
    // on GPIO, and nothing else driving them while the FPGA has its output enable on.
    wire [7:0]  gpio;
    reg  [7:0]  gpio_ext = 8'h00;
    assign gpio = gpio_ext;
    wire i2c0_scl, i2c0_sda, i2c1_scl, i2c1_sda, i2c2_scl, i2c2_sda;
    pullup (i2c0_scl); pullup (i2c0_sda); pullup (i2c1_scl); pullup (i2c1_sda);
    pullup (i2c2_scl); pullup (i2c2_sda);
    reg  i2c1_sda_ext = 1'bz;
    assign i2c1_sda = i2c1_sda_ext;
    reg  sens_fault_n = 1, adp_prsnt_n = 1, pps_in = 0;
    wire sens_en, can_stb_a, can_stb_b, cam_rst_n, cam_fsync, pps_out, led_status, imu0_clkin, imu1_sync;
    reg  [3:0] sens_int = 4'd0;

    // CAN: the transceiver's RXD is idle recessive, and the FPGA drives TXD.
    wire [9:0] can_rxd;
    wire [9:0] can_txd;
    // Channels 0 and 1 share one bus (wired AND, as two transceivers on a pair would); the others idle.
    wire can_bus01 = can_txd[0] & can_txd[1];
    assign can_rxd = {8'hff, can_bus01, can_bus01};

    // Sensor SPI: the two sensors answer on MISO. They are silent here except for the IMU test, which
    // drives one port with a fixed byte pattern.
    reg  imu0_miso = 1'b0, imu1_miso_rxd = 1'b0;
    wire imu0_sclk, imu0_mosi, imu0_cs_n, imu1_sclk_scl, imu1_mosi_sda, imu1_cs_txd;
    wire [11:0] us_trig;
    // Trigger pulse width, measured between the pad's own edges rather than by counting clocks
    // after a posedge (which reads the value from before the edge and counts one too many).
    integer trig_rise = 0, trig_width = 0;
    always @(posedge us_trig[0]) trig_rise = $time;
    always @(negedge us_trig[0]) trig_width = ($time - trig_rise) / 10;   // 10 ns per clock here

    // The real design derives its timing from a 25 MHz clock; here the clock runs at 100 MHz so a run is
    // short, and the two divisors are overridden to match what the enumerations below expect.
    uno_top #(.CLK_HZ(100_000_000), .FIFO_DEPTH(8), .SCLK_DIV(8),
              .CLKS_PER_BIT_OVERRIDE(CLKS_PER_BIT), .PPS_TIMEOUT_OVERRIDE(2000)) dut (.*);

    integer checks = 0, failures = 0, got = 0, n0, k, b;
    // what leaves on the transmit lines, heard by receivers like the board's own
    integer txn = 0, txch = 0, de_low = 0, ok;
    reg [7:0] txb [0:63];
    reg [15:0] hear_div = 16'd0;                             // 0: the benches' usual bit time
    wire [7:0] txv, txe; wire [63:0] txd_w;
    // Widen the four RS-485 enables before indexing with the eight-channel generate
    // variable; this keeps the RS-232 monitor channels in range at elaboration too.
    wire [7:0] rs485_de_ext = {rs485_de, 4'b0};
    genvar gt;
    generate for (gt = 0; gt < 8; gt = gt + 1) begin : hear
        uno_uart_rx #(.CLKS_PER_BIT(CLKS_PER_BIT)) rx (.clk(clk), .rst(rst), .rxd(uart_txd[gt]), .div(hear_div),
            .valid(txv[gt]), .data(txd_w[8*gt +: 8]), .err(txe[gt]));
        always @(posedge clk) if (txv[gt] && !txe[gt]) begin
            if (txn < 64) txb[txn] = txd_w[8*gt +: 8];
            txn = txn + 1; txch = gt;
            if (gt >= 4 && rs485_de_ext[gt]) de_low = de_low + 1;   // counted while the driver is still on
        end
    end endgenerate
    reg [639:0] rec [0:127];
    reg [31:0]  q;
    reg [7:0]   in;
    reg [63:0]  t0, t1;

    task check(input ok, input [8*56-1:0] what);
        begin checks = checks + 1; if (!ok) begin failures = failures + 1; $display("FAIL: %0s", what); end end
    endtask
    task spi_byte(input [7:0] o);
        integer i;
        begin
            for (i = 7; i >= 0; i = i - 1) begin
                spi_mosi = o[i]; repeat (HALF) @(posedge clk);
                spi_sclk = 1; in[i] = spi_miso; repeat (HALF) @(posedge clk);
                spi_sclk = 0;
            end
        end
    endtask
    task wr(input [31:0] a, input [31:0] d);
        begin
            spi_cs_n = 0; repeat (HALF) @(posedge clk);
            spi_byte(SPI_WRITE[7:0] | a[11:8]); spi_byte(a[7:0]);
            spi_byte(d[31:24]); spi_byte(d[23:16]); spi_byte(d[15:8]); spi_byte(d[7:0]);
            repeat (HALF) @(posedge clk); spi_cs_n = 1; repeat (2 * HALF) @(posedge clk);
        end
    endtask
    task rd(input [31:0] a);
        begin
            spi_cs_n = 0; repeat (HALF) @(posedge clk);
            spi_byte({4'd0, a[11:8]}); spi_byte(a[7:0]); spi_byte(8'd0);
            spi_byte(8'd0); q[31:24] = in; spi_byte(8'd0); q[23:16] = in;
            spi_byte(8'd0); q[15:8] = in; spi_byte(8'd0); q[7:0] = in;
            repeat (HALF) @(posedge clk); spi_cs_n = 1; repeat (2 * HALF) @(posedge clk);
        end
    endtask
    task events(input integer n);                           // read n records in one chip-select
        begin
            spi_cs_n = 0; repeat (HALF) @(posedge clk);
            spi_byte(SPI_EVENTS[7:0]); spi_byte(8'd0);
            for (k = 0; k < n; k = k + 1) begin
                for (b = 0; b < 80; b = b + 1) begin spi_byte(8'd0); rec[got][8*b +: 8] = in; end
                got = got + 1;
            end
            repeat (HALF) @(posedge clk); spi_cs_n = 1; repeat (2 * HALF) @(posedge clk);
        end
    endtask
    task drain;                                             // what the driver's interrupt thread does
        begin rd(REG_EVT_LEVEL); n0 = got; if (q != 0) events(q); end
    endtask
    task uart_send(input integer ch, input [7:0] v);
        begin
            uart_rxd[ch] = 0; repeat (CLKS_PER_BIT) @(posedge clk);
            for (k = 0; k < 8; k = k + 1) begin uart_rxd[ch] = v[k]; repeat (CLKS_PER_BIT) @(posedge clk); end
            uart_rxd[ch] = 1; repeat (2 * CLKS_PER_BIT) @(posedge clk);
        end
    endtask
    `define SRC(r)   r[71:64]
    `define CHAN(r)  r[79:72]
    `define LEN(r)   r[87:80]
    `define FLAGS(r) r[95:88]
    `define ID(r)    r[127:96]
    `define BYTE0(r) r[135:128]
    `define TIME(r)  r[63:0]

    initial begin
        // the top level holds reset until its power-on counter has run: wait for it to release
        repeat (4) @(posedge clk); rst = 0;
        wait (dut.rst_i == 1'b0);
        repeat (4) @(posedge clk);

        // identity and reset state
        rd(REG_ID);      check(q == ID_MAGIC, "ID register reads the magic number over SPI");
        rd(REG_VERSION); check(q == {VERSION_MAJOR[15:0], 16'd0}, "version register");
        rd(REG_CTRL);    check(q == 32'h6, "reset: CAN in standby, cameras in reset");
        check(can_stb_a && can_stb_b && !cam_rst_n && !sens_en, "reset state of the control pins");
        rd(REG_STATUS);  check(q == 0, "status clear: no card, no fault, no PPS");
        rd(REG_I2C0);    check(q[1:0] == 2'b11 && q[9:8] == 2'b11, "I2C bus 0 released after reset");
        check(host_irq_n, "interrupt line idle high");

        // time counter: 64 bit, the low word latches the high word
        rd(REG_TIME_LO); t0 = q; rd(REG_TIME_HI); t0[63:32] = q;
        rd(REG_TIME_LO); t1 = q; rd(REG_TIME_HI); t1[63:32] = q;
        check(t1 > t0 && (t1 - t0) % 10 == 0, "time counter counts 10 ns per clock");

        // control, status, GPIO, I2C
        wr(REG_CTRL, CTRL_SENS_EN | CTRL_CAM_RUN);
        check(sens_en && cam_rst_n && !can_stb_a && !can_stb_b, "control bits drive their pins");
        adp_prsnt_n = 0; sens_fault_n = 0; rd(REG_STATUS);
        check(q == (STATUS_ADAPTER | STATUS_SENS_FAULT), "status shows adapter card and sensor fault");
        sens_fault_n = 1;
        pps_in = 1; repeat (5) @(posedge clk); pps_in = 0; rd(REG_STATUS);
        check((q & STATUS_PPS_LOCK) != 0, "PPS edge sets the lock flag");
        repeat (2100) @(posedge clk); rd(REG_STATUS);
        check((q & STATUS_PPS_LOCK) == 0, "lock flag drops when PPS stops");
        wr(REG_GPIO_OUT, 32'ha5); wr(REG_GPIO_OE, 32'h0f);
        repeat (3) @(posedge clk);                      // through the synchroniser
        check(gpio == 8'ha5, "GPIO drives its output pins and leaves the inputs released");
        wr(REG_I2C0 + 4, 32'h1);
        repeat (3) @(posedge clk);
        check(i2c1_sda === 1'b0 && i2c1_scl === 1'b1, "I2C bus 1: SDA driven low, SCL released");
        i2c1_sda_ext = 1'b1; rd(REG_I2C0 + 4); check(q[9] == 0 && q[8] == 1, "I2C bus 1 reads its pins back");
        i2c1_sda_ext = 1'bz; wr(REG_I2C0 + 4, 32'h3); repeat (3) @(posedge clk);

        // a write cut short by chip select changes nothing; read-only and unmapped addresses are harmless
        spi_cs_n = 0; repeat (HALF) @(posedge clk);
        spi_byte(SPI_WRITE[7:0] | REG_GPIO_OUT[11:8]); spi_byte(REG_GPIO_OUT[7:0]); spi_byte(8'hff); spi_byte(8'hff);
        repeat (HALF) @(posedge clk); spi_cs_n = 1; repeat (2 * HALF) @(posedge clk);
        rd(REG_GPIO_OUT); check(q == 32'ha5, "a write aborted half way leaves the register alone");
        wr(REG_ID, 32'hdeadbeef); rd(REG_ID); check(q == ID_MAGIC, "the ID register is read only");
        wr(32'hffc, 32'h1); rd(32'hffc); check(q == 0, "an unmapped address reads zero and takes no write");
        rd(REG_CTRL); check(q == (CTRL_SENS_EN | CTRL_CAM_RUN), "stray accesses did not disturb the control register");

        // events are dropped, and counted, while capture is stopped
        uart_send(0, 8'h11);
        rd(REG_EVT_DROPPED); check(q == 1, "event dropped and counted while capture is stopped");
        rd(REG_EVT_LEVEL);   check(q == 0, "queue empty while capture is stopped");

        // start capture as the driver does
        wr(REG_IRQ_ENABLE, IRQ_EVENT); wr(REG_EVT_CTRL, 1);
        check(host_irq_n, "no interrupt before the first record");

        // UART byte on channel 3: interrupt, queue level, record
        rd(REG_TIME_LO); t0 = q;
        uart_send(3, 8'ha5);
        check(!host_irq_n, "interrupt line goes low for a new record");
        drain;
        check(got == 1 && `SRC(rec[0]) == SRC_UART && `CHAN(rec[0]) == 3 && `LEN(rec[0]) == 1 && `BYTE0(rec[0]) == 8'ha5,
              "UART record: source, channel, length, data");
        check(`TIME(rec[0]) > t0 && `TIME(rec[0]) < t0 + 64'd300000, "UART record carries the time of the byte");
        rd(REG_EVT_LEVEL); check(q == 0, "queue empty after the record is read");
        wr(REG_IRQ_STATUS, IRQ_EVENT); check(host_irq_n, "write 1 clears the interrupt");

        // reading an empty queue returns an all-zero record, not stale data
        n0 = got; events(1);
        check(rec[n0] == 640'd0, "empty queue reads as zeros");

        // camera 11 (12-camera card): two frame starts, numbered 0 and 1
        frame_start[11] = 1; repeat (3) @(posedge clk); frame_start[11] = 0; repeat (8) @(posedge clk);
        frame_start[11] = 1; repeat (3) @(posedge clk); frame_start[11] = 0; repeat (8) @(posedge clk);
        drain;
        check(got == n0 + 2 && `SRC(rec[n0]) == SRC_FRAME && `CHAN(rec[n0]) == 11 && `ID(rec[n0]) == 0
              && `ID(rec[n0 + 1]) == 1, "two frame starts of camera 11 read in one transfer, numbered");

        // ultrasonic echo of 10 us on channel 5
        us_echo[5] = 1; repeat (1000) @(posedge clk); us_echo[5] = 0; repeat (8) @(posedge clk);
        drain;
        check(got == n0 + 1 && `SRC(rec[n0]) == SRC_ULTRASONIC && `CHAN(rec[n0]) == 5 && `ID(rec[n0]) == 10000,
              "ultrasonic echo time in nanoseconds");

        // GPIO edge
        wr(REG_GPIO_OE, 32'h00);                        // release all pins so the board can drive them
        repeat (3) @(posedge clk); gpio_ext = 8'h81; repeat (8) @(posedge clk);
        drain;
        check(got == n0 + 1 && `SRC(rec[n0]) == SRC_GPIO && `ID(rec[n0]) == 32'h81, "GPIO edge reports the pin levels");
        rd(REG_GPIO_IN); check(q == 32'h81, "GPIO input register");

        // three sources in the same clock: all three are delivered, in order
        frame_start[2:0] = 3'b111; repeat (3) @(posedge clk); frame_start[2:0] = 0; repeat (12) @(posedge clk);
        drain;
        check(got == n0 + 3 && `CHAN(rec[n0]) == 0 && `CHAN(rec[n0 + 1]) == 1 && `CHAN(rec[n0 + 2]) == 2,
              "simultaneous events are all delivered");

        // queue of 8: it fills, further events are dropped and counted, nothing is overwritten
        rd(REG_EVT_DROPPED); t0 = q;
        repeat (12) begin frame_start[4] = 1; repeat (3) @(posedge clk); frame_start[4] = 0; repeat (8) @(posedge clk); end
        rd(REG_EVT_LEVEL);   check(q == 8, "queue holds its eight records");
        rd(REG_EVT_DROPPED); check(q - t0 == 4, "records lost to a full queue are counted");
        drain;
        check(got == n0 + 8 && `ID(rec[n0 + 7]) - `ID(rec[n0]) == 7, "the oldest eight records survive, in order");

        // a break on a UART line is one error record
        uart_rxd[1] = 0; repeat (11 * CLKS_PER_BIT) @(posedge clk); uart_rxd[1] = 1; repeat (2 * CLKS_PER_BIT) @(posedge clk);
        drain;
        check(got == n0 + 1 && `FLAGS(rec[n0]) == FLAG_ERROR, "break on a UART line sets the error flag once");

        // frame sync every 100 us: records exactly one period apart
        wr(REG_FSYNC_PERIOD, 32'd100000);
        @(posedge cam_fsync); @(posedge cam_fsync); @(posedge cam_fsync); repeat (8) @(posedge clk);
        wr(REG_FSYNC_PERIOD, 0); repeat (8) @(posedge clk);
        drain;
        check(got >= n0 + 3 && `SRC(rec[n0]) == SRC_FRAME && `CHAN(rec[n0]) == FRAME_SYNC && `ID(rec[n0 + 2]) == 2,
              "frame-sync pulses are recorded and numbered");
        check(`TIME(rec[n0 + 1]) - `TIME(rec[n0]) == 100000 && `TIME(rec[n0 + 2]) - `TIME(rec[n0 + 1]) == 100000,
              "frame-sync records are exactly one period apart");
        check(!cam_fsync, "frame sync stops when the period is zero");

        // a read cut short must not destroy the record: it is popped only after its last byte
        uart_send(6, 8'h5a);
        rd(REG_EVT_LEVEL); check(q == 1, "one record queued for the aborted read");
        spi_cs_n = 0; repeat (HALF) @(posedge clk);
        spi_byte(SPI_EVENTS[7:0]); spi_byte(8'd0);
        for (b = 0; b < 10; b = b + 1) spi_byte(8'd0);        // ten bytes of eighty, then give up
        spi_cs_n = 1; repeat (2 * HALF) @(posedge clk);
        rd(REG_EVT_LEVEL); check(q == 1, "an aborted record read leaves the record queued");
        n0 = got; events(1);
        check(got == n0 + 1 && `CHAN(rec[n0]) == 6 && `BYTE0(rec[n0]) == 8'h5a, "and it reads whole afterwards");
        rd(REG_EVT_LEVEL); check(q == 0, "a complete read does pop it");

        // a status change raises IRQ_FAULT, as the driver's header says. An earlier check left the pin
        // low, so put it high first: the change that matters is the one below.
        adp_prsnt_n = 1; repeat (6) @(posedge clk);
        wr(REG_IRQ_ENABLE, IRQ_FAULT); wr(REG_IRQ_STATUS, IRQ_EVENT | IRQ_FAULT); repeat (3) @(posedge clk);
        check(host_irq_n, "fault interrupt clear");
        adp_prsnt_n = 0; repeat (6) @(posedge clk);
        check(!host_irq_n, "pulling the adapter-present pin raises the fault interrupt");
        rd(REG_IRQ_STATUS); check(q[1], "the fault bit is set");
        wr(REG_IRQ_STATUS, IRQ_FAULT); check(host_irq_n, "and it clears on write 1");
        adp_prsnt_n = 1; repeat (6) @(posedge clk);
        check(!host_irq_n, "its removal raises it again");
        wr(REG_IRQ_STATUS, IRQ_FAULT); repeat (2) @(posedge clk);

        // the third I2C bus is the on-board sensor bus; it reads its pins back like the camera buses
        wr(REG_I2C0 + 8, 32'h1); repeat (3) @(posedge clk);
        check(i2c2_sda === 1'b0 && i2c2_scl === 1'b1, "I2C bus 2: SDA driven low, SCL released");
        rd(REG_I2C0 + 8); check(q[9] == 0 && q[8] == 1, "I2C bus 2 reads its pins back");
        wr(REG_I2C0 + 8, 32'h3); repeat (3) @(posedge clk);

        // ultrasonic triggers: enabled channels pulse for the programmed width, every period
        rd(REG_US_MASK);  check(q == 12'hfff, "all twelve ultrasonic channels are enabled at reset");
        rd(REG_US_WIDTH); check(q == 10000, "the trigger width resets to 10 us");
        rd(REG_US_PERIOD); check(q == 0, "no trigger bursts until a period is set");
        check(us_trig == 12'd0, "no trigger before the period is programmed");
        wr(REG_US_MASK, 32'h005); wr(REG_US_WIDTH, 32'd800); wr(REG_US_PERIOD, 32'd8000);
        repeat (40) @(posedge clk);                     // 400 ns per clock at 100 MHz in simulation
        n0 = 0;
        @(posedge us_trig[0]);
        check(us_trig == 12'h005, "the trigger burst drives exactly the enabled channels");
        @(negedge us_trig[0]);
        check(trig_width == 80, "the trigger width is the programmed number of clocks");   // 800 ns at 10 ns
        wr(REG_US_MASK, 32'h000); repeat (20) @(posedge clk);
        check(us_trig == 12'd0, "masking every channel stops the triggers");
        wr(REG_US_PERIOD, 0); repeat (4) @(posedge clk);

        // CAN and IMU registers read back what they were given, as the driver's header says
        wr(REG_CAN_MASK, 32'h3ff); rd(REG_CAN_MASK); check(q == 32'h3ff, "CAN mask register");
        wr(REG_CAN_TIMING, 32'h80000032); rd(REG_CAN_TIMING);
        check(q == 32'h80000032, "CAN timing: enable bit and clocks per bit");
        wr(REG_IMU_ADDR, 32'h2f); rd(REG_IMU_ADDR); check(q == 32'h2f, "IMU address register");
        wr(REG_IMU_TX + 4, 32'hcafebabe);
        check(dut.core.imu_tx_r[0][63:32] == 32'hcafebabe, "IMU transmit word lands in port 0's buffer");
        wr(REG_IMU_POLL, 32'd1000000); rd(REG_IMU_POLL); check(q == 32'd1000000, "IMU poll period");
        wr(REG_IMU_POLL, 0);

        // UART transmit: a record written to the TX registers leaves on its channel's line, every
        // byte of it and in order (a receiver of the board's own kind listens to each line below)
        check(uart_txd == 8'hff && rs485_de == 4'd0, "transmit lines idle high, RS-485 drivers off");
        wr(REG_TX_HDR, (3 << 16) | (2 << 8) | SRC_UART);  // len 3, channel 2
        wr(REG_TX_DATA, 32'h00636261);                    // "abc", byte 0 in bits 7:0
        txn = 0; wr(REG_TX_GO, 1);
        rd(REG_TX_GO); check(q == 1, "TX_GO reads 1 while the record is being sent");
        repeat (CLKS_PER_BIT * 10 * 4) @(posedge clk);
        rd(REG_TX_GO); check(q == 0, "TX_GO reads 0 when the last stop bit is out");
        check(txn == 3 && txb[0] == 8'h61 && txb[1] == 8'h62 && txb[2] == 8'h63 && txch == 2,
              "three bytes written arrive as the same three bytes on UART 2");
        check(rs485_de == 4'd0, "an RS-232 channel never enables an RS-485 driver");
        // 64 bytes on an RS-485 channel: the driver enable is up for the record and down after it
        wr(REG_TX_HDR, (64 << 16) | (5 << 8) | SRC_UART);
        for (k = 0; k < 16; k = k + 1) wr(REG_TX_DATA + 4 * k, 32'h04040404 * k + 32'h03020100);
        txn = 0; wr(REG_TX_GO, 1); repeat (4) @(posedge clk);
        check(rs485_de == 4'b0010, "UART 5's RS-485 driver is enabled while its record is sent");
        de_low = 0;
        repeat (CLKS_PER_BIT * 10 * 66) @(posedge clk);
        ok = 1; for (k = 0; k < 64; k = k + 1) if (txb[k] !== k[7:0]) ok = 0;
        check(txn == 64 && ok == 1 && txch == 5, "a full 64-byte record arrives whole and in order");
        check(rs485_de == 4'd0 && de_low == 64, "the driver stayed enabled until the last stop bit");
        // each UART has its own bit rate: channel 6 at a quarter of the usual one, both directions
        rd(REG_UART_DIV0 + 24); check(q == CLKS_PER_BIT, "a UART's divisor resets to the board's 115200 baud");
        wr(REG_UART_DIV0 + 24, 4); rd(REG_UART_DIV0 + 24); check(q == CLKS_PER_BIT, "a divisor under eight clocks is ignored");
        wr(REG_UART_DIV0 + 24, 4 * CLKS_PER_BIT); rd(REG_UART_DIV0 + 24); check(q == 4 * CLKS_PER_BIT, "and one in range is taken");
        rd(REG_UART_DIV0 + 20); check(q == CLKS_PER_BIT, "without touching its neighbour");
        drain;
        uart_rxd[6] = 0; repeat (4 * CLKS_PER_BIT) @(posedge clk);                    // 0x35 at the slow rate
        for (k = 0; k < 8; k = k + 1) begin uart_rxd[6] = (8'h35 >> k) & 1; repeat (4 * CLKS_PER_BIT) @(posedge clk); end
        uart_rxd[6] = 1; repeat (8 * CLKS_PER_BIT) @(posedge clk);
        drain;
        check(got == n0 + 1 && `CHAN(rec[n0]) == 6 && `BYTE0(rec[n0]) == 8'h35 && `FLAGS(rec[n0]) == 0,
              "a byte at the slower rate is received whole");
        hear_div = 4 * CLKS_PER_BIT;
        wr(REG_TX_HDR, (2 << 16) | (6 << 8) | SRC_UART); wr(REG_TX_DATA, 32'h0000a55a); txn = 0; wr(REG_TX_GO, 1);
        repeat (4 * CLKS_PER_BIT * 10 * 3) @(posedge clk);
        check(txn == 2 && txb[0] == 8'h5a && txb[1] == 8'ha5 && txch == 6 && rs485_de == 4'd0,
              "and two bytes are sent at it");
        hear_div = 16'd0; wr(REG_UART_DIV0 + 24, CLKS_PER_BIT);

        // what is neither a UART nor a CAN record is refused, and says so
        wr(REG_TX_HDR, (1 << 16) | (0 << 8) | SRC_GPIO); txn = 0; wr(REG_TX_GO, 1);
        rd(REG_TX_GO); check(q == TX_FAILED && txn == 0, "a record of another source is refused");

        // CAN transmit. Every channel only listens after reset, and a listening channel sends nothing.
        rd(REG_CAN_LISTEN); check(q == 32'h3ff, "all ten CAN channels are listen-only at reset");
        wr(REG_CAN_TIMING, 32'h80000014); wr(REG_CAN_MASK, 32'h3ff);
        repeat (20 * 14) @(posedge clk); drain;
        wr(REG_TX_HDR, (FLAG_CAN_EXT << 24) | (2 << 16) | (0 << 8) | SRC_CAN); wr(REG_TX_ID, 32'h01abcdef);
        wr(REG_TX_DATA, 32'h0000beef); wr(REG_TX_GO, 1);
        rd(REG_TX_GO); check(q == TX_FAILED && can_txd == 10'h3ff, "a listen-only channel refuses a frame and drives nothing");
        // channels 0 and 1 become nodes on their shared bus: 0 sends, 1 acknowledges
        wr(REG_CAN_LISTEN, 32'h3fc); repeat (20 * 14) @(posedge clk);
        wr(REG_TX_GO, 1); rd(REG_TX_GO); check(q == TX_BUSY, "TX_GO reads busy while the frame is on the bus");
        repeat (20 * 120) @(posedge clk);
        rd(REG_TX_GO); check(q == 0, "the frame was sent and acknowledged");
        drain;
        check(got == n0 + 2, "one frame on a two-node bus is two records");
        ok = 0; for (k = n0; k < got; k = k + 1) if (`SRC(rec[k]) == SRC_CAN && `CHAN(rec[k]) == 1) ok = k;
        check(ok != 0 && `ID(rec[ok]) == 32'h01abcdef && `LEN(rec[ok]) == 2 && `FLAGS(rec[ok]) == FLAG_CAN_EXT &&
              rec[ok][143:128] == 16'hbeef, "the other node receives identifier, length and data as sent");
        ok = 0; for (k = n0; k < got; k = k + 1) if (`SRC(rec[k]) == SRC_CAN && `CHAN(rec[k]) == 0) ok = k;
        check(ok != 0 && `FLAGS(rec[ok]) == (FLAG_CAN_EXT | FLAG_CAN_TX) && `ID(rec[ok]) == 32'h01abcdef,
              "the sender's own record carries the sent flag");
        // with the other node listening nobody acknowledges: sixteen tries, then a failure, bus released
        wr(REG_CAN_LISTEN, 32'h3fe); repeat (20 * 14) @(posedge clk);
        wr(REG_TX_GO, 1); repeat (20 * 16 * 110) @(posedge clk);
        rd(REG_TX_GO); check(q == TX_FAILED && can_txd == 10'h3ff, "an unacknowledged frame fails after its retries");
        // the listening channel on the same pair hears every try, as a monitor would; the sender
        // itself records none of them: a frame nobody acknowledged was not sent
        drain; ok = got > n0;
        for (k = n0; k < got; k = k + 1) if (`CHAN(rec[k]) != 1 || `FLAGS(rec[k]) != FLAG_CAN_EXT) ok = 0;
        check(ok == 1, "the sender leaves no record claiming the frame was sent");
        wr(REG_CAN_LISTEN, 32'h3ff); wr(REG_CAN_TIMING, 0);

        // the pins that only needed a port: LED, sensor interrupt lines, PPS out
        check(!led_status, "the status LED is off at reset");
        wr(REG_CTRL, CTRL_LED | CTRL_CAM_RUN); check(led_status && cam_rst_n, "CTRL switches the LED");
        wr(REG_CTRL, CTRL_CAM_RUN);
        sens_int = 4'b1010; repeat (4) @(posedge clk);
        rd(REG_SENS_INT); check(q == 32'ha, "the sensors' interrupt lines read as the pins are");
        sens_int = 4'd0;
        check(imu0_clkin === 1'b0 && imu1_sync === 1'b0, "the two unused sensor outputs are held low");

        if (failures == 0) $display("PASS: %0d checks", checks);
        else $display("FAILED: %0d of %0d checks", failures, checks);
        $finish;
    end
    initial begin #200000000; $display("FAILED: timeout"); $finish; end
endmodule
