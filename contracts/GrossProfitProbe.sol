// SPDX-License-Identifier: MIT
pragma solidity 0.8.26;

/// @title GrossProfitProbe
/// @notice Read-only eth_call harness ONLY, injected via state override at a throwaway address,
///         never deployed. Wraps a raw call to ArbExecutorV1.executeArb(...) with a balanceOf
///         snapshot before and after, so a single eth_call can return the EXACT realized gross
///         profit (balanceAfter - balanceBefore, or the raw before/after pair) instead of only
///         a pass/fail signal at a given minProfit threshold. Used to directly compare
///         ArbExecutorV1's realized gross profit against ExecSimArbV4's recorded figure,
///         per-record, without inferring from minProfit-boundary reverts.
interface IERC20Read {
    function balanceOf(address account) external view returns (uint256);
}

contract GrossProfitProbe {
    /// @param target The ArbExecutorV1 address (state-override injected).
    /// @param tokenQuote The quote token to measure target's balance of, before and after.
    /// @param executeArbCalldata The exact executeArb(ArbPlan) calldata to forward to target.
    /// @return before_ target's tokenQuote balance immediately before the call.
    /// @return after_ target's tokenQuote balance immediately after the call.
    /// @return ok whether the forwarded call succeeded (did not revert).
    /// @return ret the forwarded call's raw return/revert data.
    function probe(
        address target,
        address tokenQuote,
        bytes calldata executeArbCalldata
    ) external returns (uint256 before_, uint256 after_, bool ok, bytes memory ret) {
        before_ = IERC20Read(tokenQuote).balanceOf(target);
        (ok, ret) = target.call(executeArbCalldata);
        after_ = IERC20Read(tokenQuote).balanceOf(target);
    }
}
