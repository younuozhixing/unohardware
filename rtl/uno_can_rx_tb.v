// Self-checking testbench for uno_can_rx. A task serialises classic CAN frames: it builds the
// logical bit stream (SOF .. last data bit), appends the CRC-15 sequence, and inserts the stuff
// bits over SOF .. CRC, so the receiver sees the same waveform a real controller would drive.
// Frames can be corrupted on purpose (bad CRC, a missing stuff bit, a recessive FDF) to check
// that the receiver raises err and not frame. The ACK slot is watched through tx_dom: one pulse
// of exactly one bit time on a good frame, nothing otherwise.
//
// Clock: 10 ns (100 MHz) with 8 clocks per bit, so a run is short. Traffic is held recessive
// for 16 bit times between frames, well over the 11 the receiver asks for.
`timescale 1ns/1ps
module uno_can_rx_tb;

    localparam [15:0] BL  = 16'd8;      // clocks per CAN bit
    localparam integer GAP = 16;        // recessive bit times between frames

    reg clk = 1'b0;
    always #5 clk = ~clk;               // 10 ns period

    reg        rst    = 1'b1;
    reg        enable = 1'b0;
    reg        rxd    = 1'b1;

    wire        frame, err, tx_dom, txd;
    wire [28:0] id;
    wire        ext;
    wire [3:0]  dlc;
    wire [7:0]  len;
    wire [63:0] data;

    // ---- device under test ----
    uno_can_rx #(.CLK_HZ(100_000_000)) dut (
        .clk(clk),
        .rst(rst),
        .enable(enable),
        .bit_clks(BL),
        .rxd(rxd),
        .frame(frame),
        .id(id),
        .ext(ext),
        .dlc(dlc),
        .len(len),
        .data(data),
        .err(err),
        .tx_dom(tx_dom),
        .txd(txd)
    );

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

    // ---- pulse counters and a capture of the last reported frame ----
    integer    n_frame = 0, n_err = 0;
    reg [28:0] cap_id;
    reg        cap_ext;
    reg [3:0]  cap_dlc;
    reg [7:0]  cap_len;
    reg [63:0] cap_data;

    always @(negedge clk) begin
        if (frame) begin
            n_frame  = n_frame + 1;
            cap_id   = id;
            cap_ext  = ext;
            cap_dlc  = dlc;
            cap_len  = len;
            cap_data = data;
        end
        if (err) n_err = n_err + 1;
    end

    // tx_dom must be high for exactly one bit time, and only for a good frame's ACK slot
    integer td_high = 0, td_pulses = 0, td_bad = 0;

    always @(negedge clk) begin
        if (tx_dom) begin
            td_high = td_high + 1;
        end else if (td_high != 0) begin
            td_pulses = td_pulses + 1;
            if (td_high != BL) td_bad = td_bad + 1;
            td_high = 0;
        end
    end

    // ---- frame model ----
    reg     lbits [0:1023];             // logical bits, SOF through the CRC sequence
    reg     wbits [0:2047];             // what goes on the wire, stuff bits inserted
    integer ln, wn;
    reg     stuffed_skip;               // the violation in this build has been placed

    task push(input b);
        begin
            lbits[ln] = b;
            ln = ln + 1;
        end
    endtask

    // CRC-15/CAN: polynomial 0x4599, initial value 0, MSB first
    function [14:0] crc15(input [14:0] c, input b);
        begin
            crc15 = {c[13:0], 1'b0};
            if (c[14] ^ b) crc15 = crc15 ^ 15'h4599;
        end
    endfunction

    // Build one frame. e selects a 29-bit identifier, rtr sends a remote frame (no data),
    // fdf makes the format bit recessive (CAN FD, which the receiver must reject), badcrc
    // flips a CRC bit, and badstuff leaves out the first stuff bit so six identical bits
    // follow each other where five were allowed.
    task build_frame(input e, input [28:0] fid, input [3:0] fdlc, input [63:0] fdat,
                     input rtr, input fdf, input badcrc, input badstuff);
        integer    i, j, nb;
        reg [14:0] c;
        reg [2:0]  run;
        reg        lastv;
        begin
            ln = 0;
            push(1'b0);                                         // SOF
            if (!e) begin
                for (i = 10; i >= 0; i = i - 1) push(fid[i]);   // 11-bit identifier
                push(rtr);                                      // RTR
                push(1'b0);                                     // IDE: standard
                push(fdf);                                      // r0 / FDF
            end else begin
                for (i = 28; i >= 18; i = i - 1) push(fid[i]);  // base identifier
                push(1'b1);                                     // SRR
                push(1'b1);                                     // IDE: extended
                for (i = 17; i >= 0; i = i - 1) push(fid[i]);   // extended identifier
                push(rtr);                                      // RTR
                push(fdf);                                      // r1 / FDF
                push(1'b0);                                     // r0
            end
            for (i = 3; i >= 0; i = i - 1) push(fdlc[i]);       // DLC
            if (!rtr) begin
                nb = (fdlc > 4'd8) ? 8 : fdlc;
                for (i = 0; i < nb; i = i + 1)
                    for (j = 7; j >= 0; j = j - 1)
                        push(fdat[8*i + j]);                    // data byte i, MSB first
            end

            // CRC over SOF through the last data bit (or the DLC of a frame without data)
            c = 15'd0;
            for (i = 0; i < ln; i = i + 1) c = crc15(c, lbits[i]);
            if (badcrc) c = c ^ 15'h0001;
            for (i = 14; i >= 0; i = i - 1) push(c[i]);

            // stuff bits over SOF .. CRC: after five identical bits, one of the other value
            wn = 0; lastv = 1'b1; run = 3'd0; stuffed_skip = 1'b0;
            for (i = 0; i < ln; i = i + 1) begin
                wbits[wn] = lbits[i];
                wn = wn + 1;
                if (lbits[i] == lastv) begin
                    run = run + 3'd1;
                end else begin
                    lastv = lbits[i];
                    run = 3'd1;
                end
                if (run == 3'd5) begin
                    if (badstuff && !stuffed_skip) begin
                        // omit the stuff bit once: five more identical bits follow
                        stuffed_skip = 1'b1;
                        run = 3'd5;
                    end else begin
                        wbits[wn] = ~lastv;
                        wn = wn + 1;
                        run = 3'd0;
                    end
                end
            end
        end
    endtask

    task send_frame(input e, input [28:0] fid, input [3:0] fdlc, input [63:0] fdat,
                    input rtr, input fdf, input badcrc, input badstuff);
        integer k;
        begin
            build_frame(e, fid, fdlc, fdat, rtr, fdf, badcrc, badstuff);
            @(negedge clk);
            for (k = 0; k < wn; k = k + 1) begin
                rxd = wbits[k];
                repeat (BL) @(negedge clk);                     // one bit time per bit
            end
            rxd = 1'b1;                                         // back to idle
            repeat (BL * GAP) @(negedge clk);
        end
    endtask

    // ---- test flow ----
    integer f0, e0, p0;

    initial begin
        rst = 1'b1; enable = 1'b1; rxd = 1'b1;
        repeat (4) @(negedge clk);
        @(negedge clk);
        rst = 1'b0;
        repeat (BL * 20) @(negedge clk);                        // quiet bus before the first SOF

        chk(!frame && !err && !tx_dom && txd,                  "reset: idle, TXD recessive");
        chk(n_frame == 0 && n_err == 0,                        "reset: nothing reported yet");

        // ---- a: standard frame, DLC 2 ----
        f0 = n_frame; e0 = n_err; p0 = td_pulses;
        send_frame(1'b0, 29'h00000123, 4'd2, 64'h0000_0000_0000_ADDE,
                   1'b0, 1'b0, 1'b0, 1'b0);

        chk(n_frame == f0 + 1,                                 "a: a standard frame is received");
        chk(n_err == e0,                                       "a: no error is raised");
        chk(cap_id == 29'h123,                                 "a: the 11-bit identifier is right justified");
        chk(cap_ext == 1'b0,                                   "a: ext is clear");
        chk(cap_dlc == 4'd2,                                   "a: dlc is 2");
        chk(cap_len == 8'd2,                                   "a: len is 2");
        chk(cap_data[15:0] == 16'hADDE,                        "a: both data bytes are in order");
        chk(cap_data[63:16] == 48'd0,                          "a: the rest of data stays zero");
        chk(td_pulses == p0 + 1,                               "g: one ACK pulse for the good frame");

        // ---- b: extended frame, DLC 8 ----
        f0 = n_frame; e0 = n_err; p0 = td_pulses;
        send_frame(1'b1, 29'h1ABCDEF, 4'd8, 64'h0807060504030201,
                   1'b0, 1'b0, 1'b0, 1'b0);

        chk(n_frame == f0 + 1,                                 "b: an extended frame is received");
        chk(n_err == e0,                                       "b: no error is raised");
        chk(cap_ext == 1'b1,                                   "b: ext is set");
        chk(cap_id == 29'h1ABCDEF,                             "b: the 29-bit identifier arrives intact");
        chk(cap_dlc == 4'd8,                                   "b: dlc is 8");
        chk(cap_len == 8'd8,                                   "b: len is 8");
        chk(cap_data == 64'h0807060504030201,                  "b: all eight data bytes are in order");
        chk(td_pulses == p0 + 1,                               "g: one ACK pulse for the extended frame");

        // ---- c: DLC 0 ----
        f0 = n_frame; e0 = n_err; p0 = td_pulses;
        send_frame(1'b0, 29'h000007FF, 4'd0, 64'd0,
                   1'b0, 1'b0, 1'b0, 1'b0);

        chk(n_frame == f0 + 1,                                 "c: a frame without data is received");
        chk(n_err == e0,                                       "c: no error is raised");
        chk(cap_len == 8'd0,                                   "c: len is 0");
        chk(cap_dlc == 4'd0,                                   "c: dlc is 0");
        chk(cap_data == 64'd0,                                 "c: data stays zero");
        chk(td_pulses == p0 + 1,                               "g: one ACK pulse for the empty frame");

        // ---- c2: standard remote frame, DLC 4 ----
        // RTR is the bit after the base ID here; a remote frame carries no data even though its
        // DLC is nonzero, so len must come back 0.
        f0 = n_frame; e0 = n_err; p0 = td_pulses;
        send_frame(1'b0, 29'h00000333, 4'd4, 64'd0,
                   1'b1, 1'b0, 1'b0, 1'b0);

        chk(n_frame == f0 + 1,                                 "c2: a standard remote frame is received");
        chk(n_err == e0,                                       "c2: no error is raised");
        chk(cap_id == 29'h333 && cap_ext == 1'b0,              "c2: its identifier is right");
        chk(cap_dlc == 4'd4 && cap_len == 8'd0,                "c2: DLC is kept but len is 0");
        chk(cap_data == 64'd0,                                 "c2: it carries no data");
        chk(td_pulses == p0 + 1,                               "g: one ACK pulse for the remote frame");

        // ---- c3: extended remote frame, DLC 2 ----
        // Here RTR is the bit after the 18-bit extended ID; the SRR slot is recessive regardless.
        f0 = n_frame; e0 = n_err; p0 = td_pulses;
        send_frame(1'b1, 29'h01234567, 4'd2, 64'd0,
                   1'b1, 1'b0, 1'b0, 1'b0);

        chk(n_frame == f0 + 1,                                 "c3: an extended remote frame is received");
        chk(n_err == e0,                                       "c3: no error is raised");
        chk(cap_id == 29'h1234567 && cap_ext == 1'b1,          "c3: its identifier is right");
        chk(cap_dlc == 4'd2 && cap_len == 8'd0,                "c3: DLC is kept but len is 0");
        chk(cap_data == 64'd0,                                 "c3: it carries no data");
        chk(td_pulses == p0 + 1,                               "g: one ACK pulse for the extended remote frame");

        // ---- d: wrong CRC ----
        f0 = n_frame; e0 = n_err; p0 = td_pulses;
        send_frame(1'b0, 29'h00000155, 4'd3, 64'h0000_0000_00C0FFEE,
                   1'b0, 1'b0, 1'b1, 1'b0);

        chk(n_err == e0 + 1,                                   "d: a CRC mismatch raises err");
        chk(n_frame == f0,                                     "d: no frame is reported");
        chk(td_pulses == p0,                                   "g: no ACK pulse for a bad frame");

        // ---- e: stuff-bit violation ----
        // All-zero identifier, DLC and data: the run of zeros crosses the first stuff point,
        // so leaving the stuff bit out really does put six identical bits on the wire.
        f0 = n_frame; e0 = n_err; p0 = td_pulses;
        send_frame(1'b0, 29'd0, 4'd1, 64'd0,
                   1'b0, 1'b0, 1'b0, 1'b1);

        chk(n_err == e0 + 1,                                   "e: a stuff-bit violation raises err");
        chk(n_frame == f0,                                     "e: no frame is reported");
        chk(td_pulses == p0,                                   "g: no ACK pulse for a violated frame");

        // ---- f: CAN FD is refused ----
        // FDF sits in the r0 slot of a standard frame and is recessive in CAN FD.
        f0 = n_frame; e0 = n_err; p0 = td_pulses;
        send_frame(1'b0, 29'h00000123, 4'd0, 64'd0,
                   1'b0, 1'b1, 1'b0, 1'b0);

        chk(n_err == e0 + 1,                                   "f: a recessive FDF raises err");
        chk(n_frame == f0,                                     "f: no frame is reported");
        chk(td_pulses == p0,                                   "g: no ACK pulse for a CAN FD frame");

        // ---- h: disabled receiver ----
        f0 = n_frame; e0 = n_err; p0 = td_pulses;
        enable = 1'b0;
        send_frame(1'b0, 29'h000002A5, 4'd2, 64'h0000_0000_00001234,
                   1'b0, 1'b0, 1'b0, 1'b0);

        chk(n_frame == f0 && n_err == e0,                      "h: a disabled receiver reports nothing");
        chk(td_pulses == p0 && !tx_dom,                        "h: tx_dom stays low while disabled");
        enable = 1'b1;
        repeat (BL * GAP) @(negedge clk);                      // settle before the next frame

        // ---- i: the next good frame after an error is still received ----
        f0 = n_frame; e0 = n_err; p0 = td_pulses;
        send_frame(1'b0, 29'h00000321, 4'd1, 64'h0000_0000_0000007E,
                   1'b0, 1'b0, 1'b1, 1'b0);                    // error first
        chk(n_err == e0 + 1 && n_frame == f0,                  "i: the error frame is rejected");

        send_frame(1'b0, 29'h00000456, 4'd4, 64'h0000_0000_DEADBEEF,
                   1'b0, 1'b0, 1'b0, 1'b0);                    // then a good one
        chk(n_frame == f0 + 1 && n_err == e0 + 1,              "i: the next good frame is received");
        chk(cap_id == 29'h456 && cap_len == 8'd4 &&
            cap_data[31:0] == 32'hDEADBEEF,                    "i: its identifier and data are correct");
        chk(td_pulses == p0 + 1,                               "g: it is acknowledged exactly once");

        // ---- verdict ----
        chk(td_bad == 0,                                       "g: every tx_dom pulse lasts one bit time");
        chk(td_pulses == 6,                                    "g: six good frames, six ACK pulses");

        if (fails == 0)
            $display("PASS: %0d checks", checks);
        else
            $display("FAILED: %0d of %0d checks", fails, checks);
        $finish;
    end

    // a hang is a failure, not a pass
    initial begin
        #2000000;
        $display("FAIL: timeout, the receiver never finished");
        $display("FAILED: %0d of %0d checks", fails + 1, checks + 1);
        $finish;
    end

endmodule
