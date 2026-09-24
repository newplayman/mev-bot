# Provenance: tools/fixtures/capsweep/exec_verify_sample.json

## Source File Information
- **Source File**: `reports/audit8/EXEC_VERIFY_V4_89.json`
- **Source SHA256**: `2c813db51d1d5a598dddc055244570bb805122b914e9dad5ffbafd1a2e4a38f7`
- **Total Selected Candidates**: 16 (verbatim extraction, zero field modifications)

## Extracted Candidate Episode IDs & Coverage Categories

### 1. 12-Candidate Same-Block Cluster (Block 70934846)
All 12 candidates in block 70934846 share pools and collapse into a single cluster (`cluster-70934846-0`) with 1 representative and 11 duplicates:
- `ep-cp-70934846-171348` (Representative, net = 0.917504 USDG, size = 100.0 USDG)
- `ep-cp-70934846-171344` (Duplicate, net = 0.893663 USDG)
- `ep-cp-70934846-171340` (Duplicate, net = 0.888731 USDG)
- `ep-cp-70934846-171338` (Duplicate, net = 0.887183 USDG)
- `ep-cp-70934846-171341` (Duplicate, net = 0.884291 USDG)
- `ep-cp-70934846-171349` (Duplicate, net = 0.882555 USDG)
- `ep-cp-70934846-171347` (Duplicate, net = 0.857579 USDG)
- `ep-cp-70934846-171339` (Duplicate, net = 0.844592 USDG)
- `ep-cp-70934846-171345` (Duplicate, net = 0.826788 USDG)
- `ep-cp-70934846-171343` (Duplicate, net = 0.813673 USDG)
- `ep-cp-70934846-171346` (Duplicate, net = 0.807242 USDG)
- `ep-cp-70934846-171342` (Duplicate, net = 0.784836 USDG)

### 2. Single Candidate Cluster (Block 70809143)
Forms a standalone single-candidate cluster (`cluster-70809143-0`) with 0 duplicates:
- `ep-cp-70809143-155777` (Representative, net = 218.960928 USDG, size = 1000.0 USDG)

### 3. Two Independent Clusters in Same Block (Block 70847089)
Two candidates in block 70847089 do not share pools, forming two independent clusters in the same block:
- `ep-cp-70847089-160549` (Representative of `cluster-70847089-0`, net = 10.872714 USDG, size = 3000.0 USDG)
- `ep-cp-70847089-160556` (Representative of `cluster-70847089-1`, net = 5.707492 USDG, size = 300.0 USDG)

### 4. Unsupported Execution Venue Candidate
Filtered out during deduplication due to `verification_status == "UNSUPPORTED_EXEC_VENUE_V4"`:
- `ep-cp-70886471-167004` (verification_status: UNSUPPORTED_EXEC_VENUE_V4, open_block = 70886471)
