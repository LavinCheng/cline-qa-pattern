# SkyWater SKY130 Open-Source PDK (Public Rules Subset)
Grid: 5 nm

Layer M1_NET = MET1 NOT MET1_SLOT
Layer M2_NET = MET2 NOT MET2_SLOT

## Metal width and wide-metal spacing
- m1.1: width(MET1) >= 140 nm
- m1.2: spacing(M1_NET) >= 140 nm
  when width >= 140 nm
  tier width >= 3000 nm : 280 nm
- m2.1: width(MET2) >= 140 nm
- m2.2: spacing(M2_NET) >= 140 nm
  when width >= 140 nm
  tier width >= 3000 nm : 280 nm
- m3.1: width(MET3) >= 300 nm
- m3.2: spacing(MET3) >= 300 nm

## Via sizing and baseline all-sides enclosure
- via.1a: width(VIA1) >= 150 nm
- via.2: spacing(VIA1) >= 170 nm
- via.4a: enclosure(MET1, VIA1) >= 55 nm
- m2.4: enclosure(MET2, VIA1) >= 55 nm
- via2.1a: width(VIA2) >= 200 nm
- via2.2: spacing(VIA2) >= 200 nm
- via2.4: enclosure(MET2, VIA2) >= 40 nm
