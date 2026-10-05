// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {ExecBaseV2} from "./ExecBaseV2.sol";
import {ArbExecutorV2} from "arb/ArbExecutorV2.sol";

/// Ties the tested ArbExecutorV2 bytecode to pinned artifacts in contracts/build and Solidity source.
contract ArtifactV2Test is ExecBaseV2 {
    function _stripMetadata(bytes memory code) internal pure returns (bytes memory out) {
        // Solidity appends CBOR metadata; its length is the last 2 bytes (big-endian).
        uint256 n = code.length;
        uint256 mlen = (uint256(uint8(code[n - 2])) << 8) | uint256(uint8(code[n - 1]));
        out = new bytes(n - mlen - 2);
        for (uint256 i; i < out.length; i++) out[i] = code[i];
    }

    function test_deployedRuntimeEqualsPinnedRuntimeHex_V2() public view {
        bytes memory pinned = _readHex("../build/ArbExecutorV2.runtime.hex");
        assertEq(address(execV2).code.length, pinned.length);
        assertEq(keccak256(address(execV2).code), keccak256(pinned), "tested contract == pinned runtime artifact");
    }

    function test_buildInfo_matchesFiles_V2() public view {
        string memory info = vm.readFile("../build/BUILD_INFO_V2.json");
        bytes memory c = _readHex("../build/ArbExecutorV2.creation.hex");
        bytes memory r = _readHex("../build/ArbExecutorV2.runtime.hex");
        assertEq(vm.parseJsonUint(info, ".creation.bytes"), c.length);
        assertEq(vm.parseJsonUint(info, ".runtime.bytes"), r.length);
        assertEq(vm.parseJsonString(info, ".creation.sha256_of_bytes"), _hex(sha256(c)), "creation sha256");
        assertEq(vm.parseJsonString(info, ".runtime.sha256_of_bytes"), _hex(sha256(r)), "runtime sha256");
        assertEq(vm.parseJsonString(info, ".solc_version"), "0.8.26+commit.8a97fa7a");
        assertEq(vm.parseJsonUint(info, ".optimizer.runs"), 200);
        assertTrue(vm.parseJsonBool(info, ".optimizer.via_ir"));
    }

    function test_pinnedCreationEqualsSourceCompile_modMetadataHash_V2() public view {
        bytes memory pinned = _readHex("../build/ArbExecutorV2.creation.hex");
        bytes memory fromSrc = type(ArbExecutorV2).creationCode;
        assertEq(
            keccak256(_stripMetadata(fromSrc)),
            keccak256(_stripMetadata(pinned)),
            "creation code (without metadata trailer) must match source compile"
        );
    }

    function _hex(bytes32 h) internal pure returns (string memory) {
        bytes memory a = "0123456789abcdef";
        bytes memory s = new bytes(64);
        for (uint256 i; i < 32; i++) {
            s[2 * i] = a[uint8(h[i]) >> 4];
            s[2 * i + 1] = a[uint8(h[i]) & 0x0f];
        }
        return string(s);
    }
}
