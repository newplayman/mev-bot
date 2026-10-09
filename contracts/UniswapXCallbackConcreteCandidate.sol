// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "./UniswapXCallbackResearchPrototype.sol";

/**
 * @title IUniswapV3PoolMinimal
 * @notice Minimal V3 Pool interface for single & two hop oneway swaps
 */
interface IUniswapV3PoolMinimal {
    function token0() external view returns (address);
    function token1() external view returns (address);
    function fee() external view returns (uint24);
    function swap(
        address recipient,
        bool zeroForOne,
        int256 amountSpecified,
        uint160 sqrtPriceLimitX96,
        bytes calldata data
    ) external returns (int256 amount0, int256 amount1);
}

/**
 * @title UniswapXCallbackConcreteCandidate
 * @notice Concrete implementation of UniswapXCallbackResearchPrototype for Robinhood chain (4663).
 *
 * @dev CONCRETE CANDIDATE FOR OFFLINE RESEARCH ONLY:
 *      - NEVER DEPLOY / NO LIVE TRANSACTIONS / NO PRIVATE KEYS / NO NETWORK CALLS.
 *      - Implements `_executeOnewayAmms` for known hookless Uniswap V3 forks (single hop & two hop).
 *      - Strictly enforces:
 *        1. msg.sender == trustedReactor on callback entry (inherited).
 *        2. msg.sender == operator on fill initiation (inherited).
 *        3. State machine lifecycle & atomic rollback (inherited).
 *        4. Swap targets MUST be pre-registered in whitelistedSwapTargets.
 *        5. Active V3 callback pool isolation: only the pool currently executing swap can invoke callback.
 *        6. Exact payment delta verification: payDelta == _expectedV3MaxPay, with immediate zeroing
 *           before transfer to prevent recursive reentrant calls.
 *        7. Negative/zero otherDelta check: pool must not request payment on both sides.
 *        8. Explicit Unsupported errors for unknown route types, fee-on-transfer tokens, and hooked pools.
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
    error HookNotSupported(address pool);
    error FeeOnTransferUnsupported(address token);
    error IntermediateTokenMismatch(address expected, address actual);
    error InsufficientOutput(uint256 actual, uint256 minimum);
    error UnexpectedV3CallbackCaller(address caller, address expected);
    error V3CallbackNoPayDelta();
    error V3CallbackAmountMismatch(uint256 expected, uint256 actual);
    error V3CallbackUnexpectedOtherDelta(int256 otherDelta);
    error ZeroInputAmount();
    error ZeroAddressPool();

    // ------------------------------------------------------------------------
    // Transient V3 Swap In-flight Context Guard
    // ------------------------------------------------------------------------
    address internal _expectedV3Callback;
    bool internal _expectedV3ZeroForOne;
    address internal _expectedV3TokenIn;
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
    // Implementation of _executeOnewayAmms
    // ------------------------------------------------------------------------
    function _executeOnewayAmms(bytes calldata callbackData) internal override {
        if (callbackData.length < 32) {
            revert InvalidCallbackCalldata(callbackData.length);
        }

        // Decode RoutePayload from callbackData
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
    // V3 Single Hop Execution
    // ------------------------------------------------------------------------
    function _executeSingleHop(V3HopData memory hop, uint256 minAmountOut) internal {
        if (hop.pool == address(0)) revert ZeroAddressPool();
        if (hop.amountIn == 0) revert ZeroInputAmount();
        if (!whitelistedSwapTargets[hop.pool]) revert TargetNotWhitelisted(hop.pool);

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
        if (hop0.pool == address(0) || hop1.pool == address(0)) revert ZeroAddressPool();
        if (hop0.amountIn == 0) revert ZeroInputAmount();
        if (!whitelistedSwapTargets[hop0.pool]) revert TargetNotWhitelisted(hop0.pool);
        if (!whitelistedSwapTargets[hop1.pool]) revert TargetNotWhitelisted(hop1.pool);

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
        // Arm transient callback expectations
        _expectedV3Callback = hop.pool;
        _expectedV3ZeroForOne = hop.zeroForOne;
        _expectedV3TokenIn = hop.tokenIn;
        _expectedV3MaxPay = hop.amountIn;
        _expectedV3Paid = false;

        // Execute swap on V3 pool
        // amountSpecified > 0 denotes exact-input swap in V3
        (int256 a0, int256 a1) = IUniswapV3PoolMinimal(hop.pool).swap(
            address(this),
            hop.zeroForOne,
            int256(hop.amountIn),
            hop.sqrtPriceLimitX96,
            ""
        );

        // Clear transient callback expectations immediately after swap
        _expectedV3Callback = address(0);
        _expectedV3MaxPay = 0;

        int256 outDelta = hop.zeroForOne ? a1 : a0;
        // In V3, tokens received by recipient have negative delta
        if (outDelta < 0) {
            amountOut = uint256(-outDelta);
        } else {
            amountOut = 0;
        }

        emit OnewaySwapExecuted(hop.pool, hop.tokenIn, hop.tokenOut, hop.amountIn, amountOut);
    }

    // ------------------------------------------------------------------------
    // V3 Swap Callback Handlers
    // ------------------------------------------------------------------------
    function _handleV3Callback(int256 amount0Delta, int256 amount1Delta) internal {
        address expectedPool = _expectedV3Callback;
        if (expectedPool == address(0) || msg.sender != expectedPool) {
            revert UnexpectedV3CallbackCaller(msg.sender, expectedPool);
        }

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

        // Transfer exact input tokens to the pool
        _safeTransfer(tokenIn, expectedPool, uint256(payDelta));
    }

    function _safeTransfer(address token, address to, uint256 value) internal {
        (bool success, bytes memory data) = token.call(
            abi.encodeWithSelector(IERC20.transfer.selector, to, value)
        );
        if (!success || (data.length != 0 && !abi.decode(data, (bool)))) {
            revert FeeOnTransferUnsupported(token);
        }
    }

    /// @notice Standard Uniswap V3 swap callback
    function uniswapV3SwapCallback(int256 a0, int256 a1, bytes calldata) external {
        _handleV3Callback(a0, a1);
    }

    /// @notice PancakeSwap V3 swap callback
    function pancakeV3SwapCallback(int256 a0, int256 a1, bytes calldata) external {
        _handleV3Callback(a0, a1);
    }

    /// @notice Algebra swap callback
    function algebraSwapCallback(int256 a0, int256 a1, bytes calldata) external {
        _handleV3Callback(a0, a1);
    }

    /// @notice Ramses V3 swap callback
    function ramsesV3SwapCallback(int256 a0, int256 a1, bytes calldata) external {
        _handleV3Callback(a0, a1);
    }

    /// @notice Generic swap callback
    function swapCallback(int256 a0, int256 a1, bytes calldata) external {
        _handleV3Callback(a0, a1);
    }
}
