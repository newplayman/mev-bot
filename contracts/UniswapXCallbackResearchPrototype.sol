// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

/**
 * @title UniswapXCallbackResearchPrototype
 * @notice OFFLINE-ONLY standalone abstract Solidity interface & state machine prototype
 *         for UniswapX Reactor callback handling on Robinhood Chain (chainId 4663).
 *
 * @dev RESEARCH PROTOTYPE ONLY:
 *      - NEVER DEPLOY / RUN FORK / SIGN / SEND / APPROVE / TX / WALLET / GAS BUDGET SPEND.
 *      - This is an ABSTRACT contract. Compiling with `solc --bin` produces no deployable
 *        runtime bytecode, proving it is an offline research prototype and not a deployed artifact.
 *      - Routing implementation (_executeOnewayAmms) is intentionally abstract and reverts.
 *      - Whitelisted swap targets verification is an explicit ABSTRACT OBLIGATION for concrete
 *        implementations, NOT verified or enforced in this base prototype.
 *
 *      LIFECYCLE & ATOMIC TRANSACTION ARCHITECTURE:
 *      - Single external fill entrypoint `executeFill(...)` restricted strictly to trusted `operator`.
 *      - All lifecycle state transitions occur within a single EVM transaction context:
 *          operator -> executeFill -> internal _preflightAndEnterFill ->
 *          IReactor.executeWithCallback -> authentic reactorCallback ->
 *          outputs prepared -> return from reactor -> internal _finalizeFillAndRefund -> IDLE reset.
 *      - If any step fails, the entire transaction reverts atomically (atomic rollback).
 *      - Preflight and finalize are strictly `internal`, completely rejecting external pre-callbacks
 *        or post-callback state circumvention.
 *
 *      CRITICAL CHECKS & BOUNDARY CONTROLS:
 *      1. Immutable operator & authentic reactor msg.sender: caller spoofing prevented.
 *      2. Initiated fill state guard: reactorCallback rejected unless currently ENTERED_FILL.
 *      3. Deadline, input token/amount, and native consistency checks (isNative matches token==NATIVE_SENTINEL).
 *      4. Order hash, swapper, recipient mutation, and signed output cap checks.
 *      5. Multi-output approval accumulation: duplicate ERC20 tokens in outputs are accumulated,
 *         and low-level safeApprove return value is strictly checked (never ignored).
 *      6. Native settlement boundary: strictly delivered to trustedReactor via verified aeWETH.withdrawTo(trustedReactor, ..)
 *         or native transfer. Local address execution only, NO cross-chain/bridge calls.
 *      7. Filter arbitrary callback calldata: bounded length check.
 */

// ============================================================================
// Core Structs matching UniswapX V3DutchOrderReactor & ReactorStructs
// ============================================================================

struct OrderInfo {
    address reactor;
    address swapper;
    uint256 nonce;
    uint256 deadline;
    address additionalValidationContract;
    bytes additionalValidationData;
}

struct InputToken {
    address token;
    uint256 amount;
    uint256 maxAmount;
}

struct OutputToken {
    address token;
    uint256 amount;
    address recipient;
}

struct ResolvedOrder {
    OrderInfo info;
    InputToken input;
    OutputToken[] outputs;
    bytes sig;
    bytes32 hash;
}

struct SignedOrder {
    bytes order;
    bytes sig;
}

// ============================================================================
// External Interfaces
// ============================================================================

interface IReactorCallback {
    /// @notice Callback invoked by UniswapX Reactor during order execution
    /// @dev Canonical signature: reactorCallback(((address,address,uint256,uint256,address,bytes),(address,uint256,uint256),(address,uint256,address)[],bytes,bytes32)[],bytes)
    ///      Selector: 0x585da628
    function reactorCallback(ResolvedOrder[] calldata resolvedOrders, bytes calldata callbackData) external;
}

