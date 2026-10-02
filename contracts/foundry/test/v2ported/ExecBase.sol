// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {Test} from "forge-std/Test.sol";
import {PoolKey} from "arb/ExecSimArbV4.sol";
import {ArbExecutorV2} from "arb/ArbExecutorV2.sol";
import {
    MockERC20,
    MockWETH,
    MockArbSys,
    MockMorpho,
    MockV3Pool,
    MockV2Pair,
    MockPoolManager,
    CallbackAccomplice,
    ProgrammableOwner,
    TK
} from "./mocks/Mocks.sol";

/// Shared fixture. The executor under test is deployed from the PINNED creation bytecode
/// (contracts/build/ArbExecutorV2.creation.hex), i.e. the exact artifact A1 pins in the repo.
/// Mocks are etched onto the hard-coded Morpho / PoolManager / WETH / ArbSys addresses.
abstract contract ExecBaseV2Ported is Test {
    address internal constant MORPHO = 0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010;
    address internal constant PM = 0x8366a39CC670B4001A1121B8F6A443A643e40951;
    address internal constant WETH = 0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73;
    address internal constant ARBSYS = 0x0000000000000000000000000000000000000064;

    uint256 internal constant BLOCK_NOW = 500;
    uint256 internal constant SEED_Q = 7e18; // pre-existing profit balances held by the executor
    uint256 internal constant SEED_B = 3e18;
    uint256 internal constant SEED_X = 2e18;
    uint256 internal constant SEED_WETH = 1e18;
    uint256 internal constant SEED_ETH = 5e18;

    ArbExecutorV2 internal exec;
    MockERC20 internal Q;
    MockERC20 internal B;
    MockERC20 internal X;
    address internal owner;
    address internal attacker;

    function setUp() public virtual {
        owner = makeAddr("owner");
        attacker = makeAddr("attacker");

        vm.etch(MORPHO, address(new MockMorpho()).code);
        vm.etch(PM, address(new MockPoolManager()).code);
        vm.etch(WETH, address(new MockWETH()).code);
        vm.etch(ARBSYS, address(new MockArbSys()).code);
        MockArbSys(ARBSYS).setBlock(BLOCK_NOW);

        Q = new MockERC20();
        B = new MockERC20();
        X = new MockERC20();

        exec = _deployPinned(owner);
        require(exec.owner() == owner, "fixture: owner");

        // Liquidity
        Q.mint(MORPHO, 1_000_000e18);
        MockWETH(payable(WETH)).mint(MORPHO, 1_000e18);
        vm.deal(WETH, 2_000 ether); // backing for WETH withdraw()
        Q.mint(PM, 1_000_000e18);
        B.mint(PM, 1_000_000e18);
        vm.deal(PM, 1_000 ether);
        MockWETH(payable(WETH)).mint(PM, 100e18);

        // Pre-existing executor holdings (profit / dust) that must never be lost.
        Q.mint(address(exec), SEED_Q);
        B.mint(address(exec), SEED_B);
        X.mint(address(exec), SEED_X);
        MockWETH(payable(WETH)).mint(address(exec), SEED_WETH);
        vm.deal(address(exec), SEED_ETH);
    }

    // ---------------------------------------------------------------- deployment

    function _readHex(string memory path) internal view returns (bytes memory) {
        return vm.parseBytes(vm.trim(vm.readFile(path)));
    }

    function _deployPinned(address deployer) internal returns (ArbExecutorV2 e) {
        bytes memory code = _readHex("../build/ArbExecutorV2.creation.hex");
        vm.startPrank(deployer);
        address a;
        assembly {
            a := create(0, add(code, 0x20), mload(code))
        }
        vm.stopPrank();
        require(a != address(0), "pinned creation failed");
        e = ArbExecutorV2(payable(a));
    }

    // ---------------------------------------------------------------- builders

    function _mkV3(address t0, address t1, uint256 bps01, uint256 bps10, uint256 liq0, uint256 liq1)
        internal
        returns (MockV3Pool p)
    {
        p = new MockV3Pool(t0, t1);
        p.setRates(bps01, bps10);
        if (liq0 > 0) MockERC20(t0).mint(address(p), liq0);
        if (liq1 > 0) MockERC20(t1).mint(address(p), liq1);
    }

    function _mkV2(address t0, address t1, uint256 r0, uint256 r1) internal returns (MockV2Pair p) {
        p = new MockV2Pair(t0, t1);
        MockERC20(t0).mint(address(p), r0);
        MockERC20(t1).mint(address(p), r1);
        p.sync();
    }

    function _v3Leg(address pool) internal pure returns (bytes memory) {
        return abi.encode(pool);
    }

    function _v2Leg(address pair, uint16 fee) internal pure returns (bytes memory) {
        return abi.encode(uint8(2), pair, fee);
    }

    function _v4Leg(address c0, address c1) internal pure returns (bytes memory) {
        return abi.encode(PoolKey({currency0: c0, currency1: c1, fee: 500, tickSpacing: 10, hooks: address(0)}));
    }

    function _plan(
        bytes memory legA,
        bytes memory legB,
        address quote,
        address base,
        uint8 dir,
        uint256 amountIn,
        uint256 minProfit
    ) internal view returns (ArbExecutorV2.ArbPlan memory p) {
        p.legA = legA;
        p.legB = legB;
        p.tokenQuote = quote;
        p.tokenBase = base;
        p.direction = dir;
        p.amountIn = amountIn;
        p.minProfit = minProfit;
        p.deadline = block.timestamp + 1000;
        p.maxBlockNumber = BLOCK_NOW + 1000;
    }

    /// Default profitable round trip: Q -> B on a 1:1 V3 pool, B -> Q on a V2 pair priced 1000B : 1100Q.
    function _honest() internal returns (MockV3Pool v3, MockV2Pair v2, ArbExecutorV2.ArbPlan memory p) {
        v3 = _mkV3(address(Q), address(B), 10000, 10000, 0, 1_000_000e18);
        v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);
        p = _plan(_v3Leg(address(v3)), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
    }

    // ---------------------------------------------------------------- balances

    struct Bals {
        uint256 q;
        uint256 b;
        uint256 x;
        uint256 w;
        uint256 eth;
    }

    function _bals(address who) internal view returns (Bals memory r) {
        r.q = Q.balanceOf(who);
        r.b = B.balanceOf(who);
        r.x = X.balanceOf(who);
        r.w = MockERC20(WETH).balanceOf(who);
        r.eth = who.balance;
    }

    function _eq(Bals memory a, Bals memory b) internal pure returns (bool) {
        return a.q == b.q && a.b == b.b && a.x == b.x && a.w == b.w && a.eth == b.eth;
    }

    function _assertEq(Bals memory a, Bals memory b, string memory tag) internal pure {
        assertEq(a.q, b.q, string.concat(tag, ": Q"));
        assertEq(a.b, b.b, string.concat(tag, ": B"));
        assertEq(a.x, b.x, string.concat(tag, ": X"));
        assertEq(a.w, b.w, string.concat(tag, ": WETH"));
        assertEq(a.eth, b.eth, string.concat(tag, ": ETH"));
    }

    function _assertGe(Bals memory after_, Bals memory before_, string memory tag) internal pure {
        assertGe(after_.q, before_.q, string.concat(tag, ": Q"));
        assertGe(after_.b, before_.b, string.concat(tag, ": B"));
        assertGe(after_.x, before_.x, string.concat(tag, ": X"));
        assertGe(after_.w, before_.w, string.concat(tag, ": WETH"));
        assertGe(after_.eth, before_.eth, string.concat(tag, ": ETH"));
    }

    function _run(ArbExecutorV2.ArbPlan memory p) internal {
        vm.prank(owner);
        exec.executeArb(p);
    }

    function _tryRun(ArbExecutorV2.ArbPlan memory p) internal returns (bool ok, bytes memory ret) {
        vm.prank(owner);
        (ok, ret) = address(exec).call(abi.encodeCall(ArbExecutorV2.executeArb, (p)));
    }

    function _errStr(bytes memory ret) internal pure returns (string memory) {
        if (ret.length < 4) return "<empty/short revert>";
        bytes4 sel;
        assembly {
            sel := mload(add(ret, 32))
        }
        if (sel != 0x08c379a0) return "<non-Error(string) revert>";
        bytes memory body = new bytes(ret.length - 4);
        for (uint256 i; i < body.length; i++) {
            body[i] = ret[i + 4];
        }
        return abi.decode(body, (string));
    }
}
