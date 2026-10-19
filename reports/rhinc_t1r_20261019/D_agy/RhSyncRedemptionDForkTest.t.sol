// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.26;

interface VmRh {
    function chainId(uint256) external;
    function expectRevert() external;
    function createSelectFork(string calldata, bytes32) external returns (uint256);
    function createSelectFork(string calldata, uint256) external returns (uint256);
}

interface IERC20D {
    function balanceOf(address) external view returns (uint256);
    function transfer(address, uint256) external returns (bool);
    function approve(address, uint256) external returns (bool);
}

interface IWwsNetD {
    function unwrap(uint256) external returns (uint256);
}

interface IStakingD {
    function unstake(address, uint256) external returns (uint256);
    function net() external view returns (address);
    function sNet() external view returns (address);
}

interface IUniswapV3PoolD {
    function swap(
        address recipient,
        bool zeroForOne,
        int256 amountSpecified,
        uint160 sqrtPriceLimitX96,
        bytes calldata data
    ) external returns (int256 amount0, int256 amount1);
    function slot0() external view returns (uint160, int24, uint16, uint16, uint16, uint8, bool);
    function liquidity() external view returns (uint128);
}

interface IUniswapV2PairD {
    function getReserves() external view returns (uint112 reserve0, uint112 reserve1, uint32 blockTimestampLast);
    function swap(uint256 amount0Out, uint256 amount1Out, address to, bytes calldata data) external;
}

interface IMorphoD {
    function flashLoan(address token, uint256 assets, bytes calldata data) external;
}

/// @notice Test-only execution contract for mechanical closure testing.
/// Starts with 0 asset balance, takes 0-fee flashLoan from Morpho Blue,
/// executes V3 buy -> unwrap -> unstake -> V2 sell -> repay flashLoan.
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

    uint256 public wwsnetBought;
    uint256 public wsnetReceived;
    uint256 public netReceived;
    uint256 public usdgReturnedFromV2;
    int256 public netBalanceDeltaUsdg;

    function execute(uint256 borrowAmount) external returns (uint256 profit) {
        // Assert zero initial token balances
        require(IERC20D(USDG).balanceOf(address(this)) == 0, "Initial USDG not zero");
        require(IERC20D(WWSNET).balanceOf(address(this)) == 0, "Initial WWSNET not zero");
        require(IERC20D(WSNET).balanceOf(address(this)) == 0, "Initial WSNET not zero");
        require(IERC20D(NET).balanceOf(address(this)) == 0, "Initial NET not zero");

        // Borrow flashLoan from Morpho
        IMorphoD(MORPHO).flashLoan(USDG, borrowAmount, abi.encode(borrowAmount));

        // After flashLoan completes, return remaining USDG profit
        profit = IERC20D(USDG).balanceOf(address(this));
    }

    function onMorphoFlashLoan(uint256 assets, bytes calldata) external {
        require(msg.sender == MORPHO, "Unauthorized: caller not Morpho");

        // Step 1: V3 Pool swap to buy WWSNET
        // token0 is USDG, token1 is WWSNET -> zeroForOne = true
        IUniswapV3PoolD(POOL_V3).swap(
            address(this),
            true,
            int256(assets),
            MIN_SQRT_RATIO + 1,
            abi.encode(assets)
        );

        // Step 2: unwrap WWSNET -> wsNET
        uint256 wwsBal = IERC20D(WWSNET).balanceOf(address(this));
        require(wwsBal > 0, "No WWSNET received from V3");
        wwsnetBought = wwsBal;
        IWwsNetD(WWSNET).unwrap(wwsBal);

        // Step 3: unstake wsNET -> NET
        uint256 wsBal = IERC20D(WSNET).balanceOf(address(this));
        require(wsBal > 0, "No WSNET received from unwrap");
        wsnetReceived = wsBal;
        IERC20D(WSNET).approve(STAKING, wsBal);
        IStakingD(STAKING).unstake(address(this), wsBal);

        // Step 4: transfer NET into V2 Pair and swap back to USDG
        uint256 netBal = IERC20D(NET).balanceOf(address(this));
        require(netBal > 0, "No NET received from unstake");
        netReceived = netBal;

        (uint112 reserve0, uint112 reserve1, ) = IUniswapV2PairD(PAIR_V2).getReserves();
        IERC20D(NET).transfer(PAIR_V2, netBal);
        uint256 actualNetIn = IERC20D(NET).balanceOf(PAIR_V2) - uint256(reserve1);
        require(actualNetIn > 0, "NET transfer delivery failed");

        uint256 amountInWithFee = actualNetIn * 997;
        uint256 amountOutUsdg = (amountInWithFee * uint256(reserve0)) / (uint256(reserve1) * 1000 + amountInWithFee);
        require(amountOutUsdg > 0, "Zero V2 output amount");
        IUniswapV2PairD(PAIR_V2).swap(amountOutUsdg, 0, address(this), "");

        uint256 usdgBal = IERC20D(USDG).balanceOf(address(this));
        usdgReturnedFromV2 = usdgBal;
        netBalanceDeltaUsdg = int256(usdgBal) - int256(assets);

        // Step 5: Repay flashLoan to Morpho
        // Morpho pulls `assets` via transferFrom(address(this), Morpho, assets).
        // If usdgBal < assets, transferFrom reverts with balance deficiency.
        IERC20D(USDG).approve(MORPHO, assets);
    }

    function uniswapV3SwapCallback(
        int256 amount0Delta,
        int256,
        bytes calldata
    ) external {
        require(msg.sender == POOL_V3, "Unauthorized: caller not V3 Pool");
        require(amount0Delta > 0, "Invalid amount0Delta payment request");
        IERC20D(USDG).transfer(POOL_V3, uint256(amount0Delta));
    }
}

