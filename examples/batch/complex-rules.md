# Synthetic Complex PDK QA Suite (Desensitized)
Grid: 5 nm

Layer M1_RAW = (M1_DRAW AND M1_MASK) NOT M1_CUT
Layer M1_FIN = (M1_RAW OR M1_FILL) XOR M1_BLK
Layer M2_BUS = (M2_DRAW NOT M2_SLOT) AND M2_GATE
Layer POLY_ACT = (POLY_DRAW AND OD_REGION) NOT POLY_TRIM
Layer ACT_WIN = (M1_RAW OR M2_BUS) NOT KEEP_OUT

## 1. Banded off-grid spacing on derived layer with guards and waiver
- M1.S.10: spacing(M1_FIN) > 77 nm
  when width >= 112 nm and prl > 203 nm
  tier width >= 180 nm : 105 nm
  tier width >= 300 nm : 145 nm
  tier width >= 460 nm : 195 nm
  except both inside M1_WAIVE

## 2. Rising and falling width-stepped spacing with waiver
- M2.S.22: spacing(M2_BUS) >= 65 nm
  when width >= 90 nm and prl >= 160 nm
  tier width >= 200 nm : 115 nm
  tier width >= 340 nm : 85 nm
  except both inside M2_EXEMPT

## 3. PRL-only guarded spacing on 7-mask derived region
- M1.S.31: spacing(ACT_WIN) > 0.052 um
  when prl > 0.145 um
  tier width >= 240 nm : 0.095 um

## 4. Width-only guarded spacing with two-level derivation and waiver
- PO.S.08: spacing(POLY_ACT) >= 45 nm
  when width > 62 nm
  except both inside PO_MARK

## 5. Multi-level derived minimum width checks
- M1.W.01: width(M1_FIN) >= 35 nm
- M2.W.02: width(M2_BUS) > 0.042 um
- PO.W.03: width(POLY_ACT) >= 28 nm
- ACT.W.04: width(ACT_WIN) > 30 nm

## 6. Enclosure checks across metal/via levels
| ID | Rule |
| --- | --- |
| V1.E.01 | enclosure(M1_DRAW, V1_CUT) >= 25 nm |
| V2.E.02 | enclosure(M2_DRAW, V2_CUT) > 0.032 um |
| CT.E.03 | M1_DRAW 对 CT_HOLE 的最小包围距离 ≥ 20 nm |
