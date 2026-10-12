// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "../contracts/MorphoLiquidator.sol";

interface VmFork {
    function envOr(string calldata name, string calldata defaultValue) external returns (string memory);
    function createSelectFork(string calldata rpcUrl, uint256 blockNumber) external returns (uint256);
    function skip(bool skipTest) external;
}

interface IMorphoMarketLookup {
    function idToMarketParams(bytes32 id) external view returns (MarketParams memory);
}

interface IUniFactoryFork {
    function getPool(address tokenA, address tokenB, uint24 fee) external view returns (address pool);
}

interface IUniLiquidityFork {
    function liquidity() external view returns (uint128);
}

contract MorphoLiquidatorForkTest {
    VmFork private constant vm = VmFork(address(uint160(uint256(keccak256("hevm cheat code")))));
    address private constant MORPHO = 0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb;
    address private constant WETH = 0x4200000000000000000000000000000000000006;
    address private constant UNISWAP_V3_FACTORY = 0x33128a8fC17869897dcE68Ed026d694621f6FDfD;
    bytes32 private constant XRP_USDC_MARKET = 0xd4a903dc6d949519060c7707f9604fdc9772c046e05c2e3a8fce0bd7196e4109;
    bytes32 private constant BTC_WETH_MARKET = 0x5dffffc7d75dc5abfa8dbe6fad9cbdadf6680cbe1428bafe661497520c84a94c;
    address private constant IDX128_BORROWER = 0x9A2485f7D51e658c910d04ebB3E40F2135e5bcf4;
    address private constant IDX824_BORROWER = 0x4491E562aFc290572ca4D99Ff66eC08D10Afd062;
    address private constant IDX94_BORROWER = 0x1a1e7a3B925476A3D81FdDaA113DCeB94257E88a;
    address private constant IDX128_POOL_1 = 0xB90fe999Be6869AF0aFC557DCCfBE169EA3403D6;
    address private constant IDX128_POOL_2 = 0x6c561B446416E1A00E8E93E221854d6eA4171372;
    address private constant IDX824_POOL_2 = 0x3FE04A59Ebd38cF06080a6F60a98D124eb59392A;
    event EarlyRevertGasMeasured(uint256 gasUsed);

    function testForkIdx128B0Minus1HealthyRevertsUnder100kGas() public {
        if (!_openFork(50_293_052)) return;
        MarketParams memory mp = IMorphoMarketLookup(MORPHO).idToMarketParams(XRP_USDC_MARKET);
        Route memory route = _twoHopRoute(mp.collateralToken, WETH, mp.loanToken,
            IDX128_POOL_1, IDX128_POOL_2);
        MorphoLiquidator liquidator = new MorphoLiquidator(address(this), MORPHO);
        bytes memory payload = abi.encodeCall(MorphoLiquidator.liquidate,
            (mp, IDX128_BORROWER, 41_243_783_207, route, 4_480e6));

        uint256 gasBefore = gasleft();
        (bool ok, bytes memory result) = address(liquidator).call(payload);
        uint256 gasUsed = gasBefore - gasleft();
        emit EarlyRevertGasMeasured(gasUsed);

        require(!ok, "healthy idx128 borrower must not liquidate");
        require(result.length >= 4 && bytes4(result) == MorphoLiquidator.NotLiquidatable.selector,
            "expected NotLiquidatable revert");
        require(gasUsed < 100_000, "healthy-position revert exceeded 100k gas");
    }

    function testForkIdx128LiquidationProfit() public {
        if (!_openFork(50_293_053)) return;
        MarketParams memory mp = IMorphoMarketLookup(MORPHO).idToMarketParams(XRP_USDC_MARKET);
        Route memory route = _twoHopRoute(mp.collateralToken, WETH, mp.loanToken,
            IDX128_POOL_1, IDX128_POOL_2);
        MorphoLiquidator liquidator = new MorphoLiquidator(address(this), MORPHO);
        liquidator.liquidate(mp, IDX128_BORROWER, 41_243_783_207, route, 4_480e6);
        uint256 profit = IERC20Minimal(mp.loanToken).balanceOf(address(liquidator));
        require(profit >= 4_480e6 && profit <= 8_320e6, "idx128 profit outside 6.4k +/-30%");
    }

    function testForkIdx824UnprofitableCaseReverts() public {
        if (!_openFork(51_357_174)) return;
        MarketParams memory mp = IMorphoMarketLookup(MORPHO).idToMarketParams(XRP_USDC_MARKET);
        Route memory route = _twoHopRoute(mp.collateralToken, WETH, mp.loanToken,
            IDX128_POOL_1, IDX824_POOL_2);
        MorphoLiquidator liquidator = new MorphoLiquidator(address(this), MORPHO);
        (bool ok,) = address(liquidator).call(abi.encodeCall(MorphoLiquidator.liquidate,
            (mp, IDX824_BORROWER, 23_828_280_115, route, 1e30)));
        require(!ok, "idx824 should fail the minProfit guard");
    }

    function testForkIdx94CbBtcWethLiquidation() public {
        if (!_openFork(50_191_666)) return;
        MarketParams memory mp = IMorphoMarketLookup(MORPHO).idToMarketParams(BTC_WETH_MARKET);
        address pool = _findMostLiquidPool(mp.collateralToken, WETH);
        Route memory route;
        route.hops = new RouteHop[](1);
        route.hops[0] = _hop(pool, mp.collateralToken);
        MorphoLiquidator liquidator = new MorphoLiquidator(address(this), MORPHO);
        // WETH loan token: ceil($5 / $3,000 per ETH) in 18-decimal base units.
        liquidator.liquidate(mp, IDX94_BORROWER, 6_027_321, route, 1_666_666_666_666_667);
        require(IERC20Minimal(mp.loanToken).balanceOf(address(liquidator)) > 0,
            "idx94 produced no loan-token proceeds");
    }

    function _openFork(uint256 blockNumber) private returns (bool) {
        string memory url = vm.envOr("BASE_FORK_URL", "");
        if (bytes(url).length == 0) {
            vm.skip(true);
            return false;
        }
        vm.createSelectFork(url, blockNumber);
        return true;
    }

    function _twoHopRoute(address collateral, address middle, address loan, address firstPool,
        address secondPool) private view returns (Route memory route) {
        route.hops = new RouteHop[](2);
        route.hops[0] = _hop(firstPool, collateral);
        route.hops[1] = _hop(secondPool, middle);
        require(route.hops[0].zeroForOne ? _token1(firstPool) == middle : _token0(firstPool) == middle,
            "first pool is not collateral/WETH");
        require(route.hops[1].zeroForOne ? _token1(secondPool) == loan : _token0(secondPool) == loan,
            "second pool is not WETH/loan");
    }

    function _hop(address pool, address inputToken) private view returns (RouteHop memory hop) {
        address token0 = _token0(pool);
        address token1 = _token1(pool);
        require(inputToken == token0 || inputToken == token1, "input token absent from pool");
        hop = RouteHop(0, pool, inputToken == token0, 1);
    }

    function _findMostLiquidPool(address tokenA, address tokenB) private view returns (address best) {
        uint24[4] memory feeTiers = [uint24(100), uint24(500), uint24(3_000), uint24(10_000)];
        uint128 bestLiquidity;
        for (uint256 i; i < feeTiers.length; ++i) {
            address pool = IUniFactoryFork(UNISWAP_V3_FACTORY).getPool(tokenA, tokenB, feeTiers[i]);
            if (pool == address(0)) continue;
            uint128 liquidity = IUniLiquidityFork(pool).liquidity();
            if (liquidity > bestLiquidity) {
                bestLiquidity = liquidity;
                best = pool;
            }
        }
        require(best != address(0), "no cbBTC/WETH UniV3 pool found at configured fee tiers");
    }

    function _token0(address pool) private view returns (address) {
        return IUniV3PoolMinimal(pool).token0();
    }

    function _token1(address pool) private view returns (address) {
        return IUniV3PoolMinimal(pool).token1();
    }
}
