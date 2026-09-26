// SPDX-License-Identifier: MIT
pragma solidity 0.8.26;

/// @notice READ-ONLY SIMULATION HARNESS ONLY. Never deployed for real -- injected exclusively via
///         eth_call state override (code + storage stateDiff) as part of R16-EXEC0 F1 verification
///         (EXECREVIEW_R16.md finding F1/High). Simulates a V3-style pool that, in its own `swap()`
///         callback, demands an arbitrary/excessive payment or demands payment on the "wrong" side
///         of the trade -- exactly the behavior an owner-misconfigured or malicious pool address
///         could exhibit against the PRE-fix ArbExecutorV1, which trusted the pool's own delta and
///         its own self-reported token0()/token1() during the callback with no cap tied to the
///         amount actually authorized for the leg.
/// @dev Storage layout (all set via state-override stateDiff, never a constructor):
///        slot 0 = token0 (address)
///        slot 1 = token1 (address)
///        slot 2 = fakeAmount0Delta (int256)
///        slot 3 = fakeAmount1Delta (int256)
interface IFakeV3Callback {
    function uniswapV3SwapCallback(int256 amount0Delta, int256 amount1Delta, bytes calldata data) external;
}

contract MaliciousV3Pool {
    address public token0;
    address public token1;
    int256 public fakeAmount0Delta;
    int256 public fakeAmount1Delta;

    /// @notice Mimics IUniswapV3Pool.swap: ignores the caller's real trade intent and calls back
    ///         with whatever (fakeAmount0Delta, fakeAmount1Delta) storage was pre-set to via state
    ///         override, exactly as a malicious/misbehaving pool contract could.
    function swap(
        address /*recipient*/,
        bool /*zeroForOne*/,
        int256 /*amountSpecified*/,
        uint160 /*sqrtPriceLimitX96*/,
        bytes calldata data
    ) external returns (int256 amount0, int256 amount1) {
        IFakeV3Callback(msg.sender).uniswapV3SwapCallback(fakeAmount0Delta, fakeAmount1Delta, data);
        return (fakeAmount0Delta, fakeAmount1Delta);
    }
}
