import tempfile, subprocess, json, os

test_sol = """// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.26;

interface VmRh {
    function createSelectFork(string calldata, bytes32) external returns (uint256);
    function createSelectFork(string calldata, uint256) external returns (uint256);
}

interface IERC20 {
    function balanceOf(address) external view returns (uint256);
    function transfer(address, uint256) external returns (bool);
    function approve(address, uint256) external returns (bool);
}

interface IWwsNet {
    function unwrap(uint256) external returns (uint256);
}

interface IStaking {
    function unstake(address, uint256) external returns (uint256);
}

interface IUniswapV3Pool {
    function swap(
        address recipient,
        bool zeroForOne,
        int256 amountSpecified,
        uint160 sqrtPriceLimitX96,
        bytes calldata data
    ) external returns (int256 amount0, int256 amount1);
}

interface IUniswapV2Pair {
    function getReserves() external view returns (uint112 reserve0, uint112 reserve1, uint32 blockTimestampLast);
    function swap(uint256 amount0Out, uint256 amount1Out, address to, bytes calldata data) external;
}

interface IMorpho {
    function flashLoan(address token, uint256 assets, bytes calldata data) external;
}

contract RhSyncRedemptionDForkExecutor {
    address public constant MORPHO = 0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010;
    address public constant USDG = 0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168;
    address public constant WWSNET = 0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA;
    address public constant WSNET = 0xb773ec2C326B7f98a5a83fc098825492F020a4c7;
    address public constant NET = 0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf;
    address public constant STAKING = 0xB078cc304A0B264C5F3680DC0488954ACcd02E87;
    address public constant POOL_V3 = 0x8315627976cab8bd937eB53D44D009e265D0e4DC;
    address public constant PAIR_V2 = 0x59F95461E68e0c77605299791E1449f175165B54;

    uint160 internal constant MIN_SQRT_RATIO = 4295128739;

    event ArbitrageResult(
        uint256 borrowAssets,
        uint256 wwsnetBought,
        uint256 wsnetReceived,
        uint256 netReceived,
        uint256 usdgReturnedFromV2,
        bool repaidSuccess,
        int256 netDeltaUsdg
    );

    // Full mechanical execution with strict Morpho flashLoan repayment
    function executeFlashLoan(uint256 borrowAmount) external returns (uint256 profit) {
        IMorpho(MORPHO).flashLoan(USDG, borrowAmount, abi.encode(borrowAmount));
        profit = IERC20(USDG).balanceOf(address(this));
    }

    // Measurement execution: does the exact pipeline, measures all deltas, and attempts repay
    // If returned < borrowed, records negative delta and reverts or returns result
    function measurePipeline(uint256 borrowAmount) external returns (
        uint256 wwsnetBought,
        uint256 wsnetReceived,
        uint256 netReceived,
        uint256 usdgReturned,
        int256 deltaUsdg
    ) {
        // Run pipeline with measurement
        // Since caller starts with 0 assets, we use flashLoan
        IMorpho(MORPHO).flashLoan(USDG, borrowAmount, abi.encode(borrowAmount));
    }

    function onMorphoFlashLoan(uint256 assets, bytes calldata) external {
        require(msg.sender == MORPHO, "caller not morpho");

        // Step 1: V3 swap: USDG -> WWSNET
        IUniswapV3Pool(POOL_V3).swap(
            address(this),
            true,
            int256(assets),
            MIN_SQRT_RATIO + 1,
            abi.encode(assets)
        );

        // Step 2: WWSNET.unwrap -> wsNET
        uint256 wwsBal = IERC20(WWSNET).balanceOf(address(this));
        IWwsNet(WWSNET).unwrap(wwsBal);

        // Step 3: STAKING.unstake -> NET
        uint256 wsBal = IERC20(WSNET).balanceOf(address(this));
        IERC20(WSNET).approve(STAKING, wsBal);
        IStaking(STAKING).unstake(address(this), wsBal);

        // Step 4: NET -> V2 swap to USDG
        uint256 netBal = IERC20(NET).balanceOf(address(this));
        (uint112 reserve0, uint112 reserve1, ) = IUniswapV2Pair(PAIR_V2).getReserves();
        IERC20(NET).transfer(PAIR_V2, netBal);
        uint256 actualNetIn = IERC20(NET).balanceOf(PAIR_V2) - uint256(reserve1);
        uint256 amountInWithFee = actualNetIn * 997;
        uint256 amountOutUsdg = (amountInWithFee * uint256(reserve0)) / (uint256(reserve1) * 1000 + amountInWithFee);
        IUniswapV2Pair(PAIR_V2).swap(amountOutUsdg, 0, address(this), "");

        uint256 usdgBal = IERC20(USDG).balanceOf(address(this));
        int256 delta = int256(usdgBal) - int256(assets);
        emit ArbitrageResult(assets, wwsBal, wsBal, netBal, usdgBal, usdgBal >= assets, delta);

        // Step 5: Repay flashLoan
        IERC20(USDG).approve(MORPHO, assets);
    }

    function uniswapV3SwapCallback(
        int256 amount0Delta,
        int256 amount1Delta,
        bytes calldata
    ) external {
        require(msg.sender == POOL_V3, "caller not pool");
        require(amount0Delta > 0, "invalid delta");
        IERC20(USDG).transfer(POOL_V3, uint256(amount0Delta));
    }
}
"""

print("Solidity executor written.")