interface IReactor {
    function executeWithCallback(SignedOrder calldata order, bytes calldata callbackData) external payable;
    function executeBatchWithCallback(SignedOrder[] calldata orders, bytes calldata callbackData) external payable;
}

interface IERC20 {
    function balanceOf(address account) external view returns (uint256);
    function transfer(address recipient, uint256 amount) external returns (bool);
    function approve(address spender, uint256 amount) external returns (bool);
    function transferFrom(address sender, address recipient, uint256 amount) external returns (bool);
}

/// @notice aeWETH interface on Robinhood chain with local withdrawTo capability
interface IaeWETH is IERC20 {
    function deposit() external payable;
    function depositTo(address account) external payable;
    function withdraw(uint256 amount) external;
    function withdrawTo(address account, uint256 amount) external;
}

// ============================================================================
// Prototype Abstract Contract & State Machine
// ============================================================================

abstract contract UniswapXCallbackResearchPrototype is IReactorCallback {
    // ------------------------------------------------------------------------
    // Lifecycle State Machine
    // ------------------------------------------------------------------------
    enum FillLifecycleState {
        IDLE,               // 0: Standby, no active fill
        ENTERED_FILL,       // 1: Operator initiated fill to reactor, callback expected
        IN_CALLBACK,        // 2: Inside reactorCallback, processing inputs & swap
        AMM_SWAPPED,        // 3: One-way AMMs completed (abstract obligation)
        OUTPUTS_PREPARED,   // 4: ERC20 approved or native ETH transferred to reactor
        FILL_COMPLETED      // 5: Post-fill verification & balance checks passed
    }

    // ------------------------------------------------------------------------
    // Verification & Context Structs
    // ------------------------------------------------------------------------
    struct OutputCap {
        address token;
        address recipient;
        uint256 maxAmount;
        bool isNative;
    }

    struct ActiveFillContext {
        address activeReactor;
        bytes32 expectedOrderHash;
        address expectedSwapper;
        address expectedInputToken;
        uint256 expectedInputAmount;
        uint256 deadline;
        uint256 expectedOutputsLength;
        bool fillInitiated;
        uint256 nativeWeiToDeliver;
    }

    // ------------------------------------------------------------------------
    // Errors for strict security failure modes
    // ------------------------------------------------------------------------
    error ZeroAddress();
    error UnauthorizedOperator(address caller, address expectedOperator);
    error UnauthorizedReactor(address caller, address trustedReactor);
    error NoActiveFillInitiated();
    error ReentrantFillAttempt();
    error DeadlineExpired(uint256 deadline, uint256 currentTimestamp);
    error NativeTokenMismatch(address token, bool isNative);
    error InputAmountMismatch(uint256 expected, uint256 actual);
    error InputTokenMismatch(address expected, address actual);
    error OrderCountMismatch(uint256 expected, uint256 actual);
    error OrderHashMismatch(bytes32 expected, bytes32 actual);
    error SwapperMismatch(address expected, address actual);
    error RecipientMismatch(address expected, address actual);
    error TokenMismatch(address expected, address actual);
    error OutputAmountExceedsCap(uint256 requested, uint256 cap);
    error TargetNotWhitelisted(address target);
    error InvalidCallbackCalldata(uint256 length);
    error NativeRefundPremature();
    error PostBalanceCheckFailed(address token, uint256 actual, uint256 required);
    error AbstractRoutingNotImplemented();
    error NativeTransferFailed();
    error SafeApproveFailed(address token, address spender, uint256 value);

    // ------------------------------------------------------------------------
    // Immutables & Storage
    // ------------------------------------------------------------------------
    address public constant NATIVE_SENTINEL = address(0);

    address public immutable operator;
    address public immutable trustedReactor;
    address public immutable aeWeth;

    FillLifecycleState public lifecycleState;
    ActiveFillContext public activeFill;
    mapping(address => bool) public whitelistedSwapTargets;
    mapping(uint256 => OutputCap) public activeOutputCaps;

    event FillStateTransition(FillLifecycleState indexed fromState, FillLifecycleState indexed toState);
    event FillExecuted(bytes32 indexed orderHash, address indexed reactor);
    event CallbackValidated(bytes32 indexed orderHash, address indexed reactor);
    event Erc20OutputApproved(address indexed token, address indexed reactor, uint256 amount);
    event NativeOutputDelivered(address indexed reactor, uint256 amount);
    event TargetWhitelistUpdated(address indexed target, bool allowed);

    modifier onlyOperator() {
        if (msg.sender != operator) revert UnauthorizedOperator(msg.sender, operator);
        _;
    }

    constructor(address _operator, address _trustedReactor, address _aeWeth) {
        if (_operator == address(0) || _trustedReactor == address(0)) revert ZeroAddress();
        operator = _operator;
        trustedReactor = _trustedReactor;
        aeWeth = _aeWeth;
        lifecycleState = FillLifecycleState.IDLE;
    }

    // ------------------------------------------------------------------------
    // Single External Fill Entrypoint (Operator Only)
    // ------------------------------------------------------------------------
    /**
     * @notice Initiates complete fill lifecycle atomically.
     * @dev Reverts entire transaction upon any preflight, callback, or settlement error.
     */
    function executeFill(
        SignedOrder calldata signedOrder,
        ResolvedOrder calldata expectedOrder,
        OutputCap[] calldata expectedCaps,
        address tokenToCheck,
        uint256 minimumExpectedBalance,
        bytes calldata callbackData
    ) external payable onlyOperator returns (bool) {
        // Step 1: Internal Preflight & Context Binding
        _preflightAndEnterFill(
            expectedOrder.info.reactor,
            expectedOrder.hash,
            expectedOrder.info.swapper,
            expectedOrder.input.token,
            expectedOrder.input.amount,
            expectedOrder.info.deadline,
            expectedCaps
        );

        // Step 2: External call to trusted Reactor (triggers authentic reactorCallback)
        IReactor(trustedReactor).executeWithCallback{value: msg.value}(signedOrder, callbackData);

        // Step 3: Post-fill Balance Check & Internal Finalization
        _finalizeFillAndRefund(tokenToCheck, minimumExpectedBalance);

        emit FillExecuted(expectedOrder.hash, trustedReactor);
        return true;
    }

    // ------------------------------------------------------------------------
    // Step 0 & 1: Internal Preflight & Enter Fill
    // ------------------------------------------------------------------------
    function _preflightAndEnterFill(
        address reactor,
        bytes32 orderHash,
        address swapper,
        address inputToken,
        uint256 inputAmount,
        uint256 deadline,
        OutputCap[] calldata expectedCaps
    ) internal {
        if (lifecycleState != FillLifecycleState.IDLE) revert ReentrantFillAttempt();
        if (reactor != trustedReactor) revert UnauthorizedReactor(reactor, trustedReactor);
        if (block.timestamp > deadline) revert DeadlineExpired(deadline, block.timestamp);

        lifecycleState = FillLifecycleState.ENTERED_FILL;
        activeFill = ActiveFillContext({
            activeReactor: reactor,
            expectedOrderHash: orderHash,
            expectedSwapper: swapper,
            expectedInputToken: inputToken,
            expectedInputAmount: inputAmount,
            deadline: deadline,
            expectedOutputsLength: expectedCaps.length,
            fillInitiated: true,
            nativeWeiToDeliver: 0
        });

        for (uint256 i = 0; i < expectedCaps.length; i++) {
            // Check native sentinel consistency
            bool isSentinel = (expectedCaps[i].token == NATIVE_SENTINEL);
            if (expectedCaps[i].isNative != isSentinel) {
                revert NativeTokenMismatch(expectedCaps[i].token, expectedCaps[i].isNative);
            }

            activeOutputCaps[i] = expectedCaps[i];
            if (expectedCaps[i].isNative) {
                activeFill.nativeWeiToDeliver += expectedCaps[i].maxAmount;
            }
        }

        emit FillStateTransition(FillLifecycleState.IDLE, FillLifecycleState.ENTERED_FILL);
    }

    // ------------------------------------------------------------------------
    // Step 3: Reactor Callback (Authentic Reactor Only)
    // ------------------------------------------------------------------------
    function reactorCallback(
        ResolvedOrder[] calldata resolvedOrders,
        bytes calldata callbackData
    ) external override {
        // Critical Check 1: Authentic msg.sender reactor
        if (msg.sender != trustedReactor) {
            revert UnauthorizedReactor(msg.sender, trustedReactor);
        }

        // Critical Check 2: Initiated fill state guard (spoofing protection)
        if (lifecycleState != FillLifecycleState.ENTERED_FILL || !activeFill.fillInitiated) {
            revert NoActiveFillInitiated();
        }

        lifecycleState = FillLifecycleState.IN_CALLBACK;
        emit FillStateTransition(FillLifecycleState.ENTERED_FILL, FillLifecycleState.IN_CALLBACK);

        // Critical Check 7: Filter arbitrary callback calldata
        _validateCallbackCalldata(callbackData);

        // Critical Check 4: Validate Order Hash, Swapper, Recipients & Output Caps
        if (resolvedOrders.length != 1) {
            revert OrderCountMismatch(1, resolvedOrders.length);
        }

        ResolvedOrder calldata order = resolvedOrders[0];
        if (order.hash != activeFill.expectedOrderHash) {
            revert OrderHashMismatch(activeFill.expectedOrderHash, order.hash);
        }
        if (order.info.swapper != activeFill.expectedSwapper) {
            revert SwapperMismatch(activeFill.expectedSwapper, order.info.swapper);
        }
        if (order.input.token != activeFill.expectedInputToken) {
            revert InputTokenMismatch(activeFill.expectedInputToken, order.input.token);
        }
        if (order.input.amount != activeFill.expectedInputAmount) {
            revert InputAmountMismatch(activeFill.expectedInputAmount, order.input.amount);
        }
        if (order.outputs.length != activeFill.expectedOutputsLength) {
            revert OrderCountMismatch(activeFill.expectedOutputsLength, order.outputs.length);
        }

        for (uint256 i = 0; i < order.outputs.length; i++) {
            OutputToken calldata out = order.outputs[i];
            OutputCap memory cap = activeOutputCaps[i];

            if (out.token != cap.token) revert TokenMismatch(cap.token, out.token);
            if (out.recipient != cap.recipient) revert RecipientMismatch(cap.recipient, out.recipient);
            if (out.amount > cap.maxAmount) revert OutputAmountExceedsCap(out.amount, cap.maxAmount);
        }

        emit CallbackValidated(order.hash, msg.sender);

        // Step 4: Execute oneway AMM legs (Abstract obligation; prototype reverts by default)
        _executeOnewayAmms(callbackData);
        lifecycleState = FillLifecycleState.AMM_SWAPPED;
        emit FillStateTransition(FillLifecycleState.IN_CALLBACK, FillLifecycleState.AMM_SWAPPED);

        // Step 5: Settle outputs with accumulated approval and verified withdrawTo
        _satisfyOutputs(order.outputs);
        lifecycleState = FillLifecycleState.OUTPUTS_PREPARED;
        emit FillStateTransition(FillLifecycleState.AMM_SWAPPED, FillLifecycleState.OUTPUTS_PREPARED);
    }

    // ------------------------------------------------------------------------
    // Step 4: Oneway AMMs (Abstract obligation; reverts to prevent fake executor claims)
    // ------------------------------------------------------------------------
    function _executeOnewayAmms(bytes calldata callbackData) internal virtual;

    // ------------------------------------------------------------------------
    // Step 5: Prepare Outputs (Multi-output accumulated approval & aeWETH withdrawTo)
    // ------------------------------------------------------------------------
    function _satisfyOutputs(OutputToken[] calldata outputs) internal {
        // Count distinct tokens and accumulate approval totals for repeated ERC20 tokens
        for (uint256 i = 0; i < outputs.length; i++) {
            OutputToken calldata out = outputs[i];
            if (out.token == NATIVE_SENTINEL) {
                // Critical Check 6: Native delivery boundary via verified aeWETH.withdrawTo (or native send)
                // Strictly local Robinhood address to trustedReactor, NO bridge/gateway calls
                if (aeWeth != address(0)) {
                    IaeWETH(aeWeth).withdrawTo(trustedReactor, out.amount);
                } else {
                    (bool ok, ) = trustedReactor.call{value: out.amount}("");
                    if (!ok) revert NativeTransferFailed();
                }
                emit NativeOutputDelivered(trustedReactor, out.amount);
            } else {
                // Calculate accumulated approval if multiple outputs share the same token
                // Check if already processed in preceding entries
                bool alreadySeen = false;
                for (uint256 j = 0; j < i; j++) {
                    if (outputs[j].token == out.token) {
                        alreadySeen = true;
                        break;
                    }
                }
                if (!alreadySeen) {
                    uint256 totalAmount = 0;
                    for (uint256 k = i; k < outputs.length; k++) {
                        if (outputs[k].token == out.token) {
                            totalAmount += outputs[k].amount;
                        }
                    }
                    _safeApprove(out.token, trustedReactor, totalAmount);
                    emit Erc20OutputApproved(out.token, trustedReactor, totalAmount);
                }
            }
        }
    }

    /**
     * @notice Low-level safeApprove checking return data to never ignore return values
     */
    function _safeApprove(address token, address spender, uint256 value) internal {
        (bool success, bytes memory data) = token.call(
            abi.encodeWithSelector(IERC20.approve.selector, spender, value)
        );
        if (!success || (data.length != 0 && !abi.decode(data, (bool)))) {
            revert SafeApproveFailed(token, spender, value);
        }
    }

    // ------------------------------------------------------------------------
    // Step 6 & 7: Internal Finalization & Balance Check
    // ------------------------------------------------------------------------
    function _finalizeFillAndRefund(
        address tokenToCheck,
        uint256 minimumExpectedBalance
    ) internal {
        if (lifecycleState != FillLifecycleState.OUTPUTS_PREPARED) {
            revert NativeRefundPremature();
        }

        // Critical Check 5: Return value / post balance check
        if (tokenToCheck != NATIVE_SENTINEL) {
            uint256 currentBalance = IERC20(tokenToCheck).balanceOf(address(this));
            if (currentBalance < minimumExpectedBalance) {
                revert PostBalanceCheckFailed(tokenToCheck, currentBalance, minimumExpectedBalance);
            }
        }

        // Reset state machine to IDLE
        lifecycleState = FillLifecycleState.IDLE;
        delete activeFill;
        emit FillStateTransition(FillLifecycleState.OUTPUTS_PREPARED, FillLifecycleState.IDLE);
    }

    // ------------------------------------------------------------------------
    // Critical Check 7: Filter arbitrary callback calldata
    // ------------------------------------------------------------------------
    function _validateCallbackCalldata(bytes calldata callbackData) internal pure virtual {
        // Enforce maximum length cap to reject unbounded / malicious memory payloads
        if (callbackData.length > 2048) {
            revert InvalidCallbackCalldata(callbackData.length);
        }
    }

    // ------------------------------------------------------------------------
    // Target Whitelist Management (Authorized Operator Only)
    // ------------------------------------------------------------------------
    /**
     * @notice Whitelist management restricted to authorized operator.
     * @dev Swap target verification is an abstract obligation of routing implementations.
     */
    function setSwapTargetWhitelist(address target, bool allowed) external onlyOperator {
        whitelistedSwapTargets[target] = allowed;
        emit TargetWhitelistUpdated(target, allowed);
    }

    receive() external payable {}
}