contract RhSyncRedemptionDForkTest {
    VmRh internal constant vm = VmRh(address(uint160(uint256(keccak256("hevm cheat code")))));

    string public constant RPC_URL = "http://192.168.3.111:8547";
    uint256 public constant FREEZE_BLOCK = 92414432;
    bytes32 public constant DUMP_NEXT_TOUCH_TX = 0xdb7e4393d6579711a0af929ecde8dc1b08cd177522a58e019e70743c620e6403;

    address public constant WWSNET = 0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA;
    address public constant WSNET = 0xb773ec2C326B7f98a5a83fc098825492F020a4c7;
    address public constant NET = 0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf;
    address public constant STAKING = 0xB078cc304A0B264C5F3680DC0488954ACcd02E87;

    function setUp() public {
        vm.chainId(4663);
    }

    /// @notice Baseline Check: WWSNET is NOT ERC-4626
    function test_wwsnetIsNotErc4626() public {
        vm.createSelectFork(RPC_URL, FREEZE_BLOCK);
        (bool s1, ) = WWSNET.staticcall(abi.encodeWithSignature("asset()"));
        require(!s1, "asset() must revert");

        (bool s2, ) = WWSNET.staticcall(abi.encodeWithSignature("convertToAssets(uint256)", 1e18));
        require(!s2, "convertToAssets() must revert");

        (bool s3, ) = WSNET.staticcall(abi.encodeWithSignature("asset()"));
        require(!s3, "WSNET asset() must revert");
    }

    /// @notice Baseline Check: OlympusDAO Staking architecture identities
    function test_stakingArchitectureIdentities() public {
        vm.createSelectFork(RPC_URL, FREEZE_BLOCK);
        require(IStakingD(STAKING).net() == NET, "STAKING.net mismatch");
        require(IStakingD(STAKING).sNet() == WSNET, "STAKING.sNet mismatch");
    }

    // ==========================================
    // State (a): Freeze Block 92414432
    // Expected: All tiers fail to repay flashLoan and revert
    // ==========================================

    function test_fork_freezeBlock_1000_reverts() public {
        vm.createSelectFork(RPC_URL, FREEZE_BLOCK);
        RhSyncRedemptionDForkExecutor executor = new RhSyncRedemptionDForkExecutor();
        vm.expectRevert();
        executor.execute(1000 * 1e6);
    }

    function test_fork_freezeBlock_2000_reverts() public {
        vm.createSelectFork(RPC_URL, FREEZE_BLOCK);
        RhSyncRedemptionDForkExecutor executor = new RhSyncRedemptionDForkExecutor();
        vm.expectRevert();
        executor.execute(2000 * 1e6);
    }

    function test_fork_freezeBlock_4000_reverts() public {
        vm.createSelectFork(RPC_URL, FREEZE_BLOCK);
        RhSyncRedemptionDForkExecutor executor = new RhSyncRedemptionDForkExecutor();
        vm.expectRevert();
        executor.execute(4000 * 1e6);
    }

    // ==========================================
    // State (b): Block 89101399 After Dump Tx, Before Next Touch Tx (0xdb7e4393...)
    // Expected: All tiers suffer steep slippage, fail to repay flashLoan and revert
    // ==========================================

    function test_fork_historicalDump_1000_reverts() public {
        vm.createSelectFork(RPC_URL, DUMP_NEXT_TOUCH_TX);
        RhSyncRedemptionDForkExecutor executor = new RhSyncRedemptionDForkExecutor();
        vm.expectRevert();
        executor.execute(1000 * 1e6);
    }

    function test_fork_historicalDump_2000_reverts() public {
        vm.createSelectFork(RPC_URL, DUMP_NEXT_TOUCH_TX);
        RhSyncRedemptionDForkExecutor executor = new RhSyncRedemptionDForkExecutor();
        vm.expectRevert();
        executor.execute(2000 * 1e6);
    }

    function test_fork_historicalDump_4000_reverts() public {
        vm.createSelectFork(RPC_URL, DUMP_NEXT_TOUCH_TX);
        RhSyncRedemptionDForkExecutor executor = new RhSyncRedemptionDForkExecutor();
        vm.expectRevert();
        executor.execute(4000 * 1e6);
    }
}
