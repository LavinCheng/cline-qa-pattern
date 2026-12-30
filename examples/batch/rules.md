# Synthetic batch
Grid: 5 nm
Layer ACTIVE_WIRE = (DRAW AND SELECT) NOT CUT
Layer NET_WINDOW = (ACTIVE_WIRE OR AUX) XOR BLOCK

## Tiered spacing on derived regions
- S.17: spacing(NET_WINDOW) >= 80 nm
  when width >= 100 nm and prl > 200 nm
  tier width >= 300 nm : 120 nm
  except both inside WAIVER

## Additional checks
- W.21: width(ACTIVE_WIRE) > 21 nm
- E.35: enclosure(METAL,VIA) >= 15 nm
