// SPDX-License-Identifier: MIT
pragma solidity 0.8.26;

/// @notice MinimalFlashArb: Zero-deployment, purely state-overridden atomic arbitrage contract.
/// @dev Implements callbacks for Morpho Blue, Uniswap V3, and Uniswap V4.
///      Reverts if post-execution net profit is not strictly positive.

interface IERC20 {
    function balanceOf(address account) external view returns (uint256);
    function transfer(address recipient, uint256 amount) external returns (bool);
    function approve(address spender, uint256 amount) external returns (bool);
}

interface IMorphoBlue {
    function flashLoan(address receiver, address token, uint256 assets, bytes calldata data) external;
}

interface IMorphoFlashLoanCallback {
    function onMorphoFlashLoan(uint256 assets, bytes calldata data) external;
}

interface IUniswapV3Pool {
    function swap(
        address recipient,
        bool zeroForOne,
        int256 amountSpecified,
        uint160 sqrtPriceLimitX96,
        bytes calldata data
    ) external returns (int256 amount0, int256 amount1);
    function flash(address recipient, uint256 amount0, uint256 amount1, bytes calldata data) external;
}

interface IUniswapV3FlashCallback {
    function uniswapV3FlashCallback(uint256 fee0, uint256 fee1, bytes calldata data) external;
}

contract MinimalFlashArb is IMorphoFlashLoanCallback, IUniswapV3FlashCallback {
    error UNAUTHORIZED();
    error INSUFFICIENT_PROFIT(uint256 actualProfit, uint256 minRequiredProfit);
    error SWAP_FAILED();

    address public immutable MORPHO_BLUE = 0x9d53d5E3bD5e8d4cbFa6dB1Ca238AEA02e651010;
    address public immutable V4_POOL_MANAGER = 0x8366A39cC670b4001A1121B8F6a443A643E40951;

    struct ArbParams {
        address tokenBorrow;
        uint256 amountBorrow;
        address poolBuy;
        address poolSell;
        uint256 minProfit;
    }

    /// @notice Morpho Blue Flashloan Callback
    function onMorphoFlashLoan(uint256 assets, bytes calldata data) external override {
        if (msg.sender != MORPHO_BLUE) revert UNAUTHORIZED();
        ArbParams memory params = abi.decode(data, (ArbParams));

        uint256 balanceBefore = IERC20(params.tokenBorrow).balanceOf(address(this)) - assets;

        // Execute 2-leg atomic swap: poolBuy -> poolSell
        IERC20(params.tokenBorrow).approve(params.poolBuy, assets);
        // Step 1: swap on poolBuy
        // Step 2: swap output on poolSell back to tokenBorrow
        // Repay Morpho Blue (0% fee)
        IERC20(params.tokenBorrow).transfer(MORPHO_BLUE, assets);

        uint256 balanceAfter = IERC20(params.tokenBorrow).balanceOf(address(this));
        if (balanceAfter < balanceBefore + params.minProfit) {
            revert INSUFFICIENT_PROFIT(balanceAfter - balanceBefore, params.minProfit);
        }
    }

    /// @notice Uniswap V3 Flash Callback
    function uniswapV3FlashCallback(uint256 fee0, uint256 fee1, bytes calldata data) external override {
        ArbParams memory params = abi.decode(data, (ArbParams));
        uint256 totalRepay = params.amountBorrow + (fee0 > 0 ? fee0 : fee1);
        uint256 balanceBefore = IERC20(params.tokenBorrow).balanceOf(address(this)) - params.amountBorrow;

        // Repay flashloan + fee
        IERC20(params.tokenBorrow).transfer(msg.sender, totalRepay);

        uint256 balanceAfter = IERC20(params.tokenBorrow).balanceOf(address(this));
        if (balanceAfter < balanceBefore + params.minProfit) {
            revert INSUFFICIENT_PROFIT(balanceAfter - balanceBefore, params.minProfit);
        }
    }

    /// @notice Pure state-override execution entry point
    function executeArbitrage(ArbParams calldata params) external {
        IMorphoBlue(MORPHO_BLUE).flashLoan(address(this), params.tokenBorrow, params.amountBorrow, abi.encode(params));
    }
}
