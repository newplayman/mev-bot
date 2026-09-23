// SPDX-License-Identifier: MIT
pragma solidity 0.8.26;

/// @title ExecSimArb: Execution-Level Arbitrage Simulator & Token Probe
/// @notice Executes authentic on-chain two-leg arbitrage swaps with real token transfers in callbacks.
///         Compatible with Uniswap V3, PancakeSwap V3, Ramses V3, and Algebra.

interface IERC20 {
    function balanceOf(address account) external view returns (uint256);
    function transfer(address recipient, uint256 amount) external returns (bool);
}

interface IUniswapV3Pool {
    function token0() external view returns (address);
    function token1() external view returns (address);
    function swap(
        address recipient,
        bool zeroForOne,
        int256 amountSpecified,
        uint160 sqrtPriceLimitX96,
        bytes calldata data
    ) external returns (int256 amount0, int256 amount1);
}

contract ExecSimArb {
    uint160 internal constant MIN_SQRT_RATIO = 4295128739 + 1;
    uint160 internal constant MAX_SQRT_RATIO = 1461446703485210103287273052203988822378723970342 - 1;

    struct ArbResult {
        bool success;
        uint256 intermediateReceived;
        uint256 finalOut;
        int256 grossProfit; // finalOut - amountIn
        bytes errorReason;
    }

    function _safeTransfer(address token, address to, uint256 value) internal {
        (bool success, bytes memory data) = token.call(
            abi.encodeWithSelector(0xa9059cbb, to, value)
        );
        require(success && (data.length == 0 || abi.decode(data, (bool))), "TRANSFER_FAILED");
    }

    function _handleCallback(int256 amount0Delta, int256 amount1Delta) internal {
        if (amount0Delta > 0) {
            address t0 = IUniswapV3Pool(msg.sender).token0();
            _safeTransfer(t0, msg.sender, uint256(amount0Delta));
        } else if (amount1Delta > 0) {
            address t1 = IUniswapV3Pool(msg.sender).token1();
            _safeTransfer(t1, msg.sender, uint256(amount1Delta));
        }
    }

    // Callbacks for Uniswap V3, PancakeSwap V3, Ramses V3, Algebra
    function uniswapV3SwapCallback(int256 a0, int256 a1, bytes calldata) external {
        _handleCallback(a0, a1);
    }

    function pancakeV3SwapCallback(int256 a0, int256 a1, bytes calldata) external {
        _handleCallback(a0, a1);
    }

    function algebraSwapCallback(int256 a0, int256 a1, bytes calldata) external {
        _handleCallback(a0, a1);
    }

    function ramsesV3SwapCallback(int256 a0, int256 a1, bytes calldata) external {
        _handleCallback(a0, a1);
    }

    function ramsesSwapCallback(int256 a0, int256 a1, bytes calldata) external {
        _handleCallback(a0, a1);
    }

    function swapCallback(int256 a0, int256 a1, bytes calldata) external {
        _handleCallback(a0, a1);
    }

    fallback(bytes calldata data) external returns (bytes memory) {
        if (data.length >= 68) {
            int256 a0;
            int256 a1;
            assembly {
                a0 := calldataload(4)
                a1 := calldataload(36)
            }
            _handleCallback(a0, a1);
            return "";
        }
        revert("UNKNOWN_CALLBACK");
    }

    /// @notice Executes execution-level arbitrage across two pools with authentic token transfers.
    function executeArb(
        address poolA,
        address poolB,
        address tokQuote,
        address tokBase,
        uint8 direction,
        uint256 amountIn
    ) external returns (ArbResult memory result) {
        address pool1 = (direction == 1) ? poolA : poolB;
        address pool2 = (direction == 1) ? poolB : poolA;

        uint256 balQuoteBefore = IERC20(tokQuote).balanceOf(address(this));
        require(balQuoteBefore >= amountIn, "INSUFFICIENT_INITIAL_BALANCE");

        address t0_1 = IUniswapV3Pool(pool1).token0();
        bool zeroForOne1 = (tokQuote == t0_1);
        uint160 limit1 = zeroForOne1 ? MIN_SQRT_RATIO : MAX_SQRT_RATIO;

        uint256 baseBefore = IERC20(tokBase).balanceOf(address(this));

        // Leg 1: swap tokQuote -> tokBase on pool1
        try IUniswapV3Pool(pool1).swap(
            address(this),
            zeroForOne1,
            int256(amountIn),
            limit1,
            ""
        ) {} catch (bytes memory reason) {
            result.success = false;
            result.errorReason = reason;
            return result;
        }

        uint256 baseAfter = IERC20(tokBase).balanceOf(address(this));
        uint256 intermediateReceived = baseAfter > baseBefore ? baseAfter - baseBefore : 0;
        result.intermediateReceived = intermediateReceived;

        if (intermediateReceived == 0) {
            result.success = false;
            result.errorReason = "ZERO_INTERMEDIATE_OUTPUT";
            return result;
        }

        // Leg 2: swap tokBase -> tokQuote on pool2
        address t0_2 = IUniswapV3Pool(pool2).token0();
        bool zeroForOne2 = (tokBase == t0_2);
        uint160 limit2 = zeroForOne2 ? MIN_SQRT_RATIO : MAX_SQRT_RATIO;

        try IUniswapV3Pool(pool2).swap(
            address(this),
            zeroForOne2,
            int256(intermediateReceived),
            limit2,
            ""
        ) {} catch (bytes memory reason) {
            result.success = false;
            result.errorReason = reason;
            return result;
        }

        uint256 balQuoteAfter = IERC20(tokQuote).balanceOf(address(this));
        uint256 quoteRemained = balQuoteBefore - amountIn;
        uint256 finalOut = balQuoteAfter > quoteRemained ? balQuoteAfter - quoteRemained : 0;

        result.success = true;
        result.finalOut = finalOut;
        result.grossProfit = int256(finalOut) - int256(amountIn);
        return result;
    }

    /// @notice Probes transfer behavior, testing for fee-on-transfer deductions or transfer locks.
    function probeTransfer(
        address token,
        address recipient,
        uint256 amount
    ) external returns (uint256 sent, uint256 received) {
        uint256 recBefore = IERC20(token).balanceOf(recipient);
        uint256 sendBefore = IERC20(token).balanceOf(address(this));
        _safeTransfer(token, recipient, amount);
        uint256 recAfter = IERC20(token).balanceOf(recipient);
        uint256 sendAfter = IERC20(token).balanceOf(address(this));
        sent = sendBefore > sendAfter ? sendBefore - sendAfter : 0;
        received = recAfter > recBefore ? recAfter - recBefore : 0;
    }
}
