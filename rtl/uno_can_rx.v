// uno_can_rx.v -- classic CAN 2.0A / 2.0B receiver for the UNO capture board.
//
// One instance per TCAN1046 receiver channel.  The parent already passes rxd
// through two flops; this module adds its own 2-flop synchroniser and a 3-sample
// majority filter, so a glitch shorter than two clk periods can neither start a
// frame nor move the bit timing.  No vendor primitives, no inferred memories.
//
// Bit timing: a counter is loaded on every recessive-to-dominant edge and counts
// clk periods.  The bit is sampled at 3/4 of the bit (bt == sp).  The filter
// delays the filtered edge by about four clocks, so the counter is loaded with 2
// rather than 0; that puts the sample point back at 3/4 of the bit on the pin.
// A resynchronisation edge is honoured only outside the last quarter of the bit
// and never in the CRC delimiter / ACK / ACK delimiter / EOF fields, nor while
// an ACK is pending.
//
// Deliberate simplifications:
//   * The bus is sampled once per bit, at the sample point (no triple sampling).
//   * The CAN FD format bit is recessive in the r1 slot of an extended frame and
//     in the r0 slot of a standard frame; a recessive bit there means CAN FD and
//     is rejected with a form error.  (The task text says "FDF dominant"; that is
//     inverted, a dominant FDF is exactly what a classic frame sends.  This
//     module follows ISO 11898-1: recessive FDF = CAN FD.)
//   * After a valid frame only the 3-bit intermission is required before the next
//     start of frame (ISO 11898-1); the full 11 recessive bits are required after
//     reset and after any error.
//   * Remote frames are accepted but report len = 0, since no data bytes arrive.

