// uno_can_tx.v -- classic CAN 2.0A / 2.0B transmitter for the UNO capture board.
//
// One instance per transceiver, beside its uno_can_rx. `start` hands over one data frame; the
// module waits for the bus to be idle (eleven recessive bits), sends the frame with bit stuffing
// and CRC-15, watches its own bits come back, and expects another node's dominant bit in the ACK
// slot. It gives way when it loses arbitration and tries again; a bit error or a missing ACK is
// also tried again, RETRIES times, and then reported as a failure.
//
// Deliberate simplifications (said in src/include/uno_capture.h too):
//   * No error frames and no error counters: on an error the module lets go of the bus and waits
//     for it to be idle. It can therefore never hold a bus down, and never goes bus-off.
//   * Data frames only, no remote frames, no CAN FD.
//   * Timing is the receiver's: `bit_clks` clocks per bit, sampled at three quarters of the bit,
//     resynchronised to other nodes' edges only while not sending.
`timescale 1ns/1ps
module uno_can_tx #(parameter CLK_HZ = 25_000_000, parameter RETRIES = 16) (
    input  wire        clk,
    input  wire        rst,
    input  wire        enable,
    input  wire [15:0] bit_clks,     // clocks per bit; 0 means 500 kbit/s, like the receiver
    input  wire        rxd,          // raw RXD pin of the transceiver
    input  wire        start,        // one clock: send the frame below (ignored while busy)
    input  wire [28:0] id,
    input  wire        ext,          // 1 = 29-bit identifier
    input  wire [3:0]  dlc,          // 0..8 data bytes
    input  wire [63:0] data,         // data[7:0] = byte 0
    output wire        txd,          // 1 = recessive
    output reg         busy,         // from start until done
    output wire        sending,      // this module is driving a frame: its own receiver must not ACK it
    output reg         mine,         // the frame on the bus is this module's, to its last bit: set at its
                                     // start of frame, dropped when arbitration is lost or the bus is idle.
                                     // The receiver beside it hears an unacknowledged frame as a good one.
    output reg         done,         // one clock
    output reg         ok            // valid with done: 1 = sent and acknowledged
);
    localparam [15:0] BL_DEFAULT = CLK_HZ / 500_000;
    wire [15:0] bl = bit_clks == 16'd0 ? BL_DEFAULT : bit_clks;
    wire [15:0] sp = bl - (bl >> 2) - 16'd1;              // sample at 3/4 of the bit

    localparam [2:0] S_OFF = 3'd0, S_WAIT = 3'd1, S_HDR = 3'd2, S_CRC = 3'd3, S_TAIL = 3'd4;
    reg [2:0]  state;
    reg [1:0]  rs;                    // synchroniser
    reg        rx_d;
    wire       rx = rs[1];
    reg [15:0] bt;
    reg [3:0]  rec;                   // recessive bits in a row, up to 11: the bus is idle at 11
    reg [28:0] f_id; reg f_ext; reg [3:0] f_len; reg [63:0] f_data;
    reg [7:0]  k;                     // next header/data bit, or CRC bit, or tail bit
    reg [14:0] crc;
    reg        out, last, stuffed;    // the bit on the wire, the one before it, and whether it is a stuff bit
    reg [2:0]  run;
    reg        arb;                   // the bit on the wire belongs to the arbitration field
    reg [4:0]  tries;
    assign sending = state == S_HDR || state == S_CRC || state == S_TAIL;
    assign txd = sending ? out : 1'b1;

    wire [18:0] hs = {1'b0, f_id[10:0], 3'b000, f_len};
    wire [38:0] hx = {1'b0, f_id[28:18], 2'b11, f_id[17:0], 3'b000, f_len};
    wire [7:0]  hl = f_ext ? 8'd39 : 8'd19;
    wire [7:0]  nh = hl + {1'b0, f_len, 3'b000};          // header and data bits
    wire [7:0]  arb_end = f_ext ? 8'd32 : 8'd12;          // the RTR bit
    wire [7:0]  dj = k - hl;
    wire [5:0]  dsel = {dj[5:3], ~dj[2:0]};               // byte 0 first, most significant bit first
    wire        hbit = k < hl ? (f_ext ? hx[8'd38 - k] : hs[8'd18 - k]) : f_data[dsel];

    always @(posedge clk) begin
        rs <= {rs[0], rxd}; rx_d <= rx; done <= 1'b0;
        if (rst || !enable) begin
            state <= S_OFF; busy <= 1'b0; bt <= 0; rec <= 0; out <= 1'b1; rs <= 2'b11; rx_d <= 1'b1;
            mine <= 1'b0; tries <= 0; ok <= 1'b0; run <= 0; last <= 1'b1; stuffed <= 1'b0; arb <= 1'b0; k <= 0; crc <= 0;
            if (!rst && busy) begin done <= 1'b1; ok <= 1'b0; end       // switched off with a frame waiting
            if (!rst && start && !busy) begin done <= 1'b1; ok <= 1'b0; end
        end else begin
            if (start && !busy) begin
                busy <= 1'b1; state <= S_WAIT; tries <= 0;
                f_id <= id; f_ext <= ext; f_len <= dlc > 4'd8 ? 4'd8 : dlc; f_data <= data;
            end
            // ---- bit clock; other nodes' falling edges move it while this one is not sending ----
            if (!sending && rx_d && !rx) bt <= 16'd2;
            else bt <= bt == bl - 16'd1 ? 16'd0 : bt + 16'd1;

            // ---- sample point ----
            if (bt == sp) begin
                if (!rx) rec <= 0; else if (rec != 4'd11) rec <= rec + 4'd1;
                if (rx && rec == 4'd10) mine <= 1'b0;
                if (sending) begin
                    if (state == S_TAIL && k == 8'd2) begin              // the ACK slot was just sent (k is the next bit)
                        if (rx) fail;                                    // nobody acknowledged
                    end else if (rx != out) begin
                        if (out && arb) begin state <= S_WAIT; mine <= 1'b0; end   // lost arbitration: try again, not an error
                        else fail;
                    end
                end
            end

            // ---- bit boundary: the next bit to drive ----
            if (bt == bl - 16'd1) begin
                case (state)
                    S_WAIT: if (rec == 4'd11 && rx) begin
                        state <= S_HDR; k <= 8'd1; crc <= 15'h0; out <= 1'b0; last <= 1'b0; run <= 3'd1;
                        stuffed <= 1'b0; arb <= 1'b1; mine <= 1'b1;
                        crc <= 15'h0;                                    // SOF is 0: the CRC of a leading 0 is 0
                    end
                    S_HDR, S_CRC: begin
                        if (run == 3'd5) begin                           // five equal bits: a stuff bit
                            out <= ~last; last <= ~last; run <= 3'd1; stuffed <= 1'b1;
                        end else begin
                            stuffed <= 1'b0;
                            if (state == S_HDR && k < nh) begin
                                put(hbit); arb <= k <= arb_end;
                                crc <= {crc[13:0], 1'b0} ^ ((hbit ^ crc[14]) ? 15'h4599 : 15'h0);
                                k <= k + 8'd1;
                            end else if (state == S_HDR) begin           // first CRC bit
                                state <= S_CRC; put(crc[14]); arb <= 1'b0; k <= 8'd1;
                            end else if (k < 8'd15) begin
                                put(crc[8'd14 - k]); k <= k + 8'd1;
                            end else begin                               // CRC delimiter
                                state <= S_TAIL; out <= 1'b1; k <= 8'd1;
                            end
                        end
                    end
                    S_TAIL: begin                                        // delimiter, ACK slot, delimiter, 7 x EOF
                        out <= 1'b1;
                        if (k == 8'd10) begin
                            state <= S_OFF; busy <= 1'b0; done <= 1'b1; ok <= 1'b1;
                        end else k <= k + 8'd1;
                    end
                    default: ;
                endcase
            end
        end
    end

    task put(input b);
        begin out <= b; run <= b == last ? run + 3'd1 : 3'd1; last <= b; end
    endtask
    task fail;
        begin
            out <= 1'b1;
            // Eleven recessive bits from here before the next try: after a missing acknowledge that
            // is the delimiter, the end of frame and the intermission. Counting the CRC delimiter
            // and the empty ACK slot as well started the next frame inside the intermission.
            rec <= 4'd0;
            if (tries == RETRIES - 1) begin state <= S_OFF; busy <= 1'b0; done <= 1'b1; ok <= 1'b0; end
            else begin state <= S_WAIT; tries <= tries + 5'd1; end
        end
    endtask
endmodule
