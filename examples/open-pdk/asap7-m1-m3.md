# ASAP7 Open-Source Predictive PDK (Public Rules Subset)
Grid: 1 nm

Layer M1_EFF = M1 NOT M1_CUT
Layer M2_EFF = M2 NOT M2_CUT

## Metal width rules
- M1.W.1: width(M1) >= 18 nm
- M2.W.1: width(M2) >= 18 nm
- M3.W.1: width(M3) >= 18 nm

## Parallel side-to-side spacing
- M1.S.1: spacing(M1_EFF) >= 18 nm
  when prl > 36 nm
- M2.S.1: spacing(M2_EFF) >= 18 nm
  when prl > 36 nm
- M3.S.1: spacing(M3) >= 18 nm
  when prl > 36 nm

## Via cut width
- V0.W.1: width(V0) >= 18 nm
- V1.W.1: width(V1) >= 18 nm
- V2.W.1: width(V2) >= 18 nm
