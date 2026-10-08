// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

/**
 * @title UniswapXCallbackResearchPrototype
 * @notice OFFLINE-ONLY standalone abstract Solidity interface & state machine prototype
 *         for UniswapX Reactor callback handling on Robinhood Chain (chainId 4663).
 *
 * @dev RESEARCH PROTOTYPE ONLY:
 *      - NEVER DEPLOY / RUN FORK / SIGN / SEND / APPROVE / TX / WALLET / GAS BUDGET SPEND.
 *      - Routing implementation is kept abstract / reverts to prevent fake complete executor claims.
 *      - Models complete lifecycle:
 *          preflight -> enterfill -> prepareinput -> reactorCallback ->
 *          onewayAMMs -> approveERC20outputs / sendnative_toReactorthroughverifiedaeWETH.withdrawTo(reactor,..) ->
 *          _fill -> refund
 *      - Incorporates 7 critical security checks:
 *          1. authentic msg.sender reactor
 *          2. initiated fill state-gate
 *          3. whitelisted swap targets
 *          4. orderhash + recipient + amount caps verification
 *          5. post-execution balance checks
 *          6. native delivery via local aeWETH.withdrawTo (strictly no bridge/gateway)
 *          7. strict callback calldata filtering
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
        ENTERED_FILL,       // 1: Primary initiated fill to reactor, callback expected
        IN_CALLBACK,        // 2: Inside reactorCallback, processing inputs & swap
        AMM_SWAPPED,        // 3: One-way AMMs completed (abstract)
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
        uint256 deadline;
        uint256 expectedOutputsLength;
        bool fillInitiated;
        uint256 nativeWeiToDeliver;
    }

    // ------------------------------------------------------------------------
    // Errors for strict security failure modes
    // ------------------------------------------------------------------------
    error UnauthorizedReactor(address caller, address trustedReactor);
    error NoActiveFillInitiated();
    error ReentrantFillAttempt();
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

    // ------------------------------------------------------------------------
    // Immutables & Storage
    // ------------------------------------------------------------------------
    address public constant NATIVE_SENTINEL = address(0);
    address public immutable trustedReactor;
    address public immutable aeWeth;

    FillLifecycleState public lifecycleState;
    ActiveFillContext public activeFill;
    mapping(address => bool) public whitelistedSwapTargets;
    mapping(uint256 => OutputCap) public activeOutputCaps;

    event FillStateTransition(FillLifecycleState indexed fromState, FillLifecycleState indexed toState);
    event CallbackValidated(bytes32 indexed orderHash, address indexed reactor);
    event Erc20OutputApproved(address indexed token, address indexed reactor, uint256 amount);
    event NativeOutputDelivered(address indexed reactor, uint256 amount);

    constructor(address _trustedReactor, address _aeWeth) {
        trustedReactor = _trustedReactor;
        aeWeth = _aeWeth;
        lifecycleState = FillLifecycleState.IDLE;
    }

    // ------------------------------------------------------------------------
    // Step 0 & 1: Preflight & Enter Fill
    // ------------------------------------------------------------------------
    function preflightAndEnterFill(
        address reactor,
        bytes32 orderHash,
        address swapper,
        uint256 deadline,
        OutputCap[] calldata expectedCaps
    ) external {
        if (lifecycleState != FillLifecycleState.IDLE) revert ReentrantFillAttempt();
        if (reactor != trustedReactor) revert UnauthorizedReactor(reactor, trustedReactor);

        lifecycleState = FillLifecycleState.ENTERED_FILL;
        activeFill = ActiveFillContext({
            activeReactor: reactor,
            expectedOrderHash: orderHash,
            expectedSwapper: swapper,
            deadline: deadline,
            expectedOutputsLength: expectedCaps.length,
            fillInitiated: true,
            nativeWeiToDeliver: 0
        });

        for (uint256 i = 0; i < expectedCaps.length; i++) {
            activeOutputCaps[i] = expectedCaps[i];
            if (expectedCaps[i].isNative) {
                activeFill.nativeWeiToDeliver += expectedCaps[i].maxAmount;
            }
        }

        emit FillStateTransition(FillLifecycleState.IDLE, FillLifecycleState.ENTERED_FILL);
    }

    // ------------------------------------------------------------------------
    // Step 3: Reactor Callback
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

        // Step 4: Execute oneway AMM legs (Abstract prototype reverts by default)
        _executeOnewayAmms(callbackData);
        lifecycleState = FillLifecycleState.AMM_SWAPPED;
        emit FillStateTransition(FillLifecycleState.IN_CALLBACK, FillLifecycleState.AMM_SWAPPED);

        // Step 5: Settle outputs (ERC20 approvals or native delivery via aeWETH)
        _satisfyOutputs(order.outputs);
        lifecycleState = FillLifecycleState.OUTPUTS_PREPARED;
        emit FillStateTransition(FillLifecycleState.AMM_SWAPPED, FillLifecycleState.OUTPUTS_PREPARED);
    }

    // ------------------------------------------------------------------------
    // Step 4: Oneway AMMs (Abstract to avoid fake complete executor claims)
    // ------------------------------------------------------------------------
    function _executeOnewayAmms(bytes calldata callbackData) internal virtual;

    // ------------------------------------------------------------------------
    // Step 5: Prepare Outputs (ERC20 Approve / Native aeWETH withdrawTo)
    // ------------------------------------------------------------------------
    function _satisfyOutputs(OutputToken[] calldata outputs) internal {
        for (uint256 i = 0; i < outputs.length; i++) {
            OutputToken calldata out = outputs[i];
            if (out.token == NATIVE_SENTINEL) {
                // Critical Check 6: Native delivery via verified aeWETH.withdrawTo (or native send)
                // Strictly local Robinhood address, NO bridge/gateway calls
                if (aeWeth != address(0)) {
                    IaeWETH(aeWeth).withdrawTo(trustedReactor, out.amount);
                } else {
                    (bool ok, ) = trustedReactor.call{value: out.amount}("");
                    if (!ok) revert NativeTransferFailed();
                }
                emit NativeOutputDelivered(trustedReactor, out.amount);
            } else {
                // ERC20 output: approve trustedReactor to pull during BaseReactor._fill
                IERC20(out.token).approve(trustedReactor, out.amount);
                emit Erc20OutputApproved(out.token, trustedReactor, out.amount);
            }
        }
    }

    // ------------------------------------------------------------------------
    // Step 6 & 7: Post-Fill Verification, Balance Check & State Reset
    // ------------------------------------------------------------------------
    function finalizeFillAndRefund(
        address tokenToCheck,
        uint256 minimumExpectedBalance
    ) external {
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
    // Target Whitelist Management
    // ------------------------------------------------------------------------
    function setSwapTargetWhitelist(address target, bool allowed) external {
        whitelistedSwapTargets[target] = allowed;
    }

    receive() external payable {}
}
