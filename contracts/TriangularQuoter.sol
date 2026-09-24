// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import "./UniversalOpportunityQuoter.sol";

/**
 * @title TriangularQuoter
 * @notice Sequential 3-leg circular arbitrage quoter.
 *         Inherits UniversalOpportunityQuoter to leverage unified multi-protocol single-leg quoting
 *         (Uniswap V3, Pancakeswap V3, Ramses V3, Uniswap V2, Uniswap V4).
 *         Reverts with explicit errors identifying failing leg when quotes cannot be completed.
 */
contract TriangularQuoter is UniversalOpportunityQuoter {
    error LegQuoteFailed(uint8 legIndex, address pool, bytes reason);
    error ZeroLegOutput(uint8 legIndex, address pool);
    error NoValidQuotes();

    struct LegQuoteState {
        bytes lastReason;
        address lastPool;
        uint8 lastLeg;
        bool hasValid;
        bool hasFailedLeg;
        bool hasZeroLeg;
    }

    function _quoteSingleHop(
        address pool,
        bytes memory poolKey,
        address tokenIn,
        uint256 amountIn,
        uint8 legIndex,
        LegQuoteState memory state
    ) internal returns (uint256 amountOut, uint8 modelFamily) {
        try this.quoteLeg(pool, poolKey, tokenIn, amountIn) returns (uint256 outVal, uint8 modelVal) {
            if (outVal == 0 || modelVal == MODEL_UNSUPPORTED) {
                state.hasZeroLeg = true;
                state.lastLeg = legIndex;
                state.lastPool = pool;
                return (0, MODEL_UNSUPPORTED);
            }
            return (outVal, modelVal);
        } catch (bytes memory r) {
            state.hasFailedLeg = true;
            state.lastReason = r;
            state.lastLeg = legIndex;
            state.lastPool = pool;
            return (0, MODEL_UNSUPPORTED);
        }
    }

    /**
     * @notice Sequentially quotes a 3-leg loop:
     *         tokens[0] -> tokens[1] via pools[0]
     *         tokens[1] -> tokens[2] via pools[1]
     *         tokens[2] -> tokens[0] via pools[2]
     * @param pools Array of 3 pool addresses
     * @param poolKeys Array of 3 poolKey byte encodings (V4 PoolKey, V2 feeBps, or empty for V3)
     * @param tokens Array of 3 token addresses along the triangular loop
     * @param amountsIn Array of input amounts to evaluate
     * @return amountsOut Final token[0] output amount for each input amount
     * @return bestAmountIn Optimal input amount maximizing gross profit
     * @return bestAmountOut Output amount corresponding to bestAmountIn
     * @return bestGrossProfit Maximum gross profit achieved (bestAmountOut - bestAmountIn)
     */
    function quoteTriangular(
        address[3] calldata pools,
        bytes[3] calldata poolKeys,
        address[3] calldata tokens,
        uint256[] calldata amountsIn
    ) external returns (
        uint256[] memory amountsOut,
        uint256 bestAmountIn,
        uint256 bestAmountOut,
        int256 bestGrossProfit
    ) {
        require(amountsIn.length > 0, "EMPTY_AMOUNTS");
        amountsOut = new uint256[](amountsIn.length);
        bestGrossProfit = -999999999999999999;
        LegQuoteState memory state;

        for (uint256 i = 0; i < amountsIn.length; i++) {
            uint256 amt = amountsIn[i];
            (uint256 out0, ) = _quoteSingleHop(pools[0], poolKeys[0], tokens[0], amt, 0, state);
            if (out0 == 0) continue;

            (uint256 out1, ) = _quoteSingleHop(pools[1], poolKeys[1], tokens[1], out0, 1, state);
            if (out1 == 0) continue;

            (uint256 out2, ) = _quoteSingleHop(pools[2], poolKeys[2], tokens[2], out1, 2, state);
            if (out2 == 0) continue;

            amountsOut[i] = out2;
            int256 gp = int256(out2) - int256(amt);
            if (!state.hasValid || gp > bestGrossProfit) {
                bestGrossProfit = gp;
                bestAmountIn = amt;
                bestAmountOut = out2;
                state.hasValid = true;
            }
        }

        if (!state.hasValid) {
            if (state.hasFailedLeg) {
                revert LegQuoteFailed(state.lastLeg, state.lastPool, state.lastReason);
            } else if (state.hasZeroLeg) {
                revert ZeroLegOutput(state.lastLeg, state.lastPool);
            } else {
                revert NoValidQuotes();
            }
        }
    }
}
