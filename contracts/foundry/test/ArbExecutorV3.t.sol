// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {Test} from "forge-std/Test.sol";
import {ArbExecutorV3} from "arb/ArbExecutorV3.sol";
import {MockERC20, MockV3Pool, MockPoolManager} from "./mocks/Mocks.sol";
import {PoolKey} from "arb/ExecSimArbV4.sol";

contract ArbSysMockV3 { function arbBlockNumber() external pure returns (uint256) { return 100; } }
contract WethMockV3 is MockERC20 {
    function deposit() external payable { balanceOf[msg.sender] += msg.value; totalSupply += msg.value; }
    function withdraw(uint256 amount) external { balanceOf[msg.sender] -= amount; totalSupply -= amount; (bool ok,) = msg.sender.call{value: amount}(""); require(ok); }
}
contract MorphoMockV3 {
    function flashLoan(address token, uint256 amount, bytes calldata data) external {
        IERC20V3(token).transfer(msg.sender, amount);
        IMorphoCallbackV3(msg.sender).onMorphoFlashLoan(amount, data);
        IERC20V3(token).transferFrom(msg.sender, address(this), amount);
    }
}
interface IMorphoCallbackV3 { function onMorphoFlashLoan(uint256,bytes calldata) external; }
interface IERC20V3 { function transfer(address,uint256) external returns(bool); function transferFrom(address,address,uint256) external returns(bool); }
contract PairV3Mock {
    address public token0; address public token1; uint112 public r0; uint112 public r1;
    constructor(address a,address b,uint112 x,uint112 y) { token0=a; token1=b; r0=x; r1=y; }
    function getReserves() external view returns(uint112,uint112,uint32) { return (r0,r1,0); }
    function swap(uint256 o0,uint256 o1,address to,bytes calldata) external { if(o0>0) IERC20V3(token0).transfer(to,o0); if(o1>0) IERC20V3(token1).transfer(to,o1); }
}

