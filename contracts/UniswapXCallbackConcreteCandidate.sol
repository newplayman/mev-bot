// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "./UniswapXCallbackResearchPrototype.sol";

/**
 * @title IUniswapV3PoolMinimal
 * @notice Minimal V3 Pool interface for single & two hop oneway swaps and identity validation
 */
interface IUniswapV3PoolMinimal {
    function token0() external view returns (address);
    function token1() external view returns (address);
    function fee() external view returns (uint24);
    function factory() external view returns (address);
    function swap(
        address recipient,
        bool zeroForOne,
        int256 amountSpecified,
        uint160 sqrtPriceLimitX96,
        bytes calldata data
    ) external returns (int256 amount0, int256 amount1);
}

/**
 * @title IUniswapV3FactoryMinimal
 * @notice Factory interface to verify authentic pool creation without relying solely on boolean whitelists
 */
interface IUniswapV3FactoryMinimal {
    function getPool(address tokenA, address tokenB, uint24 fee) external view returns (address pool);
}

/**
 * @title UniswapXCallbackConcreteCandidate
 * @notice Concrete implementation of UniswapXCallbackResearchPrototype for Robinhood chain (4663).
 *
 * @dev CONCRETE CANDIDATE FOR OFFLINE RESEARCH ONLY:
 *      - NEVER DEPLOY / NO LIVE TRANSACTIONS / NO PRIVATE KEYS / NO NETWORK CALLS.
 *      - Implements `_executeOnewayAmms` for verified hookless Uniswap V3 / Ramses V3 forks.
 *      - Strictly enforces:
 *        1. msg.sender == trustedReactor on callback entry (inherited).
 *        2. msg.sender == operator on fill initiation (inherited).
 *        3. State machine lifecycle & atomic rollback (inherited).
 *        4. Swap targets MUST be in whitelistedSwapTargets AND originate from verified canonical factories.
 *        5. Rigorous Pool identity verification: token0, token1, fee, and zeroForOne direction match.
 *        6. amountIn must be non-zero and <= int256.max (prevent int256 overflow / uintwrap).
 *        7. Exactly one callback execution: requires exactly 1 verified payment callback during swap.
 *           Rejects skipcallback (pool did not invoke callback) and double callback / reentrancy.
 *        8. Exact input payDelta verification with immediate zeroing before token transfer.
 *        9. Dual balanceDelta check: verifies tokenIn balance deduction on payment and
 *           actual tokenOut balance growth matches returned negative outDelta.
 *           Rejects fee-on-transfer / tax / rebasing tokens with FeeOnTransferUnsupported / OutputTokenBalanceMismatch.
 *        10. Known hook pools explicitly rejected with HookNotSupported.
 *        11. Unknown tokens or factories rejected by default.
 *        12. Generic callback / Algebra ABI without provenance strictly rejected / omitted.
 */
