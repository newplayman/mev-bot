// SPDX-License-Identifier: MIT
pragma solidity 0.8.26;

/**
 * @title T009CallbackAccounting
 * @notice Pure state accounting primitive and terminal inventory / refund accounting library.
 * @dev FOREGROUND ONLY / RESEARCH ONLY.
 *      Designed for pure/view terminal inventory floor evaluation and refund calculations.
 *      Contains NO deployable AMM executor, NO production hooks, NO token.transfer/approve/call operations.
 *      Separates Operator / auth / context obligations from pure accounting proofs.
 */

library T009CallbackAccountingLib {
    address public constant NATIVE_SENTINEL = address(0);

    struct InventoryFloorConfig {
        address asset;
        uint256 startingInventory;
        uint256 minProfitFloor;
        uint256 refundCap;
    }

    struct OutputSpec {
        address token;
        address recipient;
        uint256 amount;
    }

    struct AggregatedTokenRequirement {
        address token;
        uint256 totalAmount;
    }

    struct TerminalAssetAssessment {
        address asset;
        uint256 terminalBalance;
        uint256 requiredFloor;
        uint256 surplus;
        uint256 deficit;
        uint256 eligibleRefund;
        bool floorSatisfied;
        bool feeOnTransferSuspected;
    }

    struct SameHashUnwrapProposal {
        bytes32 expectedHash;
        bytes32 actualHash;
        address wrappedToken;
        uint256 proposalAmount;
        bool backingVerified;
    }

    // Custom errors for precise accounting bounds
    error FloorViolation(address asset, uint256 actualBalance, uint256 requiredFloor, uint256 deficit);
    error Uint256Overflow(address asset);
    error GasUnitMixProhibited(address asset);
    error NativeWrappedCurrencyMismatch(address requestedAsset, address providedAsset);
    error MissingBalanceTrace(address asset);
    error RefundCapExceeded(uint256 computedRefund, uint256 refundCap);
    error SpendCapExceeded(address asset, uint256 requiredAmount, uint256 spendCap);
    error FeeOnTransferUnknown(address asset);
    error UnwrapProposalHashMismatch(bytes32 expectedHash, bytes32 actualHash);
    error UnwrapBackingUnverified(address wrappedToken);
    error BaselineInventoryLoss(address asset, uint256 startingInventory, uint256 terminalBalance);

    /**
     * @notice Aggregates multi-recipient outputs by unique token and enforces spend caps.
     * @param outputs List of individual recipient output specifications.
     * @param capTokens Tokens corresponding to spend caps.
     * @param spendCaps Maximum allowable spend per cap token.
     * @return aggregated Aggregated required outputs per unique token.
     */
    function aggregateOutputs(
        OutputSpec[] memory outputs,
        address[] memory capTokens,
        uint256[] memory spendCaps
    ) internal pure returns (AggregatedTokenRequirement[] memory aggregated) {
        uint256 len = outputs.length;
        if (len == 0) {
            return new AggregatedTokenRequirement[](0);
        }

        // Count unique tokens
        address[] memory uniqueTokens = new address[](len);
        uint256 uniqueCount = 0;

        for (uint256 i = 0; i < len; i++) {
            address t = outputs[i].token;
            bool exists = false;
            for (uint256 j = 0; j < uniqueCount; j++) {
                if (uniqueTokens[j] == t) {
                    exists = true;
                    break;
                }
            }
            if (!exists) {
                uniqueTokens[uniqueCount] = t;
                uniqueCount++;
            }
        }

        aggregated = new AggregatedTokenRequirement[](uniqueCount);

        // Sum outputs per unique token
        for (uint256 i = 0; i < uniqueCount; i++) {
            address t = uniqueTokens[i];
            uint256 total = 0;
            for (uint256 j = 0; j < len; j++) {
                if (outputs[j].token == t) {
                    uint256 amt = outputs[j].amount;
                    if (type(uint256).max - total < amt) {
                        revert Uint256Overflow(t);
                    }
                    total += amt;
                }
            }
            aggregated[i] = AggregatedTokenRequirement({
                token: t,
                totalAmount: total
            });

            // Enforce spend cap if specified
            for (uint256 k = 0; k < capTokens.length; k++) {
                if (capTokens[k] == t && spendCaps.length > k) {
                    if (total > spendCaps[k]) {
                        revert SpendCapExceeded(t, total, spendCaps[k]);
                    }
                }
            }
        }
    }

    /**
     * @notice Computes preserved inventory floor (starting inventory + minimum profit floor).
     * @param startingInventory Baseline inventory to preserve.
     * @param minProfitFloor Required incremental profit floor in the same asset.
     * @return floor The minimum acceptable terminal balance.
     */
    function computeFloor(
        uint256 startingInventory,
        uint256 minProfitFloor
    ) internal pure returns (uint256 floor) {
        if (type(uint256).max - startingInventory < minProfitFloor) {
            revert Uint256Overflow(address(0));
        }
        floor = startingInventory + minProfitFloor;
    }

    /**
     * @notice Assesses terminal balance against starting inventory and minimum profit floor.
     * @dev Strictly prohibits claiming event diffs as real storage balance.
     * @param config Inventory floor configuration.
     * @param terminalBalance Injected observed terminal balance.
     * @param balanceTraceAvailable Whether a verifiable balance trace was observed.
     * @param feeSuspected Whether fee-on-transfer is suspected.
     * @return assessment Structured assessment of floor satisfaction and eligible refund.
     */
    function assessTerminalBalance(
        InventoryFloorConfig memory config,
        uint256 terminalBalance,
        bool balanceTraceAvailable,
        bool feeSuspected
    ) internal pure returns (TerminalAssetAssessment memory assessment) {
        if (!balanceTraceAvailable) {
            revert MissingBalanceTrace(config.asset);
        }

        uint256 requiredFloor = computeFloor(config.startingInventory, config.minProfitFloor);

        if (terminalBalance < requiredFloor) {
            uint256 deficit = requiredFloor - terminalBalance;
            assessment = TerminalAssetAssessment({
                asset: config.asset,
                terminalBalance: terminalBalance,
                requiredFloor: requiredFloor,
                surplus: 0,
                deficit: deficit,
                eligibleRefund: 0,
                floorSatisfied: false,
                feeOnTransferSuspected: feeSuspected
            });
            return assessment;
        }

        uint256 surplus = terminalBalance - requiredFloor;
        uint256 refund = surplus;
        if (config.refundCap > 0 && refund > config.refundCap) {
            refund = config.refundCap;
        }

        assessment = TerminalAssetAssessment({
            asset: config.asset,
            terminalBalance: terminalBalance,
            requiredFloor: requiredFloor,
            surplus: surplus,
            deficit: 0,
            eligibleRefund: refund,
            floorSatisfied: true,
            feeOnTransferSuspected: feeSuspected
        });
    }

    /**
     * @notice Enforces strict currency distinction between native ETH and wrapped tokens.
     * @dev Automatic conversion is prohibited. Wrapper conversion is ONLY permitted
     *      upon provision of an explicit SAME-hash unwrap proposal with verified 1:1 backing.
     * @param requestedAsset Asset required (e.g. NATIVE_SENTINEL).
     * @param providedAsset Asset provided in proposal.
     * @param proposal Explicit unwrap proposal.
     */
    function validateAssetEquivalence(
        address requestedAsset,
        address providedAsset,
        SameHashUnwrapProposal memory proposal
    ) internal pure returns (bool) {
        if (requestedAsset == providedAsset) {
            return true;
        }

        // Native ETH cannot be satisfied by wrapped ERC20 automatically
        if (requestedAsset == NATIVE_SENTINEL) {
            if (proposal.actualHash == bytes32(0) || proposal.actualHash != proposal.expectedHash) {
                revert UnwrapProposalHashMismatch(proposal.expectedHash, proposal.actualHash);
            }
            if (!proposal.backingVerified) {
                revert UnwrapBackingUnverified(providedAsset);
            }
            if (proposal.wrappedToken != providedAsset) {
                revert NativeWrappedCurrencyMismatch(requestedAsset, providedAsset);
            }
            return true;
        }

        revert NativeWrappedCurrencyMismatch(requestedAsset, providedAsset);
    }

    /**
     * @notice Prohibits subtracting gas wei from ERC20 token balances.
     * @param asset Asset address being assessed.
     * @param gasWeiDeduction Gas wei amount attempted to be deducted.
     */
    function validateNoGasUnitMix(
        address asset,
        uint256 gasWeiDeduction
    ) internal pure {
        if (asset != NATIVE_SENTINEL && gasWeiDeduction > 0) {
            revert GasUnitMixProhibited(asset);
        }
    }
}