`timescale 1ns/1ps

module uno_can_rx #(parameter CLK_HZ = 25_000_000) (
    input  wire        clk,
    input  wire        rst,          // synchronous, active high
    input  wire        enable,       // 1 = listen
    input  wire [15:0] bit_clks,     // clocks per CAN bit; 0 means 50 (500 kbit/s at 25 MHz)
    input  wire        rxd,          // raw RXD pin
    output reg         frame,        // one-clock pulse: a valid classic frame was received
    output reg  [28:0] id,           // identifier, right justified
    output reg         ext,          // 1 = 29-bit identifier
    output reg  [3:0]  dlc,
    output reg  [7:0]  len,          // data bytes, 0..8
    output reg  [63:0] data,         // data[7:0] = byte 0
    output reg         err,          // one-clock pulse: a frame or bus error
    output reg         tx_dom,       // 1 = drive TXD dominant (low) for the ACK slot
    output wire        txd           // to the transceiver: 1 = recessive, 0 = dominant
);
    // rxd is driven low for dominant; keep this exactly as specified.
    assign txd = tx_dom ? 1'b0 : 1'b1;

    localparam [15:0] BL_DEFAULT = CLK_HZ / 500_000;   // 50 at 25 MHz

    // field codes; F_CDEL..F_EOF follow the CRC sequence and are not stuffed
    localparam [3:0]
        F_SOF   = 4'd0,
        F_ID    = 4'd1,
        F_RTR   = 4'd2,   // RTR (standard) / SRR (extended)
        F_IDE   = 4'd3,
        F_EID   = 4'd4,
        F_RTR2  = 4'd5,   // RTR of an extended frame
        F_R1    = 4'd6,   // r1 slot: FDF position of an extended frame
        F_R0    = 4'd7,   // r0 slot: FDF position of a standard frame
        F_DLC   = 4'd8,
        F_DATA  = 4'd9,
        F_CRC   = 4'd10,
        F_CSTUF = 4'd11,  // optional stuff bit between CRC sequence and delimiter
        F_CDEL  = 4'd12,
        F_ACK   = 4'd13,
        F_ADEL  = 4'd14,
        F_EOF   = 4'd15;

    wire [15:0] bl   = (bit_clks == 16'd0) ? BL_DEFAULT : bit_clks;
    wire [17:0] blx3 = {2'b00, bl} * 18'd3;
    wire [15:0] sp   = (blx3[17:2] == 16'd0) ? 16'd1 : blx3[17:2];   // 3/4 of a bit

    // ---- 2-flop synchroniser and 3-sample majority filter ----
    // sr[0]/sr[1] are the synchroniser; sr[1..3] are the three samples.
    reg  [5:0] sr;
    wire       rx      = (sr[1] & sr[2]) | (sr[1] & sr[3]) | (sr[2] & sr[3]);
    wire       rx_prev = (sr[2] & sr[3]) | (sr[2] & sr[4]) | (sr[3] & sr[4]);
    wire       fall    = rx_prev & ~rx;

    always @(posedge clk) begin
        if (rst) sr <= 6'b111111;                      // idle bus is recessive
        else     sr <= {sr[4:0], rxd};
    end

    // ---- frame state ----
    reg        in_frame;
    reg  [3:0] field;
    reg  [5:0] fidx;         // bit index inside the current field
    reg  [15:0] bt;          // position inside the current bit
    reg  [2:0] same_cnt;     // run of identical de-stuffed bits, 0..5
    reg        last_bit;
    reg        stuff_exp;    // the next bit is a stuff bit
    reg        stuff_on;     // stuffing is active (SOF through the CRC sequence)
    reg        crc_active;   // CRC covers the bits up to the last data bit
    reg  [14:0] crc_reg;
    reg  [14:0] rx_crc;
    reg        crc_ok;
    reg  [28:0] id_sh;
    reg        ext_sh;
    reg        slot1;        // bit after the base ID: RTR (std) or SRR (ext)
    reg        slot2;        // RTR of an extended frame, after the 18-bit extended ID
    reg  [3:0] dlc_sh;
    reg  [7:0] len_sh;
    reg  [63:0] data_sh;
    reg  [7:0] byte_sh;
    reg  [2:0] byte_bit;
    reg  [2:0] byte_idx;
    reg  [19:0] idle_cnt;
    reg        after_good;   // last frame valid: only the intermission is required

    wire [19:0] bl20      = {4'b0000, bl};
    wire [19:0] idle_need = (bl20 * (after_good ? 20'd3 : 20'd11)) - 20'd4;

    // ---- ACK generator ----
    reg        ack_pend;
    reg        ack_run;
    reg  [15:0] ack_dly;
    reg  [15:0] ack_len;

    // a CRC delimiter was just sampled recessive on a frame whose CRC matched
    wire ack_evt = in_frame && !stuff_exp && (bt == sp) && (field == F_CDEL) && rx && crc_ok;

    // no resync once the CRC sequence is done: nothing is stuffed there, and an
    // edge in the ACK slot may come from our own driver coming back through the
    // transceiver
    wire resync_ok = (field != F_CDEL) && (field != F_ACK) && (field != F_ADEL) &&
                     (field != F_EOF) && !ack_pend && !tx_dom;

    // CRC-15/CAN, polynomial 0x4599, MSB first, initial value 0
    function [14:0] crc15;
        input [14:0] c;
        input        b;
        reg   [14:0] x;
        begin
            x = {c[13:0], 1'b0};
            if (c[14] ^ b) x = x ^ 15'h4599;
            crc15 = x;
        end
    endfunction

    always @(posedge clk) begin
        frame <= 1'b0;
        err   <= 1'b0;

        if (rst) begin
            in_frame   <= 1'b0;
            field      <= F_SOF;
            fidx       <= 6'd0;
            bt         <= 16'd0;
            same_cnt   <= 3'd0;
            last_bit   <= 1'b1;
            stuff_exp  <= 1'b0;
            stuff_on   <= 1'b0;
            crc_active <= 1'b0;
            crc_reg    <= 15'd0;
            rx_crc     <= 15'd0;
            crc_ok     <= 1'b0;
            id_sh      <= 29'd0;
            ext_sh     <= 1'b0;
            slot1      <= 1'b0;
            dlc_sh     <= 4'd0;
            len_sh     <= 8'd0;
            data_sh    <= 64'd0;
            byte_sh    <= 8'd0;
            byte_bit   <= 3'd0;
            byte_idx   <= 3'd0;
            idle_cnt   <= 20'd0;
            after_good <= 1'b0;
            id         <= 29'd0;
            ext        <= 1'b0;
            dlc        <= 4'd0;
            len        <= 8'd0;
            data       <= 64'd0;
        end else if (!enable) begin
            // no reception, TXD is released, the captured frame holds
            in_frame   <= 1'b0;
            idle_cnt   <= 20'd0;
            after_good <= 1'b0;
        end else if (!in_frame) begin
            if (fall) begin
                idle_cnt <= 20'd0;
                // 11 recessive bits (3 after a good frame) and a falling edge = SOF
                if (idle_cnt >= idle_need) begin
                    in_frame   <= 1'b1;
                    bt         <= 16'd2;              // hard synchronise, filter offset
                    field      <= F_SOF;
                    fidx       <= 6'd0;
                    same_cnt   <= 3'd0;
                    last_bit   <= 1'b1;
                    stuff_exp  <= 1'b0;
                    stuff_on   <= 1'b1;
                    crc_active <= 1'b1;
                    crc_reg    <= 15'd0;
                    rx_crc     <= 15'd0;
                    crc_ok     <= 1'b0;
                    id_sh      <= 29'd0;
                    ext_sh     <= 1'b0;
                    slot1      <= 1'b0;
                    dlc_sh     <= 4'd0;
                    len_sh     <= 8'd0;
                    data_sh    <= 64'd0;
                    byte_sh    <= 8'd0;
                    byte_bit   <= 3'd0;
                    byte_idx   <= 3'd0;
                    after_good <= 1'b0;
                end
            end else if (rx) begin
                if (idle_cnt < idle_need) idle_cnt <= idle_cnt + 20'd1;
            end else begin
                idle_cnt <= 20'd0;
            end
        end else begin
            if (fall && resync_ok && (bt < sp)) begin
                // soft resync: the edge is not in the last quarter of the bit
                bt <= 16'd2;
            end else begin
                if (bt >= bl - 16'd1) bt <= 16'd0;
                else bt <= bt + 16'd1;

                if (bt == sp) begin
                    if (stuff_exp) begin
                        // the stuff bit must differ from the run it follows
                        stuff_exp <= 1'b0;
                        if (rx == last_bit) begin
                            err      <= 1'b1;
                            in_frame <= 1'b0;
                        end else begin
                            same_cnt <= 3'd1;
                            last_bit <= rx;
                            if (field == F_CSTUF) begin
                                field    <= F_CDEL;
                                stuff_on <= 1'b0;
                            end
                        end
                    end else begin
                        // a real, de-stuffed bit
                        if (crc_active) crc_reg <= crc15(crc_reg, rx);

                        if (rx == last_bit) begin
                            same_cnt <= same_cnt + 3'd1;
                            if (stuff_on && (same_cnt == 3'd4)) stuff_exp <= 1'b1;
                        end else begin
                            last_bit <= rx;
                            same_cnt <= 3'd1;
                        end

                        case (field)
                        F_SOF: begin
                            if (rx) begin                  // SOF must be dominant
                                err      <= 1'b1;
                                in_frame <= 1'b0;
                            end else begin
                                field <= F_ID;
                                fidx  <= 6'd0;
                            end
                        end
                        F_ID: begin
                            id_sh <= {id_sh[27:0], rx};
                            if (fidx == 6'd10) begin
                                field <= F_RTR;
                                fidx  <= 6'd0;
                            end else begin
                                fidx <= fidx + 6'd1;
                            end
                        end
                        F_RTR: begin
                            slot1 <= rx;                   // RTR, or SRR when extended
                            field <= F_IDE;
                            fidx  <= 6'd0;
                        end
                        F_IDE: begin
                            fidx <= 6'd0;
                            if (rx) begin
                                if (!slot1) begin          // SRR must be recessive
                                    err      <= 1'b1;
                                    in_frame <= 1'b0;
                                end else begin
                                    field <= F_EID;
                                end
                            end else begin
                                ext_sh <= 1'b0;
                                field  <= F_R0;
                            end
                        end
                        F_EID: begin
                            id_sh <= {id_sh[27:0], rx};
                            if (fidx == 6'd17) begin
                                field <= F_RTR2;
                                fidx  <= 6'd0;
                            end else begin
                                fidx <= fidx + 6'd1;
                            end
                        end
                        F_RTR2: begin
                            slot2  <= rx;                  // RTR of an extended frame
                            ext_sh <= 1'b1;
                            field  <= F_R1;
                            fidx   <= 6'd0;
                        end
                        F_R1: begin
                            if (rx) begin                  // recessive FDF = CAN FD
                                err      <= 1'b1;
                                in_frame <= 1'b0;
                            end else begin
                                field <= F_R0;
                            end
                        end
                        F_R0: begin
                            if (rx) begin                  // recessive FDF (or reserved)
                                err      <= 1'b1;
                                in_frame <= 1'b0;
                            end else begin
                                field <= F_DLC;
                                fidx  <= 6'd0;
                            end
                        end
                        F_DLC: begin
                            dlc_sh <= {dlc_sh[2:0], rx};
                            if (fidx == 6'd3) begin
                                fidx <= 6'd0;
                                if (remote_bit(dlc_sh, rx)) begin
                                    len_sh <= 8'd0;        // remote: no data bytes
                                end else if ({1'b0, dlc_sh[2:0], rx} > 5'd8) begin
                                    len_sh <= 8'd8;        // DLC 9..15 mean 8 bytes
                                end else begin
                                    len_sh <= {4'd0, dlc_sh[2:0], rx};
                                end
                                if (remote_bit(dlc_sh, rx) || ({1'b0, dlc_sh[2:0], rx} == 5'd0)) begin
                                    field      <= F_CRC;
                                    crc_active <= 1'b0;
                                end else begin
                                    field    <= F_DATA;
                                    byte_bit <= 3'd0;
                                    byte_idx <= 3'd0;
                                end
                            end else begin
                                fidx <= fidx + 6'd1;
                            end
                        end
                        F_DATA: begin
                            byte_sh <= {byte_sh[6:0], rx};
                            if (byte_bit == 3'd7) begin
                                data_sh[{byte_idx, 3'b000} +: 8] <= {byte_sh[6:0], rx};
                                byte_bit <= 3'd0;
                                byte_idx <= byte_idx + 3'd1;
                                if (byte_idx == (len_sh[2:0] - 3'd1)) begin
                                    field      <= F_CRC;
                                    fidx       <= 6'd0;
                                    crc_active <= 1'b0;
                                end
                            end else begin
                                byte_bit <= byte_bit + 3'd1;
                            end
                        end
                        F_CRC: begin
                            rx_crc <= {rx_crc[13:0], rx};
                            if (fidx == 6'd14) begin
                                fidx <= 6'd0;
                                if ({rx_crc[13:0], rx} == crc_reg) begin
                                    crc_ok <= 1'b1;
                                    if (stuff_on && (same_cnt == 3'd4) && (rx == last_bit)) begin
                                        field <= F_CSTUF;      // stuff bit follows the CRC
                                    end else begin
                                        field    <= F_CDEL;
                                        stuff_on <= 1'b0;
                                    end
                                end else begin
                                    err      <= 1'b1;      // CRC mismatch
                                    in_frame <= 1'b0;
                                end
                            end else begin
                                fidx <= fidx + 6'd1;
                            end
                        end
                        F_CSTUF: begin
                            // one stuff bit (or a stuff error) must occupy this slot
                            err      <= 1'b1;
                            in_frame <= 1'b0;
                        end
                        F_CDEL: begin
                            if (!rx) begin
                                err      <= 1'b1;          // form error
                                in_frame <= 1'b0;
                            end else begin
                                field <= F_ACK;
                            end
                        end
                        F_ACK: begin
                            field <= F_ADEL;               // value ignored, we drive it
                        end
                        F_ADEL: begin
                            if (!rx) begin
                                err      <= 1'b1;
                                in_frame <= 1'b0;
                            end else begin
                                field <= F_EOF;
                                fidx  <= 6'd0;
                            end
                        end
                        F_EOF: begin
                            if (!rx) begin
                                err      <= 1'b1;
                                in_frame <= 1'b0;
                            end else if (fidx == 6'd6) begin
                                frame      <= 1'b1;
                                in_frame   <= 1'b0;
                                after_good <= 1'b1;
                                id         <= id_sh;
                                ext        <= ext_sh;
                                dlc        <= dlc_sh;
                                len        <= len_sh;
                                data       <= data_sh;
                            end else begin
                                fidx <= fidx + 6'd1;
                            end
                        end
                        default: begin
                            err      <= 1'b1;
                            in_frame <= 1'b0;
                        end
                        endcase
                    end
                end
            end
        end
    end

    // ---- ACK slot: exactly one bit time, as early as the sample allows ----
    always @(posedge clk) begin
        if (rst) begin
            ack_pend <= 1'b0;
            ack_run  <= 1'b0;
            ack_dly  <= 16'd0;
            ack_len  <= 16'd0;
            tx_dom   <= 1'b0;
        end else if (!enable || !in_frame) begin
            ack_pend <= 1'b0;
            ack_run  <= 1'b0;
            tx_dom   <= 1'b0;
        end else if (ack_evt) begin
            ack_pend <= 1'b1;
            // clocks left, measured at the decision edge, until the ACK bit starts
            ack_dly  <= (bl > sp + 16'd4) ? (bl - sp - 16'd4) : 16'd0;
            ack_run  <= 1'b0;
            tx_dom   <= 1'b0;
        end else if (ack_pend) begin
            if (ack_dly != 16'd0) begin
                ack_dly <= ack_dly - 16'd1;
            end else begin
                ack_pend <= 1'b0;
                ack_run  <= 1'b1;
                ack_len  <= bl - 16'd1;
                tx_dom   <= 1'b1;
            end
        end else if (ack_run) begin
            if (ack_len == 16'd0) begin
                ack_run <= 1'b0;
                tx_dom  <= 1'b0;
            end else begin
                ack_len <= ack_len - 16'd1;
            end
        end
    end

    // A remote frame has no data bytes, so its DLC means "this many were requested". RTR is
    // slot1 in a standard frame (the bit after the base ID) but slot2 in an extended one: slot1
    // holds SRR there, which is recessive in every extended frame -- reading it as RTR turned
    // every extended frame into a remote frame with no data, and the receiver then took the data
    // bits for the CRC and dropped the frame.
    function remote_bit;
        input [3:0] d;
        input       b;
        begin
            remote_bit = ext_sh ? slot2 : slot1;
        end
    endfunction

endmodule
