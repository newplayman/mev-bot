// SPDX-License-Identifier: MIT
pragma solidity 0.8.26;

import {IERC20, IWETH, IUniswapV3Pool, IUniswapV2Pair, PoolKey, SwapParams, IPoolManager} from "arb/ExecSimArbV4.sol";
import {ArbExecutorV3} from "arb/ArbExecutorV3.sol";

/// @notice Test-only execution harness for ArbExecutorV3 fork testing.
///         Exposes single-leg and multi-leg sequential swap execution without borrowing or profit enforcement.
///         Strictly test-only; never deployed to production.
contract ArbExecutorV3Harness {
    address public constant WETH_ADDR = 0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73;
    uint160 private constant MIN_SQRT = 4295128740;
    uint160 private constant MAX_SQRT = 1461446703485210103287273052203988822378723970341;
    uint8 private constant V2 = 2;
    uint8 private constant V3 = 3;
    uint8 private constant V4 = 4;

    address public immutable poolManager;

    address private expectedV3;
    address private expectedV3Token;
    uint256 private expectedV3Amount;
    bool private expectedV3ZeroForOne;
    bool private v3Paid;
    bool private inUnlock;

    enum UnlockMode { SingleLeg, MultipleLegs }

    constructor(address poolManager_) {
        require(poolManager_ != address(0), "ZERO_PM");
        poolManager = poolManager_;
    }

    receive() external payable {}

    /// @notice Execute a single leg directly. If venue is V4 and not currently in unlock, wraps with unlock.
    function executeSingleLeg(ArbExecutorV3.Leg calldata leg, uint256 amountIn) external returns (uint256 out) {
        if (leg.venue == V4 && !inUnlock) {
            inUnlock = true;
            bytes memory payload = abi.encode(UnlockMode.SingleLeg, abi.encode(leg, amountIn));
            bytes memory result = IPoolManager(poolManager).unlock(payload);
            inUnlock = false;
            out = abi.decode(result, (uint256));
        } else {
            out = _runLeg(leg, amountIn);
        }
    }

    /// @notice Execute multiple legs in sequence directly without flash loans or profit checks.
    function executeLegsDirect(
        ArbExecutorV3.Leg[] calldata legs,
        uint256 amountIn
    ) external returns (uint256 finalOut, uint256[] memory legOutputs) {
        legOutputs = new uint256[](legs.length);
        bool hasV4 = false;
        for (uint256 i = 0; i < legs.length; ++i) {
            if (legs[i].venue == V4) {
                hasV4 = true;
                break;
            }
        }

        if (hasV4 && !inUnlock) {
            inUnlock = true;
            bytes memory payload = abi.encode(UnlockMode.MultipleLegs, abi.encode(legs, amountIn));
            bytes memory result = IPoolManager(poolManager).unlock(payload);
            inUnlock = false;
            (finalOut, legOutputs) = abi.decode(result, (uint256, uint256[]));
        } else {
            uint256 currentAmount = amountIn;
            for (uint256 i = 0; i < legs.length; ++i) {
                currentAmount = _runLeg(legs[i], currentAmount);
                legOutputs[i] = currentAmount;
            }
            finalOut = currentAmount;
        }
    }

    function unlockCallback(bytes calldata data) external returns (bytes memory) {
        require(msg.sender == poolManager && inUnlock, "ONLY_ACTIVE_PM");
        (UnlockMode mode, bytes memory subData) = abi.decode(data, (UnlockMode, bytes));

        if (mode == UnlockMode.SingleLeg) {
            (ArbExecutorV3.Leg memory leg, uint256 amountIn) = abi.decode(subData, (ArbExecutorV3.Leg, uint256));
            uint256 out = _runLeg(leg, amountIn);
            return abi.encode(out);
        } else {
            (ArbExecutorV3.Leg[] memory legs, uint256 amountIn) = abi.decode(subData, (ArbExecutorV3.Leg[], uint256));
            uint256[] memory legOutputs = new uint256[](legs.length);
            uint256 currentAmount = amountIn;
            for (uint256 i = 0; i < legs.length; ++i) {
                currentAmount = _runLeg(legs[i], currentAmount);
                legOutputs[i] = currentAmount;
            }
            return abi.encode(currentAmount, legOutputs);
        }
    }

    function _runLeg(ArbExecutorV3.Leg memory l, uint256 amount) internal returns (uint256 out) {
        address balanceOutToken = l.tokenOut == address(0) && l.venue != V4 ? WETH_ADDR : l.tokenOut;
        uint256 beforeOut = _balance(balanceOutToken);

        if (l.tokenIn == address(0) && l.venue != V4) {
            uint256 wethBal = IERC20(WETH_ADDR).balanceOf(address(this));
            if (wethBal < amount) {
                uint256 need = amount - wethBal;
                require(address(this).balance >= need, "ETH_INPUT_SHORT");
                IWETH(WETH_ADDR).deposit{value: need}();
            }
        }

        if (l.venue == V2) {
            uint24 feeBps = abi.decode(l.poolKey, (uint24));
            require(feeBps < 10000, "BAD_FEE");
            address t0 = IUniswapV2Pair(l.pool).token0();
            address t1 = IUniswapV2Pair(l.pool).token1();
            address effectiveIn = l.tokenIn == address(0) ? WETH_ADDR : l.tokenIn;
            address effectiveOut = l.tokenOut == address(0) ? WETH_ADDR : l.tokenOut;
            require(effectiveIn == (l.zeroForOne ? t0 : t1) && effectiveOut == (l.zeroForOne ? t1 : t0), "V2_TOKEN");
            (uint112 r0, uint112 r1,) = IUniswapV2Pair(l.pool).getReserves();
            uint256 rin = l.zeroForOne ? r0 : r1;
            uint256 rout = l.zeroForOne ? r1 : r0;
            uint256 withFee = amount * (10000 - feeBps);
            uint256 expected = (withFee * rout) / (rin * 10000 + withFee);
            require(expected > 0 && amount <= uint256(type(int256).max), "V2_AMOUNT_RANGE");
            _safeTransfer(effectiveIn, l.pool, amount);
            IUniswapV2Pair(l.pool).swap(l.zeroForOne ? 0 : expected, l.zeroForOne ? expected : 0, address(this), "");
        } else if (l.venue == V3) {
            address t0 = IUniswapV3Pool(l.pool).token0();
            address t1 = IUniswapV3Pool(l.pool).token1();
            address effectiveIn = l.tokenIn == address(0) ? WETH_ADDR : l.tokenIn;
            address effectiveOut = l.tokenOut == address(0) ? WETH_ADDR : l.tokenOut;
            require(effectiveIn == (l.zeroForOne ? t0 : t1) && effectiveOut == (l.zeroForOne ? t1 : t0), "V3_DIRECTION");
            require(amount <= uint256(type(int256).max), "V3_AMOUNT_RANGE");
            expectedV3 = l.pool;
            expectedV3Token = effectiveIn;
            expectedV3Amount = amount;
            expectedV3ZeroForOne = l.zeroForOne;
            v3Paid = false;
            uint160 limit = l.sqrtPriceLimitX96 == 0 ? (l.zeroForOne ? MIN_SQRT : MAX_SQRT) : l.sqrtPriceLimitX96;
            IUniswapV3Pool(l.pool).swap(address(this), l.zeroForOne, int256(amount), limit, "");
            require(v3Paid, "V3_NO_CALLBACK");
            expectedV3 = address(0);
            expectedV3Amount = 0;
        } else {
            PoolKey memory key = abi.decode(l.poolKey, (PoolKey));
            require(
                l.tokenIn == (l.zeroForOne ? key.currency0 : key.currency1) &&
                l.tokenOut == (l.zeroForOne ? key.currency1 : key.currency0),
                "V4_DIRECTION"
            );
            require(amount <= uint256(type(int256).max), "V4_AMOUNT_RANGE");
            SwapParams memory params = SwapParams(
                l.zeroForOne,
                -int256(amount),
                l.sqrtPriceLimitX96 == 0 ? (l.zeroForOne ? MIN_SQRT : MAX_SQRT) : l.sqrtPriceLimitX96
            );
            int256 delta = IPoolManager(poolManager).swap(key, params, "");
            int128 d0; int128 d1;
            assembly { d0 := sar(128, delta) d1 := signextend(15, delta) }
            int128 di = l.zeroForOne ? d0 : d1;
            int128 dout = l.zeroForOne ? d1 : d0;
            require(di < 0, "V4_DELTA");
            uint256 payAmount = uint256(uint128(-di));
            require(payAmount <= _balance(l.tokenIn) && dout > 0, "V4_DELTA");
            if (l.tokenIn == address(0)) {
                IPoolManager(poolManager).settle{value: payAmount}();
            } else {
                IPoolManager(poolManager).sync(l.tokenIn);
                _safeTransfer(l.tokenIn, poolManager, payAmount);
                IPoolManager(poolManager).settle();
            }
            IPoolManager(poolManager).take(l.tokenOut, address(this), uint256(uint128(dout)));
        }

        uint256 afterOut = _balance(balanceOutToken);
        out = afterOut > beforeOut ? afterOut - beforeOut : 0;
        require(out > 0, "ZERO_LEG_OUTPUT");
        require(out >= l.minOut, "MIN_OUT");

        if (l.tokenOut == address(0) && l.venue != V4) {
            IWETH(WETH_ADDR).withdraw(out);
        }
    }

    function _handleV3Callback(int256 a0, int256 a1) private {
        require(msg.sender == expectedV3 && expectedV3 != address(0), "UNEXPECTED_V3_POOL");
        int256 pay = expectedV3ZeroForOne ? a0 : a1;
        int256 other = expectedV3ZeroForOne ? a1 : a0;
        require(pay > 0 && uint256(pay) <= expectedV3Amount && other <= 0, "V3_DELTA");
        require(_balance(expectedV3Token) >= uint256(pay), "INSUFFICIENT_V3_PAY_BALANCE");
        expectedV3Amount = 0;
        v3Paid = true;
        _safeTransfer(expectedV3Token, msg.sender, uint256(pay));
    }

    function uniswapV3SwapCallback(int256 a0, int256 a1, bytes calldata) external {
        _handleV3Callback(a0, a1);
    }

    function pancakeV3SwapCallback(int256 a0, int256 a1, bytes calldata) external {
        _handleV3Callback(a0, a1);
    }

    function algebraSwapCallback(int256 a0, int256 a1, bytes calldata) external {
        _handleV3Callback(a0, a1);
    }

    function ramsesV3SwapCallback(int256 a0, int256 a1, bytes calldata) external {
        _handleV3Callback(a0, a1);
    }

    function ramsesSwapCallback(int256 a0, int256 a1, bytes calldata) external {
        _handleV3Callback(a0, a1);
    }

    function swapCallback(int256 a0, int256 a1, bytes calldata) external {
        _handleV3Callback(a0, a1);
    }

    fallback(bytes calldata data) external returns (bytes memory) {
        require(msg.sender == expectedV3 && expectedV3 != address(0), "UNEXPECTED_V3_POOL");
        require(data.length >= 68, "INVALID_CALLBACK_DATA");
        int256 a0;
        int256 a1;
        assembly {
            a0 := calldataload(4)
            a1 := calldataload(36)
        }
        _handleV3Callback(a0, a1);
        return "";
    }

    function _balance(address token) private view returns (uint256) {
        return token == address(0) ? address(this).balance : IERC20(token).balanceOf(address(this));
    }

    function _safeTransfer(address token, address to, uint256 value) private {
        (bool ok, bytes memory d) = token.call(abi.encodeWithSelector(0xa9059cbb, to, value));
        require(ok && (d.length == 0 || abi.decode(d, (bool))), "TRANSFER_FAILED");
    }
}
