// Self-checking bench for uno_can_tx: three nodes on one bus (wired AND), each a transmitter with
// the board's own receiver beside it, as in uno_core.v.   make rtl-units
`timescale 1ns/1ps
module uno_can_tx_tb;
    reg clk = 0, rst = 1; always #5 clk = ~clk;
    localparam [15:0] BITC = 16'd20;
    reg  [2:0]  en = 3'b111, start = 0;
    reg  [28:0] id [0:2]; reg [2:0] ext = 0; reg [3:0] dlc [0:2]; reg [63:0] data [0:2];
    wire [2:0]  ttxd, rtxd, busy, sending, mine, done, ok, frame, rext, rerr;
    wire [28:0] rid [0:2]; wire [7:0] rlen [0:2]; wire [63:0] rdata [0:2];
    wire [2:0]  pin = sending | ~rtxd ? (sending & ~ttxd) | (~sending & ~rtxd) : 3'b000;   // 1 = drives dominant
    wire        bus = ~|pin;                                                              // wired AND
    integer nunack [0:2]; integer nown [0:2]; integer nframe [0:2]; integer ndone [0:2]; integer nok [0:2]; integer checks = 0, failures = 0, i, order;
    reg [28:0] gid [0:2]; reg [63:0] gdata [0:2]; reg [7:0] glen [0:2]; reg gext [0:2];
    integer first_done;
    genvar g;
    generate for (g = 0; g < 3; g = g + 1) begin : node
        uno_can_tx #(.CLK_HZ(100_000_000), .RETRIES(4)) tx (.clk(clk), .rst(rst), .enable(en[g]), .bit_clks(BITC),
            .rxd(bus), .start(start[g]), .id(id[g]), .ext(ext[g]), .dlc(dlc[g]), .data(data[g]),
            .txd(ttxd[g]), .busy(busy[g]), .sending(sending[g]), .mine(mine[g]), .done(done[g]), .ok(ok[g]));
        uno_can_rx #(.CLK_HZ(100_000_000)) rx (.clk(clk), .rst(rst), .enable(en[g]), .bit_clks(BITC), .rxd(bus),
            .frame(frame[g]), .id(rid[g]), .ext(rext[g]), .dlc(), .len(rlen[g]), .data(rdata[g]), .err(rerr[g]),
            .tx_dom(), .txd(rtxd[g]));
        always @(posedge clk) begin
            if (frame[g] && mine[g] && !sending[g]) nunack[g] = nunack[g] + 1;
            if (frame[g] && mine[g] && sending[g]) nown[g] = nown[g] + 1;
            if (frame[g]) begin nframe[g] = nframe[g] + 1; gid[g] = rid[g]; gdata[g] = rdata[g]; glen[g] = rlen[g]; gext[g] = rext[g]; end
            if (done[g]) begin ndone[g] = ndone[g] + 1; if (ok[g]) nok[g] = nok[g] + 1; if (first_done < 0) first_done = g; end
        end
    end endgenerate
    task check(input c, input [8*64-1:0] what);
        begin checks = checks + 1; if (!c) begin failures = failures + 1; $display("FAIL: %0s", what); end end
    endtask
    task clear; begin for (i = 0; i < 3; i = i + 1) begin nframe[i] = 0; ndone[i] = 0; nok[i] = 0; nunack[i] = 0; nown[i] = 0; end first_done = -1; end endtask
    task go(input [2:0] who); begin @(posedge clk); start = who; @(posedge clk); start = 0; end endtask
    task bits(input integer n); begin repeat (n * BITC) @(posedge clk); end endtask
    initial begin
        clear; for (i = 0; i < 3; i = i + 1) begin id[i] = 0; dlc[i] = 0; data[i] = 0; end
        repeat (4) @(posedge clk); rst = 0; bits(14);
        // a standard frame of eight bytes: the two other nodes receive it, and one of them acknowledges
        id[0] = 29'h123; dlc[0] = 8; data[0] = 64'h8877665544332211; go(3'b001); bits(150);
        check(ndone[0] == 1 && nok[0] == 1, "a standard frame is sent and acknowledged");
        check(nframe[1] == 1 && gid[1] == 29'h123 && !gext[1] && glen[1] == 8 && gdata[1] == 64'h8877665544332211,
              "the next node receives the same identifier and the same eight bytes");
        check(nframe[2] == 1 && gdata[2] == 64'h8877665544332211, "and so does the third");
        // an extended frame, with runs of equal bits that need stuffing
        clear; id[1] = 29'h1fffff00; ext[1] = 1; dlc[1] = 3; data[1] = 64'h0000ff; go(3'b010); bits(150);
        check(nok[1] == 1 && nframe[0] == 1 && gext[0] && gid[0] == 29'h1fffff00 && glen[0] == 3 && gdata[0][23:0] == 24'h0000ff,
              "an extended frame with long runs arrives whole (bit stuffing and CRC agree with the receiver)");
        // a frame with no data at all, and all-zero identifier: the longest dominant run
        clear; id[2] = 29'h0; ext[2] = 0; dlc[2] = 0; go(3'b100); bits(120);
        check(nok[2] == 1 && nframe[0] == 1 && gid[0] == 0 && glen[0] == 0, "an empty frame with identifier 0");
        // two nodes start in the same clock: the lower identifier wins, the other follows it
        clear; id[0] = 29'h555; ext[0] = 0; dlc[0] = 2; data[0] = 64'hbbaa;
        id[1] = 29'h554; ext[1] = 0; dlc[1] = 2; data[1] = 64'hddcc; go(3'b011); bits(320);
        check(nok[0] == 1 && nok[1] == 1 && first_done == 1, "arbitration: the lower identifier is sent first, the other after it");
        check(nown[0] == 1 && nown[1] == 1 && nunack[0] == 0 && nunack[1] == 0 && nframe[0] == 2 && nframe[1] == 2,
              "each sender hears its own frame as its own and the winner's as another node's");
        check(nframe[2] == 2 && gid[2] == 29'h555 && gdata[2][15:0] == 16'hbbaa, "both frames reach the third node undamaged");
        // alone on the bus nobody acknowledges: tried RETRIES times, then reported as failed, bus released
        clear; en = 3'b001; bits(14); id[0] = 29'h7ff; dlc[0] = 1; data[0] = 64'h5a; go(3'b001); bits(4 * 80 + 60);
        check(ndone[0] == 1 && nok[0] == 0 && !busy[0], "with no other node the frame fails after its retries");
        check(bus === 1'b1, "and the bus is left recessive");
        check(nframe[0] == 4 && nunack[0] == 4 && nown[0] == 0, "its receiver heard four frames, each marked as its own and unacknowledged");
        // a frame handed to a channel that is switched off fails at once
        clear; en = 3'b110; bits(14); go(3'b001); bits(2);
        check(ndone[0] == 1 && nok[0] == 0, "a disabled channel refuses a frame");
        if (failures == 0) $display("PASS: %0d checks", checks); else $display("FAILED: %0d of %0d checks", failures, checks);
        $finish;
    end
    initial begin #50000000; $display("FAILED: timeout"); $finish; end
endmodule
