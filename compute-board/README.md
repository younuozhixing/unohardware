# Compute board (主控板)

40 x 34 mm, the same outline as the capture board, which hangs underneath. No mounting holes: the board rests on a ledge in the case and the lid clamps it through the module. One solder-down Qualcomm module carries processor, memory, storage and power management; this board adds the 24 V power stage, Wi-Fi, USB-C and the mezzanine.

**Layout is blocked.** Thundercomm releases the module's pad map only under NDA. `kicad/uno_compute.kicad_pcb` therefore holds only the outline and the capture-board connector P1 with its nets. The module leaves 0.5 mm of board on every side, so the outline cannot shrink further without a smaller module. Everything else is drawn as labelled planning rectangles. Source: `tools/compute.py`.

## Module

**Thundercomm TurboX C8550** (Qualcomm QCS8550): 39 x 33 x 2.75 mm LGA, 12 GB + 128 GB on the module, single 3.8 V supply. The C6490P (QCS6490) has the same footprint.

| Option | Size | AI (vendor) | Verdict |
|---|---|---|---|
| **Thundercomm C8550** | 39 x 33 mm | 48 TOPS | Chosen: most AI with a usable Linux path at this size |
| Thundercomm C6490P | 39 x 33 mm | 12 TOPS | Bring-up and low-cost variant; best Linux support |
| Quectel SP895BD-AP | 33 x 39 mm | 80 TOPS claimed | One PCIe port, unproven Linux |
| Qualcomm RB5 modules | 45 x 56 mm and up | 15 TOPS | 2020 chip, old kernel, larger |
| Qualcomm IQ-9075 | 65 x 65 mm | 100 TOPS | Too large |

The module alone is roughly Jetson Orin NX class. To get near 300 TOPS the design adds an **Axelera Metis M.2 accelerator card** (214 TOPS INT8, 3.5 to 9 W, about $290) on the module's second PCIe port: 262 TOPS in total, as two devices, not one pool. Wi-Fi moves from PCIe to USB to free that port.

- **The card is 22 x 80 mm**, twice the length of the boards, so it does not fit the present 47.3 x 37.7 x 31.9 mm case. It goes in a second case, `case/uno_case_ai.scad` (90.5 x 37.7 x 42.2 mm): the same stack on a plinth that holds the card on a carrier board. The carrier board, its PCIe flex to this board and the card's cooling are not designed; the lid only cools the module.
- **Faster CPU:** the Thundercomm C8750 (eight Qualcomm Oryon cores up to 4.32 GHz, not Cortex) has the same 39 x 33 mm footprint, but only one PCIe port, which the FPGA needs. It is a drop-in upgrade only without the accelerator, or with a PCIe switch added.
- The card is PCIe Gen3 x4 and will run on two lanes here; confirm the bandwidth is enough for the models used.

## Planned parts

| Function | Requirement | Chosen |
|---|---|---|
| Capture-board link P1 | Hirose DF40C-60DP-0.4V(51) | Yes, placed |
| Input protection | TVS, ideal diode, eFuse for the 24 V battery | No; needs the battery transient specification |
| Main buck | 18-36 V to 3.8 V at 6 A, under 2.5 mm tall; module and Wi-Fi only, about 14 W peak of 22.8 W | No |
| 5 V rail | Buck from the battery, 18-36 V to 5 V at 3 A, under 2.5 mm tall: capture board 2.1 A plus USB-C 0.9 A | No |
| AI accelerator | Axelera Metis M.2 2280 on an M-key socket, PCIe Gen4 port (2 lanes), own 3.3 V 4 A buck from the battery | Card chosen; socket and buck not |
| Wi-Fi / Bluetooth | Wi-Fi 6 module on USB | No |
| Level shifter | 1.8 V to 3.3 V for JTAG, reload, debug UART | No |
| USB-C, 24 V input, 2 x u.FL, debug pads | | No |
| Fan header and fan | 2-pin side-entry header at the board edge, 5 V switched by the module; 30 x 30 x 7 mm fan | No |

Module interfaces: three camera inputs (2 lanes each) fed directly by the deserializers through J1, PCIe Gen3 x1 to the FPGA, PCIe Gen4 x2 to the AI accelerator, USB to Wi-Fi, USB-C with DisplayPort, 1.8 V GPIO directly to PPS, interrupt and PCIe sideband.

Estimated power is about 18 W typical and 33 W peak with the accelerator (14 W and 24 W without). The lid of the case is a finned heat sink with a 30 x 30 x 7 mm, 5 V fan, so the board needs a fan header at its edge; see `case/README.md` for the cooling estimate.

## Open items

1. **Thundercomm hardware package under NDA:** pad map, land pattern, design guide, reference carrier schematic.
2. **5 V rail.** It now comes from the battery through its own 3 A buck. As a boost from 3.8 V it took the main buck to 23.7 W of its 22.8 W at peak.
3. **Linux for the C8550** with working PCIe root port, confirmed in writing; otherwise ship the C6490P.
4. **Free 2-lane PCIe port** for the FPGA after Wi-Fi is connected.
5. **Benchmark the real model** on a development kit; get price and lead time.
6. **Low-profile parts:** two inductors (6 A and 3 A) and a 24 V connector under 2.5 mm; a mid-mount USB-C receptacle of 3.1 mm or less below the board.

## Sources

- Thundercomm C8550: https://www.thundercomm.com/product/c8550-som/ and C6490P: https://www.thundercomm.com/product/c6490p-som/
- Qualcomm Linux supported chips: https://docs.qualcomm.com/doc/80-70022-115/topic/soc.html
- Qualcomm YOLOv8 latencies: https://huggingface.co/qualcomm/YOLOv8-Detection-Quantized
