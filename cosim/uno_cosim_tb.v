// Co-simulation bench: the real FPGA logic at its real parameters (25 MHz, 115200 baud, 256-record
// queue), driven through its pins by commands from cosim/harness.c, which runs the unmodified
// Linux driver. Around the FPGA are behavioural models of what the board carries:
//
//   an identity EEPROM at 0x57 on camera I2C bus 0   (what the driver probes for)
//   an SPI sensor on the IMU0 port                   (answers every data byte with 0xC0 + index)
//   twelve ultrasonic sensors                        (echo 58 us per cm; sensor k "sees" k+1 cm)
//
// Commands arrive as bytes on a pipe; every command is answered with one text line, so the driver
// and the simulation advance in lock-step:
//   X ntx(2) nrx(2) tx...   one SPI transfer (chip select low for all of it); answers nrx hex bytes
//   Q                       level of HOST_IRQ_N
//   W n(2)                  let n x 100 clocks pass
//   U ch byte               a UART byte on channel ch at 115200 baud
//   C ch n(2) bits...       n CAN bits on channel ch at 500 kbit/s, then recessive
//   G value                 drive the GPIO pads from outside (weakly: the FPGA wins where it drives)
//   F ch                    a frame-start pulse
//   A level                 the adapter-present pin
//   T                       trigger pulses seen on ultrasonic channel 0 so far
//   Z                       finish
`timescale 1ns/1ps
module uno_cosim_tb;
    localparam HALF = 3;                         // SCLK = clk / 6 = 4.17 MHz, under the 5 MHz limit
    localparam UART_CLKS = 25_000_000 / 115200, CAN_CLKS = 50;
    reg clk = 0, rst = 1;
    always #20 clk = ~clk;                       // 25 MHz

    reg  spi_sclk = 0, spi_cs_n = 1, spi_mosi = 0; wire spi_miso, host_irq_n;
    wire [7:0] uart_txd; wire [3:0] rs485_de;
    // UART 1's transmit line is looped back to its receive line, so a record the driver writes
    // comes back as records it reads. The other lines are driven by the harness alone.
    reg  [7:0] uart_drv = 8'hff; wire [7:0] uart_rxd = uart_drv & (uart_txd | 8'b1111_1101); reg [11:0] frame_start = 0; reg [11:0] us_echo = 0;
    // CAN channels 2 and 3 share one bus (wired AND), so a frame sent on one is acknowledged and
    // received by the other. The harness drives the other channels' receive lines bit by bit.
    reg  [9:0] can_drv = 10'h3ff; wire [9:0] can_txd;
    wire can_bus23 = can_txd[2] & can_txd[3] & can_drv[2] & can_drv[3];
    wire [9:0] can_rxd = (can_drv & 10'h3f3) | (can_bus23 ? 10'h00c : 10'h000);
    wire pps_out, led_status, imu0_clkin, imu1_sync; reg [3:0] sens_int = 4'b0100;
    wire [7:0] gpio; reg [7:0] gpio_ext = 8'h00;
    assign (weak1, weak0) gpio = gpio_ext;
    wire i2c0_scl, i2c0_sda, i2c1_scl, i2c1_sda, i2c2_scl, i2c2_sda;
    pullup (i2c0_scl); pullup (i2c0_sda); pullup (i2c1_scl); pullup (i2c1_sda);
    pullup (i2c2_scl); pullup (i2c2_sda);
    reg  sens_fault_n = 1, adp_prsnt_n = 0, pps_in = 0;      // a camera card is plugged in
    wire sens_en, can_stb_a, can_stb_b, cam_rst_n, cam_fsync;
    wire imu0_sclk, imu0_mosi, imu0_cs_n, imu1_sclk_scl, imu1_mosi_sda, imu1_cs_txd;
    reg  imu0_miso = 0; wire imu1_miso_rxd = 1'b0;
    wire [11:0] us_trig;

    uno_top dut (.*);

    // ---- EEPROM at 0x57 on camera bus 0: acknowledges its address and returns one byte ----
    reg       ee_drv = 1, ee_on = 0, ee_rw = 0;
    reg [1:0] ee_phase = 0;                      // 0 address, 1 acknowledge, 2 data, 3 done
    reg [7:0] ee_sh = 0; reg [3:0] ee_n = 0; reg [2:0] ee_bit = 0;
    localparam [7:0] EE_DATA = 8'ha5;
    assign i2c0_sda = ee_drv ? 1'bz : 1'b0;
    always @(negedge i2c0_sda) if (i2c0_scl === 1'b1) begin ee_on = 1; ee_phase = 0; ee_n = 0; end
    always @(posedge i2c0_sda) if (i2c0_scl === 1'b1) begin ee_on = 0; ee_drv = 1; end
    always @(posedge i2c0_scl) if (ee_on && ee_phase == 0 && ee_n < 8) begin
        ee_sh = {ee_sh[6:0], i2c0_sda}; ee_n = ee_n + 1;
    end
    always @(negedge i2c0_scl) if (ee_on) begin
        if (ee_phase == 0 && ee_n == 8) begin
            if (ee_sh[7:1] == 7'h57) begin ee_drv = 0; ee_rw = ee_sh[0]; ee_phase = 1; end
            else ee_on = 0;
        end else if (ee_phase == 1) begin
            if (ee_rw) begin ee_phase = 2; ee_bit = 7; ee_drv = EE_DATA[7]; end
            else begin ee_drv = 1; ee_phase = 3; end
        end else if (ee_phase == 2) begin
            if (ee_bit == 0) begin ee_drv = 1; ee_phase = 3; end
            else begin ee_bit = ee_bit - 1; ee_drv = EE_DATA[ee_bit]; end
        end
    end

    // ---- SPI sensor on IMU0, mode 0: data byte k reads back 0xC0 + k ----
    reg [7:0] imu_out = 0; integer imu_bits = 0;
    always @(negedge imu0_cs_n) begin imu_bits = 0; imu_out = 8'h00; imu0_miso = 0; end
    always @(posedge imu0_sclk) if (!imu0_cs_n) imu_bits = imu_bits + 1;
    always @(negedge imu0_sclk) if (!imu0_cs_n) begin
        if (imu_bits % 8 == 0) imu_out = 8'hc0 + (imu_bits / 8 - 1);
        else imu_out = {imu_out[6:0], 1'b0};
        imu0_miso = imu_out[7];
    end

    // ---- ultrasonic sensors: 58 us of echo per centimetre, sensor k at k + 1 cm ----
    integer trig0 = 0;
    always @(posedge us_trig[0]) trig0 = trig0 + 1;
    genvar g;
    generate for (g = 0; g < 12; g = g + 1) begin : sonar
        always @(posedge us_trig[g]) begin
            #(200_000) us_echo[g] = 1'b1;                    // the burst leaves 200 us after the trigger
            #((g + 1) * 58_000) us_echo[g] = 1'b0;
        end
    end endgenerate

    // ---- command pipe ----
    integer cmd, rsp, c, n, m, i, k, ch;
    reg [7:0] rx, tx;
    function integer get16; input dummy; integer hi, lo;
        begin hi = $fgetc(cmd); lo = $fgetc(cmd); get16 = hi * 256 + lo; end
    endfunction
    task spi_byte(input [7:0] o);
        integer b;
        begin
            for (b = 7; b >= 0; b = b - 1) begin
                spi_mosi = o[b]; repeat (HALF) @(posedge clk);
                spi_sclk = 1; rx[b] = spi_miso; repeat (HALF) @(posedge clk);
                spi_sclk = 0;
            end
        end
    endtask

    initial begin
        cmd = $fopen("/tmp/cosim.cmd", "rb");
        rsp = $fopen("/tmp/cosim.rsp", "w");
        repeat (4) @(posedge clk); rst = 0;
        wait (dut.rst_i == 1'b0);
        repeat (16) @(posedge clk);
        c = $fgetc(cmd);
        while (c != "Z" && c != -1) begin
            case (c)
                "X": begin
                    n = get16(0); m = get16(0);
                    spi_cs_n = 0; repeat (HALF) @(posedge clk);
                    for (i = 0; i < n; i = i + 1) begin tx = $fgetc(cmd); spi_byte(tx); end
                    for (i = 0; i < m; i = i + 1) begin spi_byte(8'h00); $fwrite(rsp, "%02x", rx); end
                    repeat (HALF) @(posedge clk); spi_cs_n = 1; repeat (2 * HALF) @(posedge clk);
                    $fwrite(rsp, "\n");
                end
                "Q": $fwrite(rsp, "%0d\n", host_irq_n);
                "W": begin n = get16(0); repeat (n * 100) @(posedge clk); $fwrite(rsp, "k\n"); end
                "U": begin
                    ch = $fgetc(cmd); tx = $fgetc(cmd);
                    uart_drv[ch] = 0; repeat (UART_CLKS) @(posedge clk);
                    for (k = 0; k < 8; k = k + 1) begin uart_drv[ch] = tx[k]; repeat (UART_CLKS) @(posedge clk); end
                    uart_drv[ch] = 1; repeat (2 * UART_CLKS) @(posedge clk);
                    $fwrite(rsp, "k\n");
                end
                "C": begin
                    ch = $fgetc(cmd); n = get16(0);
                    for (i = 0; i < n; i = i + 1) begin
                        k = $fgetc(cmd); can_drv[ch] = k[0]; repeat (CAN_CLKS) @(posedge clk);
                    end
                    can_drv[ch] = 1; $fwrite(rsp, "k\n");
                end
                "G": begin gpio_ext = $fgetc(cmd); repeat (8) @(posedge clk); $fwrite(rsp, "k\n"); end
                "F": begin
                    ch = $fgetc(cmd); frame_start[ch] = 1; repeat (3) @(posedge clk);
                    frame_start[ch] = 0; repeat (8) @(posedge clk); $fwrite(rsp, "k\n");
                end
                "A": begin k = $fgetc(cmd); adp_prsnt_n = k[0]; repeat (8) @(posedge clk); $fwrite(rsp, "k\n"); end
                "T": $fwrite(rsp, "%0d\n", trig0);
                default: $fwrite(rsp, "?\n");
            endcase
            $fflush(rsp);
            c = $fgetc(cmd);
        end
        $fwrite(rsp, "bye\n"); $fflush(rsp);
        $finish;
    end
endmodule
