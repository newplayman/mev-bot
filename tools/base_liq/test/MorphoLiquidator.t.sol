// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "../contracts/MorphoLiquidator.sol";

interface IMorphoCallbackTest {
    function onMorphoLiquidate(uint256 repaidAssets, bytes calldata data) external;
}

interface IUniCallbackTest {
    function uniswapV3SwapCallback(int256 amount0Delta, int256 amount1Delta, bytes calldata data) external;
}

contract MockToken is IERC20Minimal {
    mapping(address => uint256) public override balanceOf;
    mapping(address => mapping(address => uint256)) public allowance;

    function mint(address to, uint256 amount) external { balanceOf[to] += amount; }
    function approve(address spender, uint256 amount) external override returns (bool) {
        allowance[msg.sender][spender] = amount;
        return true;
    }
    function transfer(address to, uint256 amount) external override returns (bool) {
        require(balanceOf[msg.sender] >= amount, "balance");
        balanceOf[msg.sender] -= amount;
        balanceOf[to] += amount;
        return true;
    }
    function transferFrom(address from, address to, uint256 amount) external override returns (bool) {
        require(allowance[from][msg.sender] >= amount, "allowance");
        require(balanceOf[from] >= amount, "balance");
        allowance[from][msg.sender] -= amount;
        balanceOf[from] -= amount;
        balanceOf[to] += amount;
        return true;
    }
}

contract MockMorpho is IMorphoBlueMinimal {
    uint256 public repay = 9 ether;
    function setRepay(uint256 value) external { repay = value; }
    function liquidate(MarketParams calldata mp, address, uint256 seizedAssets, uint256,
        bytes calldata data) external override returns (uint256, uint256) {
        require(IERC20Minimal(mp.collateralToken).transfer(msg.sender, seizedAssets));
        IMorphoCallbackTest(msg.sender).onMorphoLiquidate(repay, data);
        require(IERC20Minimal(mp.loanToken).transferFrom(msg.sender, address(this), repay));
        return (repay, 0);
    }
}

contract MockUniPool is IUniV3PoolMinimal {
    address public immutable override token0;
    address public immutable override token1;
    uint256 public rate = 1 ether;
    uint256 public inputBps = 10_000;

    constructor(address token0_, address token1_) { token0 = token0_; token1 = token1_; }
    function setRate(uint256 value) external { rate = value; }
    function setInputBps(uint256 value) external { inputBps = value; }
    function swap(address recipient, bool zeroForOne, int256 amountSpecified, uint160,
        bytes calldata data) external override returns (int256 amount0, int256 amount1) {
        uint256 input = uint256(amountSpecified) * inputBps / 10_000;
        uint256 output = input * rate / 1 ether;
        if (zeroForOne) {
            IUniCallbackTest(recipient).uniswapV3SwapCallback(int256(input), -int256(output), data);
            require(IERC20Minimal(token1).transfer(recipient, output));
            return (int256(input), -int256(output));
        }
        IUniCallbackTest(recipient).uniswapV3SwapCallback(-int256(output), int256(input), data);
        require(IERC20Minimal(token0).transfer(recipient, output));
        return (-int256(output), int256(input));
    }
    function attack(address target) external {
        IUniCallbackTest(target).uniswapV3SwapCallback(1, -1, "");
    }
}

contract MockAeroPool is IAeroV2PoolMinimal {
    address public immutable override token0;
    address public immutable override token1;
    uint256 public reserve0;
    uint256 public reserve1;
    bool public immutable stable;
    uint256 public outputBps = 10_000;
    constructor(address t0, address t1, uint256 r0, uint256 r1, bool stable_) {
        token0 = t0; token1 = t1; reserve0 = r0; reserve1 = r1; stable = stable_;
    }
    function setOutputBps(uint256 value) external { outputBps = value; }
    function getAmountOut(uint256 amountIn, address tokenIn) external view override returns (uint256) {
        require(tokenIn == token0 || tokenIn == token1, "token");
        if (stable) return amountIn * 995 / 1_000;
        uint256 reserveIn = tokenIn == token0 ? reserve0 : reserve1;
        uint256 reserveOut = tokenIn == token0 ? reserve1 : reserve0;
        uint256 amountWithFee = amountIn * 997;
        return amountWithFee * reserveOut / (reserveIn * 1_000 + amountWithFee);
    }
    function swap(uint256 amount0Out, uint256 amount1Out, address to, bytes calldata) external override {
        if (amount0Out != 0) require(IERC20Minimal(token0).transfer(to, amount0Out * outputBps / 10_000));
        if (amount1Out != 0) require(IERC20Minimal(token1).transfer(to, amount1Out * outputBps / 10_000));
    }
}

