# Compute board (主控板)

40 x 34 mm, the same outline as the capture board, which hangs underneath. No mounting holes: the board rests on a ledge in the case and the lid clamps it through the module. One solder-down Qualcomm module carries processor, memory, storage and power management; this board adds the 24 V power stage, Wi-Fi, USB-C and the mezzanine.

**Layout is blocked.** Thundercomm releases the module's pad map only under NDA. `kicad/uno_compute.kicad_pcb` therefore holds only the outline and the capture-board connector P1 with its nets. The module leaves 0.5 mm of board on every side, so the outline cannot shrink further without a smaller module. Everything else is drawn as labelled planning rectangles. Source: `tools/compute.py`.

## Module

**Thundercomm TurboX C8750** (Qualcomm Dragonwing Q-8750, 3 nm): eight Qualcomm Oryon cores, not Cortex, with prime cores up to 4.32 GHz and performance cores up to 3.53 GHz; Adreno 830 GPU; 16 GB + 128 GB on the module. Same 39 x 33 x 2.75 mm LGA size as the C8550 it replaces.

| What changed with this module | |
|---|---|
| CPU | Oryon cores up to 4.32 GHz, in place of Cortex cores up to 3.2 GHz |
| PCIe | one port (Gen3, 2 lanes), in place of two. It goes to the AI accelerator; the capture board moved to SPI to make that possible |
| NPU | the vendors publish no TOPS figure for this chip, so the design claims only the accelerator's 214 TOPS |

The AI accelerator is an **Axelera Metis M.2 card** (214 TOPS INT8, 3.5 to 9 W, about $290) on that PCIe port. It is a 4-lane device and runs on one lane here. It goes in the second case, `case/uno_case_ai.scad` (90.5 x 37.7 x 65.2 mm), as Axelera's fan-cooled version, fitted through a door underneath. Connectors fill all four sides of the stack, so its PCIe link is a flex with two narrow tails down the corners of one long wall: one lane, about 1 GB/s. The carrier board with the M.2 socket and the flex are not designed.

**Not confirmed for the C8750:** that its pads match the C8550's (only the outline is known to match), how many camera inputs it has, its power draw, and a Linux release with working SPI, camera and PCIe. The C8550 (48 TOPS NPU, two PCIe ports, Cortex cores) remains the fallback on the same outline.

## Planned parts

| Function | Requirement | Chosen |
|---|---|---|
| Capture-board link P1 | Hirose DF40C-80DP-0.4V(51) | Yes, placed |
| Input protection | TVS, ideal diode, eFuse for the 24 V battery | No; needs the battery transient specification |
| Main buck | 18-36 V to 3.8 V at 6 A, under 2.5 mm tall; module and Wi-Fi only, about 14 W peak of 22.8 W | No |
| 5 V rail | Buck from the battery, 18-36 V to 5 V at 4 A, under 2.5 mm tall: capture board 1.45 A, USB-C and the 12 V camera buck | No |
| Camera supply | 18-36 V to 12 V at 4 A, protected and quiet enough for the images, on J1's 16 VCAM pins. It crosses the capture board and leaves on J2, so each card takes camera power from its own connector | No |
| AI accelerator | Axelera Metis M.2 2280 on an M-key socket, the module's PCIe port (Gen3, 2 lanes), own 3.3 V 4 A buck from the battery | Card chosen; socket and buck not |
| Wi-Fi / Bluetooth | Wi-Fi 6 module on USB | No |
| USB-C x 4, 24 V input, 2 x u.FL, debug pads | Four USB-C ports, as on a laptop: three full function (USB 3.1 + DisplayPort + 5 V in or out) and one data-only. All are mid-mount, sunk 2.6 mm, because the capture board hangs 4.0 mm underneath | No |
| Fan header and fan | 2-pin side-entry header at the board edge, 5 V switched by the module; 30 x 30 x 7 mm fan | No |

Module interfaces: four camera inputs (2 lanes each) fed directly by the deserializers through J1; SPI, interrupt and PPS to the FPGA at 1.8 V; PCIe Gen3 x2 to the AI accelerator; USB to Wi-Fi; USB-C with DisplayPort.

Estimated power is about 18 W typical and 33 W peak with the accelerator (14 W and 24 W without). The lid of the case is a finned heat sink with a 30 x 30 x 7 mm, 5 V fan, so the board needs a fan header at its edge; see `case/README.md` for the cooling estimate.

## Open items

1. **Thundercomm hardware package under NDA:** pad map, land pattern, design guide, reference carrier schematic.
2. **5 V rail.** It now comes from the battery through its own 3 A buck. As a boost from 3.8 V it took the main buck to 23.7 W of its 22.8 W at peak.
3. **Linux for the C8750** with working camera inputs, SPI and PCIe root port, confirmed in writing; otherwise fall back to the C8550.
4. **Pad compatibility** of the C8750 with the C8550 land pattern, from Thundercomm.
5. **Benchmark the real model** on a development kit; get price and lead time.
6. **Low-profile parts:** two inductors (6 A and 3 A) and a 24 V connector under 2.5 mm; a mid-mount USB-C receptacle of 3.1 mm or less below the board.

## Sources

- Thundercomm C8550: https://www.thundercomm.com/product/c8550-som/ and C6490P: https://www.thundercomm.com/product/c6490p-som/
- Qualcomm Linux supported chips: https://docs.qualcomm.com/doc/80-70022-115/topic/soc.html
- Qualcomm YOLOv8 latencies: https://huggingface.co/qualcomm/YOLOv8-Detection-Quantized