contract ArbExecutorV3Test is Test {
    address constant MORPHO = 0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010;
    address constant WETH = 0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73;
    address constant ARBSYS = 0x0000000000000000000000000000000000000064;
    address constant PM = address(0x1234);
    ArbExecutorV3 exec;
    MockERC20 q;
    MockERC20 b;
    MockERC20 c;
    MockERC20 d;

    function setUp() public {
        vm.etch(ARBSYS, address(new ArbSysMockV3()).code);
        vm.etch(MORPHO, address(new MorphoMockV3()).code);
        vm.etch(WETH, address(new WethMockV3()).code);
        vm.etch(PM, address(new MockPoolManager()).code);
        exec = new ArbExecutorV3(PM);
        q = new MockERC20(); b = new MockERC20(); c = new MockERC20(); d = new MockERC20();
        q.mint(MORPHO, 1_000_000 ether);
        MockERC20(WETH).mint(MORPHO, 1_000 ether);
        vm.deal(WETH, 1_000 ether);
        vm.warp(1000);
    }

    function _leg(uint8 venue, address pool, address tin, address tout, bool z, bytes memory key, uint256 minOut) private pure returns (ArbExecutorV3.Leg memory) {
        return ArbExecutorV3.Leg(venue, pool, key, tin, tout, z, 0, minOut);
    }
    function _plan(uint256 n) private view returns (ArbExecutorV3.ArbPlanN memory p) {
        p.legs = new ArbExecutorV3.Leg[](n);
        p.tokenQuote = address(q); p.amountIn = 100 ether; p.deadline = 2000; p.maxBlockNumber = 100;
    }

    function testRejectOneAndFiveLegsAndBrokenChain() public {
        ArbExecutorV3.ArbPlanN memory p = _plan(1);
        vm.expectRevert("BAD_LEG_COUNT"); exec.executeArbN(p);
        p = _plan(5); vm.expectRevert("BAD_LEG_COUNT"); exec.executeArbN(p);
        p = _plan(2); p.legs[0] = _leg(3,address(1),address(q),address(b),true,"",0);
        p.legs[1] = _leg(3,address(2),address(0x9999),address(q),false,"",0);
        vm.expectRevert("BROKEN_CHAIN"); exec.executeArbN(p);
    }
    function testDeadlineAndBlockHeight() public {
        ArbExecutorV3.ArbPlanN memory p = _plan(2);
        p.legs[0] = _leg(3,address(1),address(q),address(b),true,"",0);
        p.legs[1] = _leg(3,address(2),address(b),address(q),false,"",0);
        p.deadline = 999; vm.expectRevert("EXPIRED"); exec.executeArbN(p);
        p.deadline = 2000; p.maxBlockNumber = 99; vm.expectRevert("BLOCK_TOO_HIGH"); exec.executeArbN(p);
    }
    function testNonOwnerAndForgedCallbacks() public {
        vm.prank(address(0xBEEF)); vm.expectRevert("ONLY_OWNER"); exec.executeArbN(_plan(2));
        vm.expectRevert("UNEXPECTED_V3_POOL"); exec.uniswapV3SwapCallback(1, -1, "");
        vm.expectRevert("ONLY_ACTIVE_PM"); exec.unlockCallback("");
    }
    function testGuardFailureEmitsSkipWithoutFlashLoan() public {
        ArbExecutorV3.ArbPlanN memory p = _plan(2);
        p.legs[0] = _leg(2,address(0x4567),address(q),address(b),true,abi.encode(uint24(30)),0);
        p.legs[1] = _leg(2,address(0x4568),address(b),address(q),false,abi.encode(uint24(30)),0);
        ArbExecutorV3.PoolGuard[] memory gs = new ArbExecutorV3.PoolGuard[](1);
        gs[0] = ArbExecutorV3.PoolGuard(0, 1, 2, 0);
        vm.expectEmit(false,false,false,true); emit ArbExecutorV3.ArbSkipped(0, 0);
        exec.executeArbNGuarded(p, gs);
        assertEq(q.balanceOf(address(exec)), 0);
    }

    function testTwoLegV2ProfitAndMinProfitHardFloor() public {
        PairV3Mock first = new PairV3Mock(address(q),address(b),100 ether,200 ether);
        PairV3Mock second = new PairV3Mock(address(b),address(q),100 ether,400 ether);
        b.mint(address(first),1000 ether); q.mint(address(second),1000 ether);
        ArbExecutorV3.ArbPlanN memory p = _plan(2);
        p.legs[0] = _leg(2,address(first),address(q),address(b),true,abi.encode(uint24(30)),0);
        p.legs[1] = _leg(2,address(second),address(b),address(q),true,abi.encode(uint24(30)),0);
        p.minProfit = 150 ether;
        vm.expectRevert("INSUFFICIENT_PROFIT"); exec.executeArbN(p);
        p.minProfit = 1 ether; exec.executeArbN(p);
        assertGt(q.balanceOf(address(exec)), 1 ether);
    }

    function testLegMinOutReverts() public {
        PairV3Mock first = new PairV3Mock(address(q),address(b),100 ether,200 ether);
        PairV3Mock second = new PairV3Mock(address(b),address(q),100 ether,400 ether);
        b.mint(address(first),1000 ether); q.mint(address(second),1000 ether);
        ArbExecutorV3.ArbPlanN memory p = _plan(2);
        p.legs[0] = _leg(2,address(first),address(q),address(b),true,abi.encode(uint24(30)),200 ether);
        p.legs[1] = _leg(2,address(second),address(b),address(q),true,abi.encode(uint24(30)),0);
        vm.expectRevert("MIN_OUT"); exec.executeArbN(p);
    }

    function testThreeAndFourLegSuccess() public {
        PairV3Mock p0 = new PairV3Mock(address(q),address(b),10000 ether,20000 ether);
        PairV3Mock p1 = new PairV3Mock(address(b),address(c),10000 ether,20000 ether);
        PairV3Mock p2 = new PairV3Mock(address(c),address(q),10000 ether,20000 ether);
        b.mint(address(p0),100000 ether); c.mint(address(p1),100000 ether); q.mint(address(p2),100000 ether);
        ArbExecutorV3.ArbPlanN memory p = _plan(3);
        p.legs[0] = _leg(2,address(p0),address(q),address(b),true,abi.encode(uint24(30)),0);
        p.legs[1] = _leg(2,address(p1),address(b),address(c),true,abi.encode(uint24(30)),0);
        p.legs[2] = _leg(2,address(p2),address(c),address(q),true,abi.encode(uint24(30)),0);
        p.minProfit = 1 ether; exec.executeArbN(p);

        PairV3Mock p3 = new PairV3Mock(address(c),address(d),10000 ether,20000 ether);
        PairV3Mock p4 = new PairV3Mock(address(d),address(q),10000 ether,20000 ether);
        d.mint(address(p3),100000 ether); q.mint(address(p4),100000 ether);
        p = _plan(4);
        p.legs[0] = _leg(2,address(p0),address(q),address(b),true,abi.encode(uint24(30)),0);
        p.legs[1] = _leg(2,address(p1),address(b),address(c),true,abi.encode(uint24(30)),0);
        p.legs[2] = _leg(2,address(p3),address(c),address(d),true,abi.encode(uint24(30)),0);
        p.legs[3] = _leg(2,address(p4),address(d),address(q),true,abi.encode(uint24(30)),0);
        p.minProfit = 1 ether; exec.executeArbN(p);
    }

    function testMixedV2V3V4ThreeLegPath() public {
        PairV3Mock v2 = new PairV3Mock(address(q),address(b),10000 ether,20000 ether);
        b.mint(address(v2),100000 ether);
        MockV3Pool v3 = new MockV3Pool(address(b),address(c));
        v3.setRates(11000,10000); c.mint(address(v3),100000 ether);
        MockPoolManager(payable(PM)).setRates(10000,10000); q.mint(PM,100000 ether);
        PoolKey memory key = PoolKey(address(c),address(q),3000,60,address(0));
        ArbExecutorV3.ArbPlanN memory p = _plan(3);
        p.legs[0] = _leg(2,address(v2),address(q),address(b),true,abi.encode(uint24(30)),0);
        p.legs[1] = _leg(3,address(v3),address(b),address(c),true,"",0);
        p.legs[2] = _leg(4,address(0),address(c),address(q),true,abi.encode(key),0);
        p.minProfit = 1 ether;
        exec.executeArbN(p);
        assertGt(q.balanceOf(address(exec)), 1 ether);
    }

    function testNativeQuoteWrappedBorrowAndV4ETHSettlement() public {
        vm.deal(PM, 1000 ether);
        MockPoolManager(payable(PM)).setRates(10000,11000);
        b.mint(PM,1000 ether);
        PoolKey memory first = PoolKey(address(0),address(b),3000,60,address(0));
        PoolKey memory last = PoolKey(address(0),address(b),3000,60,address(0));
        ArbExecutorV3.ArbPlanN memory p = _plan(2);
        p.tokenQuote = address(0);
        p.legs[0] = _leg(4,address(0),address(0),address(b),true,abi.encode(first),0);
        p.legs[1] = _leg(4,address(0),address(b),address(0),false,abi.encode(last),0);
        p.minProfit = 1 ether;
        exec.executeArbN(p);
        assertGt(address(exec).balance, 1 ether);
    }

    function testV4InputSettlementDeltaMustMatchRequest() public {
        MockPoolManager(payable(PM)).setOverride(true,-int128(99 ether),int128(100 ether));
        PoolKey memory first = PoolKey(address(q),address(b),3000,60,address(0));
        PoolKey memory last = PoolKey(address(b),address(q),3000,60,address(0));
        ArbExecutorV3.ArbPlanN memory p = _plan(2);
        p.legs[0] = _leg(4,address(0),address(q),address(b),true,abi.encode(first),0);
        p.legs[1] = _leg(4,address(0),address(b),address(q),false,abi.encode(last),0);
        vm.expectRevert("V4_DELTA"); exec.executeArbN(p);
    }
}
