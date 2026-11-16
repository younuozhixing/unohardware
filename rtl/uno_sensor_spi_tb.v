// Self-checking testbench for uno_sensor_spi. A behavioural mode-0 slave hangs off each chip
// select and answers every byte with a deterministic pattern so the master's receive path can be
// checked byte by byte. The testbench also watches the bus between checks: chip selects one-hot,
// SCLK period, and the idle levels of sclk/mosi/cs_n.
`timescale 1ns/1ps
module uno_sensor_spi_tb;

    // The board runs at 25 MHz with SCLK_DIV = 25. Here everything is scaled down so the run is
    // short: a 10 ns clock, and a divider of 4. CLK_HZ still describes the clock pin, so the
    // 1 us chip-select setup and hold come out as 100 clocks.
    localparam integer CLK_HZ   = 100_000_000;
    localparam integer SCLK_DIV = 4;

    reg clk = 1'b0;
    always #5 clk = ~clk;                       // 10 ns period

    reg         rst;
    reg         go;
    reg         wr;
    reg  [7:0]  reg_byte;
    reg  [6:0]  len;
    reg  [511:0] tx;
    reg         port;

    wire [511:0] rx;
    wire         busy, sclk, mosi;
    wire [1:0]   cs_n;
    wire         miso0, miso1;
    wire         miso = port ? miso1 : miso0;

    // ---- device under test ----
    uno_sensor_spi #(.CLK_HZ(CLK_HZ), .SCLK_DIV(SCLK_DIV)) dut (
        .clk(clk),
        .rst(rst),
        .go(go),
        .write(wr),
        . \reg (reg_byte),
        .len(len),
        .tx(tx),
        .port(port),
        .miso(miso),
        .rx(rx),
        .busy(busy),
        .sclk(sclk),
        .mosi(mosi),
        .cs_n(cs_n)
    );

    // ---- one slave per port ----
    spi_slave_model u_s0 (.cs_n(cs_n[0]), .sclk(sclk), .mosi(mosi), .miso(miso0));
    spi_slave_model u_s1 (.cs_n(cs_n[1]), .sclk(sclk), .mosi(mosi), .miso(miso1));

    // ---- bookkeeping ----
    integer checks = 0;
    integer fails  = 0;

    task chk(input cond, input [8*100-1:0] what);
        begin
            checks = checks + 1;
            if (!cond) begin
                fails = fails + 1;
                $display("FAIL: %0s", what);
            end
        end
    endtask

    function [7:0] pat(input [7:0] idx);
        begin
            pat = 8'hA0 ^ idx;
        end
    endfunction

    // ---- bus monitors, armed per transfer ----
    integer clkcnt = 0;
    always @(posedge clk) clkcnt = clkcnt + 1;

    integer   mon_cs_bad, mon_busy_cs_bad, mon_sclk_idle_bad, mon_mosi_idle_bad, mon_rx_early;
    integer   mon_int_n, mon_int_bad, mon_last_rise, mon_have_last;
    integer   mon_busy_fall, mon_cs_release, mon_order_bad;
    integer   cs0_falls = 0, cs1_falls = 0;
    reg [1:0] cs_expect;
    reg [1:0] cs_q;
    reg       busy_q;
    reg [511:0] rx_snap;

    always @(negedge cs_n[0]) cs0_falls = cs0_falls + 1;
    always @(negedge cs_n[1]) cs1_falls = cs1_falls + 1;

    always @(posedge clk) begin
        if (!rst) begin
            // exactly one chip select low at a time, and never while idle
            if (cs_n == 2'b00) mon_cs_bad = mon_cs_bad + 1;
            // the whole transfer runs under the chip select it started with
            if (busy && cs_n != 2'b11 && cs_n != cs_expect) mon_cs_bad = mon_cs_bad + 1;
            // a chip select is never low while the module reports idle
            if (cs_n != 2'b11 && !busy) mon_busy_cs_bad = mon_busy_cs_bad + 1;
            // sclk and mosi are quiet outside a transfer
            if (!busy && sclk) mon_sclk_idle_bad = mon_sclk_idle_bad + 1;
            if (!busy && mosi) mon_mosi_idle_bad = mon_mosi_idle_bad + 1;
            // rx holds still until the transfer is over
            if (busy && rx !== rx_snap) mon_rx_early = mon_rx_early + 1;
            // the select is released before busy falls, never after it
            if (busy_q && !busy) mon_busy_fall = mon_busy_fall + 1;
            if (!busy_q && busy && cs_n == 2'b11) mon_order_bad = mon_order_bad + 1;
            if ((cs_n == 2'b11) && (cs_q != 2'b11) && !busy) mon_order_bad = mon_order_bad + 1;
        end
        cs_q   = cs_n;
        busy_q = busy;
    end

    // one clk edge per SCLK rising edge, within one clock of SCLK_DIV
    always @(posedge sclk) begin
        if (!rst) begin
            if (mon_have_last) begin
                mon_int_n = mon_int_n + 1;
                if ((clkcnt - mon_last_rise) < SCLK_DIV - 1 || (clkcnt - mon_last_rise) > SCLK_DIV + 1)
                    mon_int_bad = mon_int_bad + 1;
            end
            mon_last_rise = clkcnt;
            mon_have_last = 1;
        end
    end

    task arm_monitors(input [1:0] exp_cs);
        begin
            cs_expect          = exp_cs;
            mon_cs_bad         = 0;
            mon_busy_cs_bad    = 0;
            mon_sclk_idle_bad  = 0;
            mon_mosi_idle_bad  = 0;
            mon_rx_early       = 0;
            mon_int_n          = 0;
            mon_int_bad        = 0;
            mon_have_last      = 0;
            mon_busy_fall      = 0;
            mon_order_bad      = 0;
            cs0_falls          = 0;
            cs1_falls          = 0;
            rx_snap            = rx;
            u_s0.nrec          = 0;
            u_s0.bitn          = 3'd0;
            u_s0.byte_idx      = 0;
            u_s0.sh_in         = 8'h00;
            u_s0.sh_out        = u_s0.pat(8'd0);
            u_s1.nrec          = 0;
            u_s1.bitn          = 3'd0;
            u_s1.byte_idx      = 0;
            u_s1.sh_in         = 8'h00;
            u_s1.sh_out        = u_s1.pat(8'd0);
        end
    endtask

    task start_xfer(input [7:0] r, input [6:0] l, input is_wr, input p, input [511:0] d);
        begin
            @(negedge clk);
            arm_monitors(p ? 2'b01 : 2'b10);
            reg_byte = r;
            len      = l;
            wr       = is_wr;
            port     = p;
            tx       = d;
            go       = 1'b1;
            @(negedge clk);
            go       = 1'b0;
        end
    endtask

    task wait_done;
        begin
            wait (busy === 1'b1);
            wait (busy === 1'b0);
            @(negedge clk);                 // let the bus monitors see the final edge
            @(negedge clk);
        end
    endtask

    task xfer(input [7:0] r, input [6:0] l, input is_wr, input p, input [511:0] d);
        begin
            start_xfer(r, l, is_wr, p, d);
            wait_done;
        end
    endtask

    // ---- test flow ----
    integer j;
    reg     ok;
    reg [511:0] txw;

    initial begin
        // ---- reset ----
        rst = 1'b1; go = 1'b0; wr = 1'b0; reg_byte = 8'h00; len = 7'd0;
        tx = 512'd0; port = 1'b0;
        repeat (4) @(negedge clk);
        @(negedge clk);
        rst = 1'b0;
        @(negedge clk);

        chk(rst == 1'b0 && busy == 1'b0,                 "reset: module is idle");
        chk(cs_n == 2'b11,                               "reset: cs_n idles high");
        chk(sclk == 1'b0 && mosi == 1'b0,                "reset: sclk and mosi idle low");
        chk(rx == 512'd0,                                "reset: rx is cleared");
        chk(u_s0.nrec == 0 && u_s1.nrec == 0,            "reset: neither slave has seen traffic");

        // ---- a: 12-byte read on port 0 ----
        xfer(8'h80, 7'd12, 1'b0, 1'b0, 512'd0);

        ok = 1'b1;
        for (j = 0; j < 12; j = j + 1)
            if (rx[8*j +: 8] !== pat(j + 1)) ok = 1'b0;
        chk(ok,                                          "a: 12-byte read fills rx[0..95] with the slave pattern");
        chk(rx[511:96] == 512'd0,                        "a: rx above the 12 received bytes stays zero");
        chk(u_s0.nrec == 13,                             "a: slave0 sees the register byte plus 12 dummy bytes");
        chk(u_s0.rec[0] == 8'h80,                        "a: the register byte arrives first, unchanged");
        ok = 1'b1;
        for (j = 1; j < 13; j = j + 1)
            if (u_s0.rec[j] !== 8'h00) ok = 1'b0;
        chk(ok,                                          "a: the data phase of a read is zeros on MOSI");
        chk(u_s1.nrec == 0,                              "a: the other port is not selected");
        chk(cs0_falls == 1 && cs1_falls == 0,            "e: cs_n[0] alone is asserted for port 0");
        chk(mon_cs_bad == 0 && mon_busy_cs_bad == 0,     "a: chip select is one-hot and held while busy");
        chk(mon_sclk_idle_bad == 0 && mon_mosi_idle_bad == 0, "a: sclk and mosi are quiet outside the transfer");
        chk(mon_rx_early == 0,                           "a: rx does not change until the transfer ends");
        chk(mon_busy_fall == 1 && mon_order_bad == 0,    "f: busy is high for the whole transfer and drops after cs_n");
        chk(busy == 1'b0 && cs_n == 2'b11 && sclk == 1'b0 && mosi == 1'b0,
                                                         "h: idle levels return after a transfer");

        // ---- b: 4-byte write on port 0 ----
        txw = 512'd0;
        txw[7:0]   = 8'h11;
        txw[15:8]  = 8'h22;
        txw[23:16] = 8'h33;
        txw[31:24] = 8'h44;
        xfer(8'h7e, 7'd4, 1'b1, 1'b0, txw);

        chk(u_s0.nrec == 5,                              "b: slave0 sees reg plus four data bytes");
        chk(u_s0.rec[0] == 8'h7e && u_s0.rec[1] == 8'h11 && u_s0.rec[2] == 8'h22 &&
            u_s0.rec[3] == 8'h33 && u_s0.rec[4] == 8'h44,
                                                         "b: reg then tx bytes go out in order");
        ok = 1'b1;
        for (j = 0; j < 4; j = j + 1)
            if (rx[8*j +: 8] !== pat(j + 1)) ok = 1'b0;
        chk(ok,                                          "b: a write still captures MISO into rx");
        chk(rx[511:32] == 512'd0,                        "b: rx above the four captured bytes stays zero");
        chk(cs0_falls == 1 && cs1_falls == 0,            "e: cs_n[0] alone is asserted for port 0 on a write");

        // ---- c + g: 64-byte write on port 1, and the SCLK period ----
        txw = 512'd0;
        for (j = 0; j < 64; j = j + 1)
            txw[8*j +: 8] = 8'h5a ^ j[7:0];
        xfer(8'h00, 7'd64, 1'b1, 1'b1, txw);

        chk(u_s1.nrec == 65,                             "c: slave1 sees reg plus all 64 data bytes");
        ok = 1'b1;
        for (j = 0; j < 64; j = j + 1)
            if (u_s1.rec[j+1] !== (8'h5a ^ j[7:0])) ok = 1'b0;
        chk(ok,                                          "c: all 64 tx bytes arrive in order, none truncated");
        chk(u_s1.rec[64] == (8'h5a ^ 8'd63),             "c: the last byte received is data byte 63");
        chk(rx[511:504] == pat(8'd64),                   "c: rx[511:504] is data byte 63");
        ok = 1'b1;
        for (j = 0; j < 64; j = j + 1)
            if (rx[8*j +: 8] !== pat(j + 1)) ok = 1'b0;
        chk(ok,                                          "c: all 64 rx bytes match the slave pattern");
        chk(cs0_falls == 0 && cs1_falls == 1,            "e: cs_n[1] alone is asserted for port 1");
        chk(u_s0.nrec == 0,                              "e: port 1 traffic never reaches port 0");
        chk(mon_cs_bad == 0 && mon_busy_cs_bad == 0,     "e: exactly one chip select is low at a time");
        chk(mon_int_n == 519 && mon_int_bad == 0,        "g: SCLK period is clk/SCLK_DIV within one clock");
        chk(busy == 1'b0 && cs_n == 2'b11 && sclk == 1'b0 && mosi == 1'b0,
                                                         "h: idle levels return after the 64-byte transfer");

        // ---- d: len == 0 means one data byte ----
        xfer(8'h80, 7'd0, 1'b0, 1'b0, 512'd0);

        chk(u_s0.nrec == 2,                              "d: len 0 clocks exactly one data byte");
        chk(rx[7:0] == pat(8'd1),                        "d: that byte matches the slave pattern");
        chk(rx[511:8] == 504'd0,                         "d: unused rx bytes stay zero");

        // ---- f: a go pulse while busy is ignored ----
        txw = 512'd0;
        txw[7:0]   = 8'h01;
        txw[15:8]  = 8'h02;
        txw[23:16] = 8'h03;
        txw[31:24] = 8'h04;
        start_xfer(8'h7e, 7'd4, 1'b1, 1'b0, txw);
        repeat (150) @(negedge clk);                     // well inside the data phase
        chk(busy == 1'b1,                                "f: busy is high during the transfer");
        // second go with different parameters: it must not start anything
        reg_byte = 8'h99;
        len      = 7'd3;
        wr       = 1'b1;
        tx       = 512'd0;
        go       = 1'b1;
        @(negedge clk);
        go       = 1'b0;
        wait_done;

        chk(u_s0.nrec == 5,                              "f: the first transfer still completes");
        chk(u_s0.rec[0] == 8'h7e && u_s0.rec[1] == 8'h01 && u_s0.rec[4] == 8'h04,
                                                         "f: its bytes are undisturbed");
        chk(u_s1.nrec == 0,                              "f: no second transfer started");
        chk(cs0_falls == 1 && cs1_falls == 0,            "f: exactly one chip-select pulse");
        chk(mon_busy_fall == 1 && mon_order_bad == 0,    "f: busy drops only after cs_n is released");
        chk(busy == 1'b0 && cs_n == 2'b11 && sclk == 1'b0 && mosi == 1'b0,
                                                         "h: idle levels return after the aborted go");

        // ---- verdict ----
        if (fails == 0)
            $display("PASS: %0d checks", checks);
        else
            $display("FAILED: %0d of %0d checks", fails, checks);
        $finish;
    end

    // a hang is a failure, not a pass
    initial begin
        #5000000;
        $display("FAIL: timeout, transfer never completed");
        $display("FAILED: %0d of %0d checks", fails + 1, checks + 1);
        $finish;
    end

endmodule

// Behavioural SPI mode-0 slave: samples MOSI on the rising edge, drives MISO from the falling
// edge, and answers byte k (register byte counted as 0) with 8'hA0 ^ k. The byte records are
// cleared when the chip select falls, so the testbench sees one transfer's worth at a time.
module spi_slave_model (
    input wire       cs_n,
    input wire       sclk,
    input wire       mosi,
    output wire      miso
);
    reg [7:0] sh_out;
    reg [7:0] sh_in;
    reg [2:0] bitn;         // bits of this byte already clocked
    reg [7:0] rec [0:127];
    integer   nrec;
    integer   byte_idx;     // index of the byte now on the wire

    function [7:0] pat(input [7:0] idx);
        begin
            pat = 8'hA0 ^ idx;
        end
    endfunction

    assign miso = cs_n ? 1'b1 : sh_out[7];

    always @(negedge cs_n) begin
        nrec     = 0;
        bitn     = 3'd0;
        byte_idx = 0;
        sh_in    = 8'h00;
        sh_out   = pat(8'd0);
    end

    always @(posedge sclk) begin
        if (!cs_n) begin
            sh_in = {sh_in[6:0], mosi};
            if (bitn == 3'd7) begin
                rec[nrec] = sh_in;              // bit 7 went in on this edge
                if (nrec < 127) nrec = nrec + 1;
                bitn     = 3'd0;
                byte_idx = byte_idx + 1;
            end else begin
                bitn = bitn + 3'd1;
            end
        end
    end

    always @(negedge sclk) begin
        if (!cs_n) begin
            // after the eighth rising edge, load the answer for the next byte
            sh_out <= (bitn == 3'd0) ? pat(byte_idx[7:0]) : {sh_out[6:0], 1'b0};
        end
    end

endmodule
