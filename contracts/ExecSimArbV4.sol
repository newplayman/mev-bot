// SPDX-License-Identifier: MIT
pragma solidity 0.8.26;

/// @title ExecSimArbV4: Execution-Level Arbitrage Simulator for Mixed V2, V3 and V4 Venues
/// @notice Executes authentic on-chain two-leg arbitrage swaps with real token transfers,
///         supporting mixed legs across Uniswap V2 forks, Uniswap V3 forks, and Uniswap V4
///         with native Flash Accounting.
///
/// Assumptions on Native ETH vs WETH:
/// 1. Canonical WETH on Robinhood Chain is 0x0bd7d308f8e1639fab988df18a8011f41eacad73.
/// 2. Uniswap V2 and V3 pools strictly use WETH (ERC-20). Uniswap V4 pools use currency0/1 == address(0) for Native ETH.
/// 3. If a swap leg requires Native ETH but the simulator holds WETH (or vice versa), automatic 1:1
///    deposit/withdraw wrapping is executed via IWETH.
/// 4. If tokenQuote is Native ETH (address(0)), balance checks and final output track address(this).balance.
///    Otherwise, IERC20(tokenQuote).balanceOf is tracked.
///
/// Leg encoding (bytes legData), disambiguated purely by ABI length so V2/V3/V4 legs can be
/// freely mixed in executeArbMixed without any additional selector byte:
/// - V4 leg: abi.encode(PoolKey) — always exactly 160 bytes (5 static words).
/// - V2 leg: abi.encode(uint8 kind, address pair, uint16 feeBps) — always exactly 96 bytes
///           (3 static words). `kind` MUST equal LEG_KIND_V2 (2); feeBps is out of 10_000 and
///           MUST be resolved by the caller from the pair's factory address (never guessed here).
/// - V3 leg (legacy, unchanged): raw pool address, either 20 bytes or abi.encode(address) (32 bytes).
/// These three encodings never collide: 20, 32, 96 and 160 bytes are all distinct.

interface IERC20 {
    function balanceOf(address account) external view returns (uint256);
    function transfer(address recipient, uint256 amount) external returns (bool);
}