/**
 * @title IT009AccountingFinalizer
 * @notice Abstract finalizer interface integration sketch enforcing native & token inventory floors.
 * @dev Pure state accounting primitive; does not execute actual runtime transfers or approve calls.
 *      Separates operator and authorization duties from pure accounting proofs.
 */
abstract contract T009AccountingFinalizer {
    address public immutable operator;

    error UnauthorizedOperator(address caller, address authorizedOperator);
    error TerminalProofReverted(string reason);

    event TerminalAccountingVerified(
        address indexed asset,
        uint256 startingInventory,
        uint256 terminalBalance,
        uint256 requiredFloor,
        uint256 eligibleRefund,
        bool floorSatisfied
    );

    constructor(address _operator) {
        require(_operator != address(0), "ZeroOperatorProhibited");
        operator = _operator;
    }

    modifier onlyOperator() {
        if (msg.sender != operator) {
            revert UnauthorizedOperator(msg.sender, operator);
        }
        _;
    }

    /**
     * @notice Pure assessment of terminal inventory floor and refund calculation.
     * @dev External view hook enabling off-chain or on-chain verification without state mutation.
     */
    function verifyTerminalInventory(
        T009CallbackAccountingLib.InventoryFloorConfig memory config,
        uint256 terminalBalance,
        bool balanceTraceAvailable,
        bool feeSuspected
    ) external pure returns (T009CallbackAccountingLib.TerminalAssetAssessment memory assessment) {
        assessment = T009CallbackAccountingLib.assessTerminalBalance(
            config,
            terminalBalance,
            balanceTraceAvailable,
            feeSuspected
        );
    }

    /**
     * @notice Abstract sketch of terminal proof finalization.
     * @dev Concrete implementation must record the verified proof without executing transfers.
     */
    function finalizeTerminalAccountingProof(
        T009CallbackAccountingLib.InventoryFloorConfig memory config,
        uint256 terminalBalance,
        bool balanceTraceAvailable,
        bool feeSuspected
    ) external onlyOperator returns (T009CallbackAccountingLib.TerminalAssetAssessment memory assessment) {
        assessment = T009CallbackAccountingLib.assessTerminalBalance(
            config,
            terminalBalance,
            balanceTraceAvailable,
            feeSuspected
        );

        if (!assessment.floorSatisfied) {
            revert T009CallbackAccountingLib.FloorViolation(
                config.asset,
                terminalBalance,
                assessment.requiredFloor,
                assessment.deficit
            );
        }

        emit TerminalAccountingVerified(
            config.asset,
            config.startingInventory,
            terminalBalance,
            assessment.requiredFloor,
            assessment.eligibleRefund,
            assessment.floorSatisfied
        );

        _recordTerminalProof(config.asset, assessment);
    }

    /**
     * @notice Internal virtual proof recorder left to downstream implementation.
     */
    function _recordTerminalProof(
        address asset,
        T009CallbackAccountingLib.TerminalAssetAssessment memory assessment
    ) internal virtual;
}