contract UniswapXCallbackConcreteCandidate is UniswapXCallbackResearchPrototype {

    // ------------------------------------------------------------------------
    // Route & Execution Enums / Structs
    // ------------------------------------------------------------------------
    enum RouteType {
        UNSUPPORTED,    // 0: Rejected explicitly
        V3_SINGLE_HOP,  // 1: Exactly one V3 pool hop
        V3_TWO_HOP      // 2: Exactly two V3 pool hops (hop0 -> hop1)
    }

    struct V3HopData {
        address pool;
        bool zeroForOne;
        address tokenIn;
        address tokenOut;
        uint256 amountIn;
        uint160 sqrtPriceLimitX96;
    }

    struct RoutePayload {
        RouteType routeType;
        V3HopData hop0;
        V3HopData hop1;
        uint256 minAmountOut;
    }

    // ------------------------------------------------------------------------
    // Concrete Errors
    // ------------------------------------------------------------------------
    error UnsupportedRouteType(uint8 routeType);
    error ZeroAddressPool();
    error ZeroInputAmount();
    error AmountInOverflowInt256(uint256 amountIn);
    error PoolIdentityVerificationFailed(address pool, bytes reason);
    error TokenDirectionMismatch(address tokenIn, address tokenOut, address token0, address token1, bool zeroForOne);
    error FactoryNotSupported(address factory, address pool);
    error GenuineFactoryCheckFailed(address pool, address canonicalPool);
    error HookNotSupported(address pool);
    error TokenNotSupported(address token);
    error FeeOnTransferUnsupported(address token, uint256 expectedDelta, uint256 actualDelta);
    error IntermediateTokenMismatch(address expected, address actual);
    error InsufficientOutput(uint256 actual, uint256 minimum);
    error UnexpectedV3CallbackCaller(address caller, address expected);
    error ReentrantCallbackAttempt(uint256 currentCallbackCount);
    error CallbackNotReceivedOrMultiple(address pool, uint256 callbackCount);
    error V3CallbackNoPayDelta();
    error V3CallbackAmountMismatch(uint256 expected, uint256 actual);
    error V3CallbackUnexpectedOtherDelta(int256 otherDelta);
    error OutputTokenBalanceMismatch(address token, uint256 expectedDelta, uint256 actualDelta);
    error PoolDidNotReturnNegativeOutput(int256 outDelta);

    // ------------------------------------------------------------------------
    // Configuration & Metadata Mappings (Configurable offline, default reject)
    // ------------------------------------------------------------------------
    mapping(address => bool) public supportedFactories;
    mapping(address => bool) public supportedTokens;
    mapping(address => bool) public hookedPools;
    mapping(address => bool) public knownFeeOnTransferTokens;

    event FactorySupportUpdated(address indexed factory, bool supported);
    event TokenSupportUpdated(address indexed token, bool supported);
    event HookedPoolUpdated(address indexed pool, bool isHooked);
    event FeeOnTransferTokenUpdated(address indexed token, bool isFeeOnTransfer);

    // ------------------------------------------------------------------------
    // Transient In-flight Swap Guard
    // ------------------------------------------------------------------------
    uint256 internal _v3CallbackCount;
    address internal _expectedV3Callback;
    bool internal _expectedV3ZeroForOne;
    address internal _expectedV3TokenIn;
    address internal _expectedV3TokenOut;
    uint256 internal _expectedV3MaxPay;
    bool internal _expectedV3Paid;

    // ------------------------------------------------------------------------
    // Events
    // ------------------------------------------------------------------------
    event OnewaySwapExecuted(address indexed pool, address indexed tokenIn, address indexed tokenOut, uint256 amountIn, uint256 amountOut);

    // ------------------------------------------------------------------------
    // Constructor
    // ------------------------------------------------------------------------
    constructor(
        address _operator,
        address _trustedReactor,
        address _aeWeth
    ) UniswapXCallbackResearchPrototype(_operator, _trustedReactor, _aeWeth) {}

    // ------------------------------------------------------------------------
    // Operator Configuration Setters (Pre-registration / Whitelists)
    // ------------------------------------------------------------------------
    function setFactorySupport(address factory, bool supported) external onlyOperator {
        supportedFactories[factory] = supported;
        emit FactorySupportUpdated(factory, supported);
    }

    function setTokenSupport(address token, bool supported) external onlyOperator {
        supportedTokens[token] = supported;
        emit TokenSupportUpdated(token, supported);
    }

    function setHookedPool(address pool, bool isHooked) external onlyOperator {
        hookedPools[pool] = isHooked;
        emit HookedPoolUpdated(pool, isHooked);
    }

    function setFeeOnTransferToken(address token, bool isFeeOnTransfer) external onlyOperator {
        knownFeeOnTransferTokens[token] = isFeeOnTransfer;
        emit FeeOnTransferTokenUpdated(token, isFeeOnTransfer);
    }

    // ------------------------------------------------------------------------
    // Implementation of _executeOnewayAmms
    // ------------------------------------------------------------------------
    function _executeOnewayAmms(bytes calldata callbackData) internal override {
        if (callbackData.length < 32) {
            revert InvalidCallbackCalldata(callbackData.length);
        }

        RoutePayload memory route = abi.decode(callbackData, (RoutePayload));

        if (route.routeType == RouteType.V3_SINGLE_HOP) {
            _executeSingleHop(route.hop0, route.minAmountOut);
        } else if (route.routeType == RouteType.V3_TWO_HOP) {
            _executeTwoHop(route.hop0, route.hop1, route.minAmountOut);
        } else {
            revert UnsupportedRouteType(uint8(route.routeType));
        }
    }

    // ------------------------------------------------------------------------
    // Pool & Token Identity Verification
    // ------------------------------------------------------------------------
    function _verifyPoolAndToken(
        address pool,
        address tokenIn,
        address tokenOut,
        bool zeroForOne
    ) internal view returns (address t0, address t1, uint24 fee) {
        if (pool == address(0)) revert ZeroAddressPool();
        if (!whitelistedSwapTargets[pool]) revert TargetNotWhitelisted(pool);
        if (hookedPools[pool]) revert HookNotSupported(pool);

        // Unknown tokens rejected by default
        if (!supportedTokens[tokenIn]) revert TokenNotSupported(tokenIn);
        if (!supportedTokens[tokenOut]) revert TokenNotSupported(tokenOut);
        if (knownFeeOnTransferTokens[tokenIn]) revert FeeOnTransferUnsupported(tokenIn, 0, 0);
        if (knownFeeOnTransferTokens[tokenOut]) revert FeeOnTransferUnsupported(tokenOut, 0, 0);

        // Staticcall pool token0, token1, fee, factory
        try IUniswapV3PoolMinimal(pool).token0() returns (address _t0) {
            t0 = _t0;
        } catch (bytes memory reason) {
            revert PoolIdentityVerificationFailed(pool, reason);
        }

        try IUniswapV3PoolMinimal(pool).token1() returns (address _t1) {
            t1 = _t1;
        } catch (bytes memory reason) {
            revert PoolIdentityVerificationFailed(pool, reason);
        }

        try IUniswapV3PoolMinimal(pool).fee() returns (uint24 _fee) {
            fee = _fee;
        } catch (bytes memory reason) {
            revert PoolIdentityVerificationFailed(pool, reason);
        }

        // Strict direction check
        if (zeroForOne) {
            if (tokenIn != t0 || tokenOut != t1) {
                revert TokenDirectionMismatch(tokenIn, tokenOut, t0, t1, zeroForOne);
            }
        } else {
            if (tokenIn != t1 || tokenOut != t0) {
                revert TokenDirectionMismatch(tokenIn, tokenOut, t0, t1, zeroForOne);
            }
        }

        // Genuine factory provenance verification
        address poolFactory;
        try IUniswapV3PoolMinimal(pool).factory() returns (address _f) {
            poolFactory = _f;
        } catch (bytes memory reason) {
            revert PoolIdentityVerificationFailed(pool, reason);
        }

        if (!supportedFactories[poolFactory]) {
            revert FactoryNotSupported(poolFactory, pool);
        }

        try IUniswapV3FactoryMinimal(poolFactory).getPool(t0, t1, fee) returns (address canonicalPool) {
            if (canonicalPool != pool) {
                revert GenuineFactoryCheckFailed(pool, canonicalPool);
            }
        } catch {
            revert GenuineFactoryCheckFailed(pool, address(0));
        }
    }

    // ------------------------------------------------------------------------
    // V3 Single Hop Execution
    // ------------------------------------------------------------------------
    function _executeSingleHop(V3HopData memory hop, uint256 minAmountOut) internal {
        if (hop.amountIn == 0) revert ZeroInputAmount();
        if (hop.amountIn > uint256(type(int256).max)) revert AmountInOverflowInt256(hop.amountIn);

        // Verify tokenIn matches input token recorded in active fill
        if (hop.tokenIn != activeFill.expectedInputToken) {
            revert InputTokenMismatch(activeFill.expectedInputToken, hop.tokenIn);
        }
        if (hop.amountIn != activeFill.expectedInputAmount) {
            revert InputAmountMismatch(activeFill.expectedInputAmount, hop.amountIn);
        }

        uint256 amountOut = _executeV3PoolSwap(hop);
        if (amountOut < minAmountOut) {
            revert InsufficientOutput(amountOut, minAmountOut);
        }
    }

    // ------------------------------------------------------------------------
    // V3 Two Hop Execution
    // ------------------------------------------------------------------------
    function _executeTwoHop(V3HopData memory hop0, V3HopData memory hop1, uint256 minAmountOut) internal {
        if (hop0.amountIn == 0) revert ZeroInputAmount();
        if (hop0.amountIn > uint256(type(int256).max)) revert AmountInOverflowInt256(hop0.amountIn);

        // Check input token matches order input
        if (hop0.tokenIn != activeFill.expectedInputToken) {
            revert InputTokenMismatch(activeFill.expectedInputToken, hop0.tokenIn);
        }
        if (hop0.amountIn != activeFill.expectedInputAmount) {
            revert InputAmountMismatch(activeFill.expectedInputAmount, hop0.amountIn);
        }

        // Check path continuity
        if (hop0.tokenOut != hop1.tokenIn) {
            revert IntermediateTokenMismatch(hop0.tokenOut, hop1.tokenIn);
        }

        // Execute first leg
        uint256 out0 = _executeV3PoolSwap(hop0);
        if (out0 == 0) revert InsufficientOutput(0, 1);
        if (out0 > uint256(type(int256).max)) revert AmountInOverflowInt256(out0);

        // Cascade output of first leg into input of second leg
        hop1.amountIn = out0;
        uint256 out1 = _executeV3PoolSwap(hop1);

        if (out1 < minAmountOut) {
            revert InsufficientOutput(out1, minAmountOut);
        }
    }

    // ------------------------------------------------------------------------
    // Low-level V3 Pool Swap Invocation
    // ------------------------------------------------------------------------
    function _executeV3PoolSwap(V3HopData memory hop) internal returns (uint256 amountOut) {
        // Step 1: Verify authentic pool identity, tokens, direction, factory, and absence of hooks
        _verifyPoolAndToken(hop.pool, hop.tokenIn, hop.tokenOut, hop.zeroForOne);

        // Step 2: Measure pre-swap tokenOut balance to verify actual balance growth (anti-tax/rebase)
        uint256 outBalBefore = IERC20(hop.tokenOut).balanceOf(address(this));

        // Step 3: Arm transient callback context
        _v3CallbackCount = 0;
        _expectedV3Paid = false;
        _expectedV3Callback = hop.pool;
        _expectedV3ZeroForOne = hop.zeroForOne;
        _expectedV3TokenIn = hop.tokenIn;
        _expectedV3TokenOut = hop.tokenOut;
        _expectedV3MaxPay = hop.amountIn;

        // Step 4: Execute swap on V3 pool
        // amountSpecified > 0 denotes exact-input swap in V3
        (int256 a0, int256 a1) = IUniswapV3PoolMinimal(hop.pool).swap(
            address(this),
            hop.zeroForOne,
            int256(hop.amountIn),
            hop.sqrtPriceLimitX96,
            ""
        );

        // Step 5: Clear transient callback expectations immediately
        _expectedV3Callback = address(0);
        _expectedV3MaxPay = 0;

        // Step 6: Verify EXACTLY ONE authentic callback was received and paid
        if (_v3CallbackCount != 1 || !_expectedV3Paid) {
            revert CallbackNotReceivedOrMultiple(hop.pool, _v3CallbackCount);
        }

        // Step 7: Verify pool returned negative output delta for received token
        int256 outDelta = hop.zeroForOne ? a1 : a0;
        if (outDelta >= 0) {
            revert PoolDidNotReturnNegativeOutput(outDelta);
        }
        uint256 expectedOut = uint256(-outDelta);

        // Step 8: Strict balanceDelta verification: actual received tokens MUST match expectedOut exactly
        uint256 outBalAfter = IERC20(hop.tokenOut).balanceOf(address(this));
        uint256 actualReceived = outBalAfter - outBalBefore;
        if (actualReceived != expectedOut) {
            revert OutputTokenBalanceMismatch(hop.tokenOut, expectedOut, actualReceived);
        }

        amountOut = actualReceived;
        emit OnewaySwapExecuted(hop.pool, hop.tokenIn, hop.tokenOut, hop.amountIn, amountOut);
    }

    // ------------------------------------------------------------------------
    // V3 Swap Callback Handler
    // ------------------------------------------------------------------------
    function _handleV3Callback(int256 amount0Delta, int256 amount1Delta) internal {
        address expectedPool = _expectedV3Callback;
        if (expectedPool == address(0) || msg.sender != expectedPool) {
            revert UnexpectedV3CallbackCaller(msg.sender, expectedPool);
        }

        // Reentrancy / Double-callback check: strictly reject multiple callbacks
        if (_v3CallbackCount != 0) {
            revert ReentrantCallbackAttempt(_v3CallbackCount);
        }
        _v3CallbackCount = 1;

        bool zeroForOne = _expectedV3ZeroForOne;
        address tokenIn = _expectedV3TokenIn;
        uint256 maxPay = _expectedV3MaxPay;

        int256 payDelta = zeroForOne ? amount0Delta : amount1Delta;
        int256 otherDelta = zeroForOne ? amount1Delta : amount0Delta;

        if (payDelta <= 0) revert V3CallbackNoPayDelta();
        if (uint256(payDelta) != maxPay) {
            revert V3CallbackAmountMismatch(maxPay, uint256(payDelta));
        }
        if (otherDelta > 0) {
            revert V3CallbackUnexpectedOtherDelta(otherDelta);
        }

        // Critical reentrancy protection: zero out maxPay BEFORE token transfer
        _expectedV3MaxPay = 0;
        _expectedV3Paid = true;

        // Balance check before transfer to verify exact deduction
        uint256 inBalBefore = IERC20(tokenIn).balanceOf(address(this));

        // Transfer exact input tokens to the verified pool
        _safeTransfer(tokenIn, expectedPool, uint256(payDelta));

        uint256 inBalAfter = IERC20(tokenIn).balanceOf(address(this));
        uint256 actualPaid = inBalBefore - inBalAfter;
        if (actualPaid != uint256(payDelta)) {
            revert FeeOnTransferUnsupported(tokenIn, uint256(payDelta), actualPaid);
        }
    }

    function _safeTransfer(address token, address to, uint256 value) internal {
        (bool success, bytes memory data) = token.call(
            abi.encodeWithSelector(IERC20.transfer.selector, to, value)
        );
        if (!success || (data.length != 0 && !abi.decode(data, (bool)))) {
            revert FeeOnTransferUnsupported(token, value, 0);
        }
    }

    // ------------------------------------------------------------------------
    // Supported Callbacks: ONLY Verified Uniswap V3 & Ramses V3
    // (Algebra and generic callbacks strictly omitted/unsupported)
    // ------------------------------------------------------------------------
    /// @notice Standard Uniswap V3 swap callback
    function uniswapV3SwapCallback(int256 a0, int256 a1, bytes calldata) external {
        _handleV3Callback(a0, a1);
    }

    /// @notice Ramses V3 swap callback
    function ramsesV3SwapCallback(int256 a0, int256 a1, bytes calldata) external {
        _handleV3Callback(a0, a1);
    }
}
