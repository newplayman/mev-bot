# T395 report

[DONE] Offline codec, strict adapter, and tamper contract are executable and verified.

- Frozen `g2_live_shadow.rs` SHA: `ee406d02336bae0ecd0c7c93200fea5f4613431babee1988e7d850ba380b564e`; `g2_calldata.rs` SHA: `fa94e00f53e306afc537c51bb71c899b8c138cf071b18a78f2764fbb560d4224`.
- Release build ran on d3-111 with nice 10, `-j2`, offline Cargo, 4 GiB per-process address-space cap; recorded high-water RSS was 266180 KiB; AMDROOT is about 600 MiB.
- T373 unsigned vector: 900 bytes, SHA-256 `776b1905ea74a4187dee401a36ba43a33cc798b916ee649bbe969375d6f3fed2`; frozen encoder roundtrip matched.
- Missing-input CLI refusal passed. Tamper contract passed: baseline `BOUND`; 9 source/anchor/rebuild tamper cases `MISMATCH`; 21 codec mutations changed SHA, and poolKey length mutation changed encoded size.
- v31c natural would-send row and its raw calldata are absent from supplied inputs; `MISSING-FIELDS.json` lists the complete row-level gap. The loopback summary is not natural evidence.
- New RPC calls: 0. Economic status `UNKNOWN`; production admission `NOT GRANTED`.

Machine-readable command stdout/stderr/return codes, PIDs, timings, hashes, inputs, and outputs are in AMDROOT `commands/` and `T395-MANIFEST.json`; frozen source and run pins are in [FROZEN-INPUTS.json](FROZEN-INPUTS.json).