interface IWETH {
    function deposit() external payable;
    function withdraw(uint256) external;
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

interface IUniswapV2Pair {
    function token0() external view returns (address);
    function token1() external view returns (address);
    function getReserves() external view returns (uint112 reserve0, uint112 reserve1, uint32 blockTimestampLast);
    function swap(uint256 amount0Out, uint256 amount1Out, address to, bytes calldata data) external;
}

struct PoolKey {
    address currency0;
    address currency1;
    uint24 fee;
    int24 tickSpacing;
    address hooks;
}

struct SwapParams {
    bool zeroForOne;
    int256 amountSpecified;
    uint160 sqrtPriceLimitX96;
}

interface IPoolManager {
    function unlock(bytes calldata data) external returns (bytes memory);
    function swap(
        PoolKey memory key,
        SwapParams memory params,
        bytes calldata hookData
    ) external returns (int256 delta);
    function sync(address currency) external;
    function take(address currency, address to, uint256 amount) external;
    function settle() external payable returns (uint256 paid);
}

contract ExecSimArbV4 {
    address public constant POOL_MANAGER = 0x8366a39CC670B4001A1121B8F6A443A643e40951;
    address public constant WETH_ADDR = 0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73;

    uint160 internal constant MIN_SQRT_RATIO = 4295128739 + 1;
    uint160 internal constant MAX_SQRT_RATIO = 1461446703485210103287273052203988822378723970342 - 1;

    uint8 internal constant LEG_KIND_V2 = 2;
    uint256 internal constant V2_FEE_BPS_DENOMINATOR = 10000;

    struct ArbResult {
        bool success;
        uint256 leg1In;
        uint256 leg1Out;
        uint256 leg2In;
        uint256 leg2Out;
        uint256 finalOut;
        int256 grossProfit; // finalOut - amountIn
        bytes errorReason;
    }

    receive() external payable {}

    function _safeTransfer(address token, address to, uint256 value) internal {
        (bool success, bytes memory data) = token.call(
            abi.encodeWithSelector(0xa9059cbb, to, value)
        );
        require(success && (data.length == 0 || abi.decode(data, (bool))), "TRANSFER_FAILED");
    }

    function _handleV3Callback(int256 amount0Delta, int256 amount1Delta) internal {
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

    // Fallback for V3 callback variants
    fallback(bytes calldata data) external returns (bytes memory) {
        if (data.length >= 68) {
            int256 a0;
            int256 a1;
            assembly {
                a0 := calldataload(4)
                a1 := calldataload(36)
            }
            _handleV3Callback(a0, a1);
            return "";
        }
        revert("UNKNOWN_CALLBACK");
    }

    /// @notice Uniswap V4 unlockCallback executing real swap, settle, and take.
    function unlockCallback(bytes calldata rawData) external returns (bytes memory) {
        require(msg.sender == POOL_MANAGER, "ONLY_PM");

        (PoolKey memory key, address tokenIn, uint256 amountIn) = abi.decode(
            rawData,
            (PoolKey, address, uint256)
        );

        bool zeroForOne = (tokenIn == key.currency0);
        require(zeroForOne || tokenIn == key.currency1, "TOKEN_NOT_IN_V4_KEY");

        SwapParams memory params = SwapParams({
            zeroForOne: zeroForOne,
            amountSpecified: -int256(amountIn),
            sqrtPriceLimitX96: zeroForOne ? MIN_SQRT_RATIO : MAX_SQRT_RATIO
        });

        int256 delta = IPoolManager(POOL_MANAGER).swap(key, params, "");
        int128 delta0;
        int128 delta1;
        assembly {
            delta0 := sar(128, delta)
            delta1 := signextend(15, delta)
        }

        int128 deltaIn = zeroForOne ? delta0 : delta1;
        int128 deltaOut = zeroForOne ? delta1 : delta0;

        uint256 amountToPay = deltaIn > 0 ? uint256(uint128(deltaIn)) : uint256(uint128(-deltaIn));
        uint256 amountToTake = deltaOut > 0 ? uint256(uint128(deltaOut)) : uint256(uint128(-deltaOut));

        address currencyIn = zeroForOne ? key.currency0 : key.currency1;
        address currencyOut = zeroForOne ? key.currency1 : key.currency0;

        // Settle input token
        if (amountToPay > 0) {
            if (currencyIn == address(0)) {
                require(address(this).balance >= amountToPay, "INSUFFICIENT_ETH_SETTLE");
                IPoolManager(POOL_MANAGER).settle{value: amountToPay}();
            } else {
                IPoolManager(POOL_MANAGER).sync(currencyIn);
                _safeTransfer(currencyIn, POOL_MANAGER, amountToPay);
                IPoolManager(POOL_MANAGER).settle();
            }
        }

        // Take output token
        if (amountToTake > 0) {
            IPoolManager(POOL_MANAGER).take(currencyOut, address(this), amountToTake);
        }

        return abi.encode(amountToTake);
    }

    function _isV4Leg(bytes calldata legData) internal pure returns (bool) {
        return legData.length >= 160;
    }

    /// @dev V2 legs are always exactly 96 bytes: abi.encode(uint8 kind, address pair, uint16 feeBps).
    ///      This is strictly between the 20/32-byte V3 leg encodings and the 160-byte V4 PoolKey
    ///      encoding, so length alone disambiguates all three leg kinds without any collision.
    function _isV2Leg(bytes calldata legData) internal pure returns (bool) {
        return legData.length == 96;
    }

    function _decodeV3Pool(bytes calldata legData) internal pure returns (address) {
        if (legData.length == 20) {
            return address(bytes20(legData));
        } else if (legData.length == 32) {
            return abi.decode(legData, (address));
        }
        revert("INVALID_V3_LEG_LENGTH");
    }

    /// @dev Decodes a V2 leg and validates its kind tag. feeBps is caller-supplied (resolved
    ///      off-chain from the pair's factory address against a verified fee table) and is never
    ///      inferred or defaulted on-chain.
    function _decodeV2Leg(bytes calldata legData) internal pure returns (address pair, uint16 feeBps) {
        (uint8 kind, address p, uint16 f) = abi.decode(legData, (uint8, address, uint16));
        require(kind == LEG_KIND_V2, "INVALID_V2_LEG_KIND");
        require(f < V2_FEE_BPS_DENOMINATOR, "INVALID_V2_FEE_BPS");
        return (p, f);
    }

    /// @dev Ensures contract has the necessary input asset (unwrapping WETH <-> ETH if needed).
    function _prepareTokenIn(address poolCurrency, address tokenIn, uint256 amountIn) internal {
        if (poolCurrency == address(0)) {
            // Pool requires Native ETH
            if (address(this).balance < amountIn) {
                uint256 needed = amountIn - address(this).balance;
                require(IERC20(WETH_ADDR).balanceOf(address(this)) >= needed, "INSUFFICIENT_WETH_FOR_UNWRAP");
                IWETH(WETH_ADDR).withdraw(needed);
            }
        } else if (poolCurrency == WETH_ADDR && tokenIn == address(0)) {
            // Pool requires WETH but we held Native ETH
            require(address(this).balance >= amountIn, "INSUFFICIENT_ETH_FOR_WRAP");
            IWETH(WETH_ADDR).deposit{value: amountIn}();
        }
    }

    /// @dev Adapts output asset to the expected next token (wrapping ETH <-> WETH if needed).
    function _adaptTokenOut(address poolCurrencyOut, address tokenExpected, uint256 amountOut) internal {
        if (poolCurrencyOut == address(0) && tokenExpected == WETH_ADDR) {
            // Pool produced Native ETH but recipient leg/caller expects WETH
            require(address(this).balance >= amountOut, "INSUFFICIENT_ETH_FOR_OUTPUT_WRAP");
            IWETH(WETH_ADDR).deposit{value: amountOut}();
        } else if (poolCurrencyOut == WETH_ADDR && tokenExpected == address(0)) {
            // Pool produced WETH but caller expects Native ETH
            require(IERC20(WETH_ADDR).balanceOf(address(this)) >= amountOut, "INSUFFICIENT_WETH_FOR_OUTPUT_UNWRAP");
            IWETH(WETH_ADDR).withdraw(amountOut);
        }
    }

    /// @notice Executes a single Uniswap V2 (or fork) leg via direct transfer-then-swap.
    ///         amountOut passed into pair.swap() is the constant-product formula value computed
    ///         from live on-chain reserves in this same call; the value reported back in
    ///         ArbResult is always the actual balanceOf() delta, never the formula estimate, so a
    ///         wrong feeBps in the caller's fee table surfaces as a K-invariant revert or a
    ///         mismatch versus the caller's own offline quote rather than being silently trusted.
    function _executeV2Leg(
        bytes calldata legData,
        address tokenIn,
        address tokenOutExpected,
        uint256 amountIn
    ) internal returns (bool ok, uint256 amountOut, bytes memory errorReason) {
        (address pair, uint16 feeBps) = _decodeV2Leg(legData);

        address t0 = IUniswapV2Pair(pair).token0();
        address t1 = IUniswapV2Pair(pair).token1();

        // V2 pairs never hold Native ETH; wrap to WETH if the incoming leg carries Native ETH.
        _prepareTokenIn(WETH_ADDR, tokenIn, amountIn);

        address effectiveIn = (tokenIn == address(0)) ? WETH_ADDR : tokenIn;
        if (effectiveIn != t0 && effectiveIn != t1) {
            return (false, 0, bytes("TOKEN_NOT_IN_V2_PAIR"));
        }

        bool zeroForOne = (effectiveIn == t0);
        address v2Out = zeroForOne ? t1 : t0;

        (uint112 reserve0, uint112 reserve1, ) = IUniswapV2Pair(pair).getReserves();
        uint256 reserveIn = zeroForOne ? uint256(reserve0) : uint256(reserve1);
        uint256 reserveOut = zeroForOne ? uint256(reserve1) : uint256(reserve0);

        if (reserveIn == 0 || reserveOut == 0) {
            return (false, 0, bytes("V2_ZERO_RESERVES"));
        }

        uint256 amountInWithFee = amountIn * (V2_FEE_BPS_DENOMINATOR - feeBps);
        uint256 numerator = amountInWithFee * reserveOut;
        uint256 denominator = (reserveIn * V2_FEE_BPS_DENOMINATOR) + amountInWithFee;
        uint256 expectedOut = denominator == 0 ? 0 : numerator / denominator;

        if (expectedOut == 0) {
            return (false, 0, bytes("V2_ZERO_EXPECTED_OUT"));
        }

        uint256 balOutBefore = IERC20(v2Out).balanceOf(address(this));

        // Transfer tokenIn to the pair BEFORE calling swap, matching Uniswap V2 semantics.
        _safeTransfer(effectiveIn, pair, amountIn);

        uint256 amount0Out = zeroForOne ? 0 : expectedOut;
        uint256 amount1Out = zeroForOne ? expectedOut : 0;

        try IUniswapV2Pair(pair).swap(amount0Out, amount1Out, address(this), "") {
            uint256 balOutAfter = IERC20(v2Out).balanceOf(address(this));
            uint256 received = balOutAfter > balOutBefore ? balOutAfter - balOutBefore : 0;
            _adaptTokenOut(v2Out, tokenOutExpected, received);
            return (true, received, "");
        } catch (bytes memory reason) {
            return (false, 0, reason);
        }
    }

    /// @notice Executes a single leg (V2, V3 or V4) with try/catch wrapping.
    function _executeLeg(
        bytes calldata legData,
        address tokenIn,
        address tokenOutExpected,
        uint256 amountIn
    ) internal returns (bool ok, uint256 amountOut, bytes memory errorReason) {
        if (_isV4Leg(legData)) {
            PoolKey memory key = abi.decode(legData, (PoolKey));

            // Determine which currency in V4 pool matches tokenIn
            bool isC0 = (tokenIn == key.currency0) || (key.currency0 == address(0) && tokenIn == WETH_ADDR);
            bool isC1 = (tokenIn == key.currency1) || (key.currency1 == address(0) && tokenIn == WETH_ADDR);

            if (!isC0 && !isC1) {
                return (false, 0, bytes("TOKEN_NOT_IN_V4_KEY"));
            }

            address v4In = isC0 ? key.currency0 : key.currency1;
            address v4Out = isC0 ? key.currency1 : key.currency0;

            _prepareTokenIn(v4In, tokenIn, amountIn);

            bytes memory cbData = abi.encode(key, v4In, amountIn);
            try IPoolManager(POOL_MANAGER).unlock(cbData) returns (bytes memory ret) {
                uint256 rawTaken = abi.decode(ret, (uint256));
                _adaptTokenOut(v4Out, tokenOutExpected, rawTaken);
                return (true, rawTaken, "");
            } catch (bytes memory reason) {
                return (false, 0, reason);
            }
        } else if (_isV2Leg(legData)) {
            return _executeV2Leg(legData, tokenIn, tokenOutExpected, amountIn);
        } else {
            address v3Pool = _decodeV3Pool(legData);
            address t0 = IUniswapV3Pool(v3Pool).token0();
            address t1 = IUniswapV3Pool(v3Pool).token1();

            // Handle ETH -> WETH wrapping if input was Native ETH
            _prepareTokenIn(WETH_ADDR, tokenIn, amountIn);

            address effectiveIn = (tokenIn == address(0)) ? WETH_ADDR : tokenIn;
            require(effectiveIn == t0 || effectiveIn == t1, "TOKEN_NOT_IN_V3_POOL");

            bool zeroForOne = (effectiveIn == t0);
            uint160 limit = zeroForOne ? MIN_SQRT_RATIO : MAX_SQRT_RATIO;
            address v3Out = zeroForOne ? t1 : t0;

            uint256 balOutBefore = IERC20(v3Out).balanceOf(address(this));

            try IUniswapV3Pool(v3Pool).swap(
                address(this),
                zeroForOne,
                int256(amountIn),
                limit,
                ""
            ) {
                uint256 balOutAfter = IERC20(v3Out).balanceOf(address(this));
                uint256 received = balOutAfter > balOutBefore ? balOutAfter - balOutBefore : 0;
                _adaptTokenOut(v3Out, tokenOutExpected, received);
                return (true, received, "");
            } catch (bytes memory reason) {
                return (false, 0, reason);
            }
        }
    }

    /// @notice Executes execution-level arbitrage across two mixed venues (V2, V3 or V4)
    ///         with authentic token settlement and BalanceDelta accounting.
    function executeArbMixed(
        bytes calldata legA,
        bytes calldata legB,
        address tokenQuote,
        address tokenBase,
        uint8 direction,
        uint256 amountIn
    ) external returns (ArbResult memory result) {
        result.leg1In = amountIn;

        // Check initial quote balance
        uint256 balQuoteBefore = (tokenQuote == address(0))
            ? address(this).balance
            : IERC20(tokenQuote).balanceOf(address(this));

        if (balQuoteBefore < amountIn) {
            result.success = false;
            result.errorReason = bytes("INSUFFICIENT_INITIAL_BALANCE");
            return result;
        }

        // Leg 1: swap tokenQuote -> tokenBase
        (bool ok1, uint256 out1, bytes memory err1) = _executeLeg(
            (direction == 1) ? legA : legB,
            tokenQuote,
            tokenBase,
            amountIn
        );
        if (!ok1) {
            result.success = false;
            result.errorReason = err1;
            return result;
        }

        result.leg1Out = out1;
        if (out1 == 0) {
            result.success = false;
            result.errorReason = bytes("ZERO_INTERMEDIATE_OUTPUT");
            return result;
        }

        // Leg 2: swap tokenBase -> tokenQuote
        result.leg2In = out1;
        (bool ok2, uint256 out2, bytes memory err2) = _executeLeg(
            (direction == 1) ? legB : legA,
            tokenBase,
            tokenQuote,
            out1
        );
        if (!ok2) {
            result.success = false;
            result.errorReason = err2;
            return result;
        }

        result.leg2Out = out2;

        // Final quote balance calculation
        uint256 balQuoteAfter = (tokenQuote == address(0))
            ? address(this).balance
            : IERC20(tokenQuote).balanceOf(address(this));

        uint256 quoteRemained = balQuoteBefore - amountIn;
        uint256 finalOut = balQuoteAfter > quoteRemained ? balQuoteAfter - quoteRemained : 0;

        result.success = true;
        result.finalOut = finalOut;
        result.grossProfit = int256(finalOut) - int256(amountIn);
        return result;
    }

    /// @notice Backwards-compatible two-leg V3 arbitrage execution.
    function executeArb(
        address poolA,
        address poolB,
        address tokQuote,
        address tokBase,
        uint8 direction,
        uint256 amountIn
    ) external returns (ArbResult memory result) {
        return this.executeArbMixed(
            abi.encode(poolA),
            abi.encode(poolB),
            tokQuote,
            tokBase,
            direction,
            amountIn
        );
    }

    /// @notice Probes transfer behavior for fee-on-transfer deductions or transfer locks.
    function probeTransfer(
        address token,
        address recipient,
        uint256 amount
    ) external returns (uint256 sent, uint256 received) {
        if (token == address(0)) {
            uint256 recBefore = recipient.balance;
            uint256 sendBefore = address(this).balance;
            (bool ok, ) = recipient.call{value: amount}("");
            require(ok, "ETH_TRANSFER_FAILED");
            uint256 recAfter = recipient.balance;
            uint256 sendAfter = address(this).balance;
            sent = sendBefore > sendAfter ? sendBefore - sendAfter : 0;
            received = recAfter > recBefore ? recAfter - recBefore : 0;
        } else {
            uint256 recBefore = IERC20(token).balanceOf(recipient);
            uint256 sendBefore = IERC20(token).balanceOf(address(this));
            _safeTransfer(token, recipient, amount);
            uint256 recAfter = IERC20(token).balanceOf(recipient);
            uint256 sendAfter = IERC20(token).balanceOf(address(this));
            sent = sendBefore > sendAfter ? sendBefore - sendAfter : 0;
            received = recAfter > recBefore ? recAfter - recBefore : 0;
        }
    }
}