contract NonOwnerCaller {
    function invoke(address target, bytes calldata payload) external returns (bool ok) {
        (ok,) = target.call(payload);
    }
}

contract MorphoLiquidatorTest {
    MockToken internal collateral;
    MockToken internal loan;
    MockMorpho internal morpho;
    MockUniPool internal pool;
    MorphoLiquidator internal liquidator;
    MarketParams internal market;
    address internal borrower = address(0xB0B);

    function setUp() public {
        collateral = new MockToken();
        loan = new MockToken();
        morpho = new MockMorpho();
        pool = new MockUniPool(address(collateral), address(loan));
        liquidator = new MorphoLiquidator(address(this), address(morpho));
        market = MarketParams(address(loan), address(collateral), address(0x11), address(0x22), 0.8 ether);
        collateral.mint(address(pool), 1_000 ether);
        collateral.mint(address(morpho), 1_000 ether);
        loan.mint(address(pool), 1_000 ether);
        loan.mint(address(morpho), 1_000 ether);
    }

    function route() internal view returns (Route memory result) {
        result.hops = new RouteHop[](1);
        result.hops[0] = RouteHop(0, address(pool), true, 1);
    }

    function testLiquidateSwapsRepaysAndRetainsMinProfit() public {
        liquidator.liquidate(market, borrower, 10 ether, route(), 1 ether);
        require(loan.balanceOf(address(liquidator)) == 1 ether, "profit not retained");
        require(loan.balanceOf(address(morpho)) == 1_009 ether, "repay not received");
        require(loan.allowance(address(liquidator), address(morpho)) == 0, "allowance not consumed");
    }

    function testNonOwnerCannotLiquidateOrWithdraw() public {
        Route memory r = route();
        NonOwnerCaller attacker = new NonOwnerCaller();
        bool ok = attacker.invoke(address(liquidator), abi.encodeCall(MorphoLiquidator.liquidate,
            (market, borrower, 10 ether, r, 0)));
        require(!ok, "non-owner liquidate succeeded");
        ok = attacker.invoke(address(liquidator), abi.encodeCall(MorphoLiquidator.withdraw,
            (address(loan), address(this), 1)));
        require(!ok, "non-owner withdraw succeeded");
    }

    function testDirectMorphoCallbackIsRejected() public {
        (bool ok,) = address(liquidator).call(abi.encodeCall(MorphoLiquidator.onMorphoLiquidate,
            (1, bytes(""))));
        require(!ok, "direct callback succeeded");
    }

    function testCallbackFromNonRoutePoolIsRejected() public {
        (bool ok,) = address(pool).call(abi.encodeCall(MockUniPool.attack, (address(liquidator))));
        require(!ok, "unrequested pool callback succeeded");
    }

    function testMinProfitFailureRevertsLiquidation() public {
        (bool ok,) = address(liquidator).call(abi.encodeCall(MorphoLiquidator.liquidate,
            (market, borrower, 10 ether, route(), 2 ether)));
        require(!ok, "insufficient minProfit did not revert");
        require(loan.balanceOf(address(liquidator)) == 0, "reverted call changed balance");
    }

    function testZeroMinProfitRejected() public {
        (bool ok,) = address(liquidator).call(abi.encodeCall(MorphoLiquidator.liquidate,
            (market, borrower, 10 ether, route(), 0)));
        require(!ok, "zero minProfit accepted");
    }

    function testPerHopMinOutIsEnforced() public {
        Route memory r = route();
        r.hops[0].minOut = 11 ether;
        (bool ok,) = address(liquidator).call(abi.encodeCall(MorphoLiquidator.liquidate,
            (market, borrower, 10 ether, r, 1 ether)));
        require(!ok, "hop below minOut accepted");
    }

    function testPartialFillLeavingCollateralReverts() public {
        pool.setInputBps(9_000);
        (bool ok,) = address(liquidator).call(abi.encodeCall(MorphoLiquidator.liquidate,
            (market, borrower, 10 ether, route(), 1)));
        require(!ok, "partial fill left collateral but succeeded");
    }

    function testSwapAmountAboveInt256Reverts() public {
        uint256 tooLarge = uint256(type(int256).max) + 1;
        collateral.mint(address(morpho), tooLarge);
        (bool ok,) = address(liquidator).call(abi.encodeCall(MorphoLiquidator.liquidate,
            (market, borrower, tooLarge, route(), 1)));
        require(!ok, "amount above int256 max accepted");
    }

    function testEmptyRouteRejected() public {
        Route memory r;
        r.hops = new RouteHop[](0);
        (bool ok,) = address(liquidator).call(abi.encodeCall(MorphoLiquidator.liquidate,
            (market, borrower, 10 ether, r, 1)));
        require(!ok, "empty route accepted");
    }

    function testOwnerWithdrawWorks() public {
        loan.mint(address(liquidator), 2 ether);
        liquidator.withdraw(address(loan), address(this), 1 ether);
        require(loan.balanceOf(address(this)) == 1 ether, "owner withdraw failed");
    }

    function testAerodromeV2RoutePaysLoanTokenAndMeetsProfit() public {
        MockAeroPool aero = new MockAeroPool(address(collateral), address(loan), 1_000 ether, 1_000 ether, false);
        collateral.mint(address(aero), 1_000 ether);
        loan.mint(address(aero), 1_000 ether);
        Route memory r;
        r.hops = new RouteHop[](1);
        r.hops[0] = RouteHop(1, address(aero), true, 1);
        liquidator.liquidate(market, borrower, 10 ether, r, 0.5 ether);
        require(loan.balanceOf(address(liquidator)) > 0.5 ether, "Aero route produced insufficient profit");
        require(loan.allowance(address(liquidator), address(morpho)) == 0, "approval remainder");
    }

    function testAerodromeStablePoolUsesPoolQuote() public {
        MockAeroPool aero = new MockAeroPool(address(collateral), address(loan), 1_000 ether, 1_000 ether, true);
        collateral.mint(address(aero), 1_000 ether);
        loan.mint(address(aero), 1_000 ether);
        Route memory r;
        r.hops = new RouteHop[](1);
        r.hops[0] = RouteHop(1, address(aero), true, 1);
        // Stable fixture quote (9.95) exceeds the constant-product quote (<9.9) at this input.
        liquidator.liquidate(market, borrower, 10 ether, r, 0.9 ether);
        require(loan.balanceOf(address(liquidator)) >= 0.9 ether, "stable quote not used");
    }

    function testAeroActualBalanceDeltaEnforcesMinOut() public {
        MockAeroPool aero = new MockAeroPool(address(collateral), address(loan), 1_000 ether, 1_000 ether, false);
        collateral.mint(address(aero), 1_000 ether);
        loan.mint(address(aero), 1_000 ether);
        aero.setOutputBps(9_000);
        Route memory r;
        r.hops = new RouteHop[](1);
        r.hops[0] = RouteHop(1, address(aero), true, 9 ether);
        (bool ok,) = address(liquidator).call(abi.encodeCall(MorphoLiquidator.liquidate,
            (market, borrower, 10 ether, r, 1)));
        require(!ok, "quoted Aero amount bypassed actual balance minOut");
    }

    function testRouteMustStartWithCollateralToken() public {
        Route memory r = route();
        r.hops[0].zeroForOne = false;
        (bool ok,) = address(liquidator).call(abi.encodeCall(MorphoLiquidator.liquidate,
            (market, borrower, 10 ether, r, 0)));
        require(!ok, "disconnected route accepted");
    }

    function testNoCodeMarketTokenRejected() public {
        MarketParams memory bad = market;
        bad.loanToken = address(0x123456);
        (bool ok,) = address(liquidator).call(abi.encodeCall(MorphoLiquidator.liquidate,
            (bad, borrower, 10 ether, route(), 1)));
        require(!ok, "token without code accepted");
    }
}
