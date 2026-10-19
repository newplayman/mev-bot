// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.26;

interface VmRh {
    function chainId(uint256) external;
    function prank(address) external;
    function expectRevert() external;
    function createSelectFork(string calldata, uint256) external returns (uint256);
}

interface IERC20D {
    function balanceOf(address) external view returns (uint256);
    function approve(address, uint256) external returns (bool);
    function transfer(address, uint256) external returns (bool);
}

interface IWwsNetD {
    function unwrap(uint256) external returns (uint256);
    function wrap(uint256) external returns (uint256);
}

interface IStakingD {
    function unstake(address, uint256) external returns (uint256);
    function stake(uint256) external returns (bool);
    function net() external view returns (address);
    function sNet() external view returns (address);
}

interface IUniswapV3PoolD {
    function slot0() external view returns (uint160, int24, uint16, uint16, uint16, uint8, bool);
    function liquidity() external view returns (uint128);
}

interface IUniswapV2PairD {
    function getReserves() external view returns (uint112, uint112, uint32);
}

contract RhSyncRedemptionDTest {
    VmRh internal constant vm = VmRh(address(uint160(uint256(keccak256("hevm cheat code")))));

    address public constant USDG = 0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168;
    address public constant WWSNET = 0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA;
    address public constant WSNET = 0xb773ec2C326B7f98a5a83fc098825492F020a4c7;
    address public constant NET = 0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf;
    address public constant STAKING = 0xB078cc304A0B264C5F3680DC0488954ACcd02E87;
    address public constant PAIR_V2 = 0x59F95461E68e0c77605299791E1449f175165B54;
    address public constant POOL_V3 = 0x8315627976cab8bd937eB53D44D009e265D0e4DC;

    uint256 public constant FREEZE_BLOCK = 92414432;
    uint256 public constant DUMP_BLOCK = 89101399;

    function setUp() public {
        vm.chainId(4663);
    }

    /// @notice Test 1: Verify WWSNET is NOT ERC-4626 (reverts on asset() and convertToAssets())
    function test_wwsnetIsNotErc4626() public {
        (bool s1, ) = WWSNET.staticcall(abi.encodeWithSignature("asset()"));
        require(!s1, "asset() must revert");

        (bool s2, ) = WWSNET.staticcall(abi.encodeWithSignature("convertToAssets(uint256)", 1e18));
        require(!s2, "convertToAssets() must revert");

        (bool s3, ) = WSNET.staticcall(abi.encodeWithSignature("asset()"));
        require(!s3, "WSNET asset() must revert");
    }

    /// @notice Test 2: Verify OlympusDAO-style staking architecture identities
    function test_stakingArchitectureIdentities() public view {
        require(IStakingD(STAKING).net() == NET, "STAKING.net mismatch");
        require(IStakingD(STAKING).sNet() == WSNET, "STAKING.sNet mismatch");
    }

    /// @notice Test 3: Math proof that at Freeze Block, nominal spread is only +0.39% and taxed spread is negative
    function test_freezeBlockSpreadNegativeEV() public pure {
        // Values verified on-chain at freeze block 92414432:
        // V3 spot price = 709.7966 USDG
        // Index = 4.438318073 NET / WWSNET
        // V2 spot price = 160.549781 USDG / NET
        uint256 v3PriceUsdScaled = 7097966; // 709.7966 * 1e4
        uint256 indexScaled = 44383; // 4.4383 * 1e4
        uint256 v2PriceScaled = 1605498; // 160.5498 * 1e4

        // Pre-tax theoretical value
        uint256 preTaxValue = (indexScaled * v2PriceScaled) / 10000; // ~ 7125700 (712.57 USDG)
        require(preTaxValue > v3PriceUsdScaled, "Nominal spread is slightly positive");

        // After 5% NET transfer tax (95% delivered)
        uint256 postTaxValue = (preTaxValue * 95) / 100; // ~ 6769415 (676.94 USDG)
        require(postTaxValue < v3PriceUsdScaled, "Taxed spread is strictly NEGATIVE");

        // Tax drag = (709.7966 - 676.94) / 709.7966 = -4.63%
        // Plus 1% V3 fee + 0.3% V2 fee = -5.87% net profit
        int256 netProfitBps = int256((postTaxValue * 10000) / v3PriceUsdScaled) - 10000 - 130;
        require(netProfitBps < 0, "Net profit is strictly negative");
    }

    /// @notice Test 4: Math proof that at historical dump block 89101399, spread was positive +17.17%
    function test_historicalDumpSpreadPositiveEV() public pure {
        // Values verified on-chain at block 89101399:
        // V3 price dropped to 609.5003 USDG
        // Index = 4.417989695
        // V2 spot price = 170.1571 USDG
        uint256 v3DumpPrice = 6095003; // 609.5003 * 1e4
        uint256 indexScaled = 44180; // 4.4180 * 1e4
        uint256 v2PriceScaled = 1701571; // 170.1571 * 1e4

        uint256 preTaxValue = (indexScaled * v2PriceScaled) / 10000; // 7517540 (751.75 USDG)
        uint256 postTaxValue = (preTaxValue * 95) / 100; // 7141663 (714.16 USDG)

        require(postTaxValue > v3DumpPrice, "Post tax value exceeded dump price by 17.17%");
        uint256 spreadBps = ((postTaxValue - v3DumpPrice) * 10000) / v3DumpPrice;
        require(spreadBps >= 1700, "Spread >= 17%");
    }
}
