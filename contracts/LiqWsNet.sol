// SPDX-License-Identifier: MIT
pragma solidity 0.8.26;

interface IWsNetOracle {
    function price() external view returns (uint256);
}

interface IMorphoWsNet {
    struct MarketParams {
        address loanToken;
        address collateralToken;
        address oracle;
        address irm;
        uint256 lltv;
    }

    struct Market {
        uint128 totalSupplyAssets;
        uint128 totalSupplyShares;
        uint128 totalBorrowAssets;
        uint128 totalBorrowShares;
        uint128 lastUpdate;
        uint128 fee;
    }

    struct Position {
        uint256 supplyShares;
        uint128 borrowShares;
        uint128 collateral;
    }

    function market(bytes32 id) external view returns (Market memory);
    function position(bytes32 id, address borrower) external view returns (Position memory);

    function liquidate(
        MarketParams calldata marketParams,
        address borrower,
        uint256 seizedAssets,
        uint256 repaidShares,
        bytes calldata data
    ) external returns (uint256 seizedAssetsOut, uint256 repaidAssets);
}

interface IAdaptiveCurveWsNet {
    function borrowRateView(IMorphoWsNet.MarketParams calldata marketParams, IMorphoWsNet.Market calldata market)
        external
        view
        returns (uint256);
}

interface IStakedNet {
    function unstake(address recipient, uint256 amount) external returns (uint256);
}

struct WsNetPoolKey {
    address currency0;
    address currency1;
    uint24 fee;
    int24 tickSpacing;
    address hooks;
}

struct WsNetSwapParams {
    bool zeroForOne;
    int256 amountSpecified;
    uint160 sqrtPriceLimitX96;
}

interface IWsNetPoolManager {
    function unlock(bytes calldata data) external returns (bytes memory);
    function swap(WsNetPoolKey memory key, WsNetSwapParams memory params, bytes calldata hookData)
        external
        returns (int256);
    function sync(address currency) external;
    function take(address currency, address to, uint256 amount) external;
    function settle() external payable returns (uint256 paid);
}

interface IWsNetV2Pair {
    function token0() external view returns (address);
    function token1() external view returns (address);
    function getReserves() external view returns (uint112 reserve0, uint112 reserve1, uint32 blockTimestampLast);
    function swap(uint256 amount0Out, uint256 amount1Out, address to, bytes calldata data) external;
}

interface IMorphoLiquidateCallback {
    function onMorphoLiquidate(uint256 repaidAssets, bytes calldata data) external;
}

interface IERC20WsNet {
    function balanceOf(address account) external view returns (uint256);
    function transfer(address to, uint256 amount) external returns (bool);
}

/// @title LiqWsNet
/// @notice Owner-controlled Morpho wsNET liquidator for the fixed Robinhood Chain route.
/// @dev Route calls are constrained to fixed protocol addresses and selectors. Offline
///      mocks exercise settlement; production fork replay remains a release gate.
contract LiqWsNet is IMorphoLiquidateCallback {
    error Unauthorized();
    error ReentrantCall();
    error UnsupportedMarket();
    error CallbackNotExpected();
    error TokenTransferFailed();
    error InvalidV4Delta();
    error InvalidV2PairState();
    error ProfitBelowFloor(uint256 actual, uint256 required);

    address public constant MORPHO = 0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010;
    address public constant USDG = 0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168;
    address public constant WSNET = 0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA;
    address public constant ORACLE = 0xCDE9599059f8Ae6D6B9F33A0aF7877827ec75F16;
    address public constant ADAPTIVE_CURVE_IRM = 0x2BD3d5965B26B51814AC95127B2b80dD6CcC0fa1;
    address public constant SNET = 0xb773ec2C326B7f98a5a83fc098825492F020a4c7;
    address public constant STAKING = 0xB078cc304A0B264C5F3680DC0488954ACcd02E87;
    address public constant NET = 0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf;
    address public constant V2_PAIR = 0x59F95461E68e0c77605299791E1449f175165B54;
    address public constant POOL_MANAGER = 0x8366a39CC670B4001A1121B8F6A443A643e40951;
    uint256 public constant LLTV = 625_000_000_000_000_000;
    bytes32 public constant WSNET_USDG_MARKET_ID =
        0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589;
    uint256 private constant MAX_BATCH = 32;
    uint256 private constant WAD = 1e18;
    uint256 private constant VIRTUAL_SHARES = 1e6;
    uint256 private constant VIRTUAL_ASSETS = 1;
    uint256 private constant ORACLE_PRICE_SCALE = 1e36;
    uint160 private constant MAX_SQRT_RATIO = 1461446703485210103287273052203988822378723970342 - 1;
    uint256 private constant V4_SPLIT_BPS = 6_200;
    uint256 private constant BPS = 10_000;
    uint256 private constant V2_FEE_NUMERATOR = 997;
    uint256 private constant V2_FEE_DENOMINATOR = 1000;

    address public owner;
    mapping(address => bool) public executors;
    uint256 public executorCount;
    uint256 private _entered = 1;
    bool private _callbackActive;
    bytes32 private _expectedCallbackHash;
    bool private _v4UnlockActive;
    bytes32 private _expectedV4DataHash;

    struct Request {
        IMorphoWsNet.MarketParams marketParams;
        address borrower;
        uint256 seizedAssets;
        uint256 repaidShares;
        uint256 minProfitUSDG;
    }

    event CandidateSkipped(address indexed borrower, bytes32 indexed reason);
    event CandidateAttempted(address indexed borrower, bool success, uint256 repaidAssets, uint256 seizedAssets);
    event Swept(address indexed token, uint256 amount);
    event ExecutorUpdated(address indexed executor, bool enabled);
    event OwnershipTransferred(address indexed previousOwner, address indexed newOwner);

    modifier onlyOwner() {
        if (msg.sender != owner) revert Unauthorized();
        _;
    }

    modifier onlyExecutor() {
        if (!executors[msg.sender]) revert Unauthorized();
        _;
    }

    modifier nonReentrant() {
        if (_entered != 1) revert ReentrantCall();
        _entered = 2;
        _;
        _entered = 1;
    }

    constructor(address initialOwner, address[] memory initialExecutors) {
        require(initialOwner != address(0), "zero owner");
        require(initialExecutors.length >= 1 && initialExecutors.length <= 3, "executor count");
        owner = initialOwner;
        for (uint256 i; i < initialExecutors.length; ++i) {
            address executor = initialExecutors[i];
            require(executor != address(0) && !executors[executor], "invalid executor");
            executors[executor] = true;
            ++executorCount;
            emit ExecutorUpdated(executor, true);
        }
        emit OwnershipTransferred(address(0), initialOwner);
    }

    function setExecutor(address executor, bool enabled) external onlyOwner {
        require(executor != address(0), "zero executor");
        if (executors[executor] == enabled) return;
        executors[executor] = enabled;
        if (enabled) ++executorCount;
        else --executorCount;
        emit ExecutorUpdated(executor, enabled);
    }

    function transferOwnership(address newOwner) external onlyOwner {
        require(newOwner != address(0), "zero owner");
        address previousOwner = owner;
        owner = newOwner;
        emit OwnershipTransferred(previousOwner, newOwner);
    }

    /// @notice Process independently isolated liquidation candidates.
    /// @dev An oracle revert, healthy position, malformed market, or Morpho revert only
    ///      skips that candidate. A callback settlement failure reverts that candidate.
    function liquidate(Request[] calldata requests) external onlyExecutor nonReentrant {
        if (requests.length > MAX_BATCH) revert UnsupportedMarket();

        for (uint256 i; i < requests.length; ++i) {
            Request calldata request = requests[i];
            if (
                !_isSupportedMarket(request.marketParams) || request.borrower == address(0)
                    || ((request.seizedAssets == 0) == (request.repaidShares == 0))
            ) {
                emit CandidateSkipped(request.borrower, keccak256("UNSUPPORTED_MARKET"));
                continue;
            }

            uint256 currentPrice;
            try IWsNetOracle(ORACLE).price() returns (uint256 priceValue) {
                if (priceValue == 0) {
                    emit CandidateSkipped(request.borrower, keccak256("ZERO_ORACLE_PRICE"));
                    continue;
                }
                currentPrice = priceValue;
            } catch {
                emit CandidateSkipped(request.borrower, keccak256("ORACLE_REVERT"));
                continue;
            }

            (bool healthRead, bool healthy) = _health(request.marketParams, request.borrower, currentPrice);
            if (!healthRead) {
                emit CandidateSkipped(request.borrower, keccak256("HEALTH_CHECK_REVERT"));
                continue;
            }
            if (healthy) {
                emit CandidateSkipped(request.borrower, keccak256("HEALTHY"));
                continue;
            }

            bytes memory callbackData = abi.encode(
                request.minProfitUSDG,
                WSNET_USDG_MARKET_ID,
                IERC20WsNet(USDG).balanceOf(address(this)),
                IERC20WsNet(WSNET).balanceOf(address(this)),
                IERC20WsNet(NET).balanceOf(address(this))
            );
            _expectedCallbackHash = keccak256(callbackData);
            _callbackActive = true;
            try IMorphoWsNet(MORPHO).liquidate(
                request.marketParams,
                request.borrower,
                request.seizedAssets,
                request.repaidShares,
                callbackData
            ) returns (uint256 seizedAssetsOut, uint256 repaidAssets) {
                _callbackActive = false;
                _expectedCallbackHash = bytes32(0);
                emit CandidateAttempted(request.borrower, true, repaidAssets, seizedAssetsOut);
            } catch {
                _callbackActive = false;
                _expectedCallbackHash = bytes32(0);
                emit CandidateAttempted(request.borrower, false, 0, 0);
            }
        }
    }

    function _health(IMorphoWsNet.MarketParams calldata params, address borrower, uint256 price)
        private
        view
        returns (bool readOk, bool healthy)
    {
        IMorphoWsNet.Position memory positionData;
        IMorphoWsNet.Market memory marketData;
        try IMorphoWsNet(MORPHO).position(WSNET_USDG_MARKET_ID, borrower) returns (
            IMorphoWsNet.Position memory value
        ) {
            positionData = value;
        } catch {
            return (false, false);
        }
        try IMorphoWsNet(MORPHO).market(WSNET_USDG_MARKET_ID) returns (IMorphoWsNet.Market memory value) {
            marketData = value;
        } catch {
            return (false, false);
        }
        uint256 rate;
        try IAdaptiveCurveWsNet(ADAPTIVE_CURVE_IRM).borrowRateView(params, marketData) returns (uint256 value) {
            rate = value;
        } catch {
            return (false, false);
        }

        uint256 elapsed = block.timestamp > marketData.lastUpdate ? block.timestamp - marketData.lastUpdate : 0;
        uint256 compounded = _taylorCompounded(rate, elapsed);
        uint256 interest = _mulDivDown(marketData.totalBorrowAssets, compounded, WAD);
        uint256 borrowAssets = uint256(marketData.totalBorrowAssets) + interest;
        uint256 borrowShares = uint256(marketData.totalBorrowShares);

        uint256 borrowerDebt;
        if (positionData.borrowShares != 0) {
            borrowerDebt = _mulDivUp(
                positionData.borrowShares,
                borrowAssets + VIRTUAL_ASSETS,
                borrowShares + VIRTUAL_SHARES
            );
        }
        uint256 maxBorrow = _mulDivDown(_mulDivDown(positionData.collateral, price, ORACLE_PRICE_SCALE), params.lltv, WAD);
        return (true, borrowerDebt <= maxBorrow);
    }

    function _taylorCompounded(uint256 rate, uint256 elapsed) private pure returns (uint256) {
        uint256 firstTerm = rate * elapsed;
        uint256 secondTerm = _mulDivDown(firstTerm, firstTerm, 2 * WAD);
        uint256 thirdTerm = _mulDivDown(secondTerm, firstTerm, 3 * WAD);
        return firstTerm + secondTerm + thirdTerm;
    }

    function _mulDivUp(uint256 a, uint256 b, uint256 denominator) private pure returns (uint256 result) {
        result = _mulDivDown(a, b, denominator);
        if (mulmod(a, b, denominator) != 0) ++result;
    }

    function _mulDivDown(uint256 a, uint256 b, uint256 denominator) private pure returns (uint256 result) {
        unchecked {
            uint256 productLow;
            uint256 productHigh;
            assembly ("memory-safe") {
                let mm := mulmod(a, b, not(0))
                productLow := mul(a, b)
                productHigh := sub(sub(mm, productLow), lt(mm, productLow))
            }
            if (productHigh == 0) return productLow / denominator;
            require(denominator > productHigh, "mulDiv overflow");
            uint256 remainder;
            assembly ("memory-safe") {
                remainder := mulmod(a, b, denominator)
                productHigh := sub(productHigh, gt(remainder, productLow))
                productLow := sub(productLow, remainder)
            }
            uint256 twos = denominator & (~denominator + 1);
            assembly ("memory-safe") {
                denominator := div(denominator, twos)
                productLow := div(productLow, twos)
                twos := add(div(sub(0, twos), twos), 1)
            }
            productLow |= productHigh * twos;
            uint256 inverse = (3 * denominator) ^ 2;
            inverse *= 2 - denominator * inverse;
            inverse *= 2 - denominator * inverse;
            inverse *= 2 - denominator * inverse;
            inverse *= 2 - denominator * inverse;
            inverse *= 2 - denominator * inverse;
            inverse *= 2 - denominator * inverse;
            result = productLow * inverse;
        }
    }
    /// @notice Convert the seized collateral and repay Morpho atomically.
    function onMorphoLiquidate(uint256 repaidAssets, bytes calldata data) external override {
        if (msg.sender != MORPHO || !_callbackActive || keccak256(data) != _expectedCallbackHash) {
            revert CallbackNotExpected();
        }

        (uint256 minProfitUSDG, bytes32 marketId, uint256 usdgBefore, uint256 wsNetBefore, uint256 netBefore) =
            abi.decode(data, (uint256, bytes32, uint256, uint256, uint256));
        if (marketId != WSNET_USDG_MARKET_ID) revert UnsupportedMarket();

        uint256 wsNetSeized = IERC20WsNet(WSNET).balanceOf(address(this)) - wsNetBefore;
        if (wsNetSeized == 0) revert UnsupportedMarket();
        uint256 sNetBefore = IERC20WsNet(SNET).balanceOf(address(this));
        (bool unwrapOk, bytes memory unwrapResult) = WSNET.call(abi.encodeWithSelector(0xde0e9a3e, wsNetSeized));
        if (!unwrapOk || (unwrapResult.length != 0 && abi.decode(unwrapResult, (uint256)) == 0)) {
            revert UnsupportedMarket();
        }
        uint256 sNetAmount = IERC20WsNet(SNET).balanceOf(address(this)) - sNetBefore;
        if (sNetAmount == 0) revert UnsupportedMarket();

        _forceApprove(SNET, STAKING, sNetAmount);
        IStakedNet(STAKING).unstake(address(this), sNetAmount);
        uint256 netReceived = IERC20WsNet(NET).balanceOf(address(this)) - netBefore;
        if (netReceived == 0) revert UnsupportedMarket();

        uint256 v4Amount = _mulDivDown(netReceived, V4_SPLIT_BPS, BPS);
        if (v4Amount != 0) _swapV4(v4Amount);
        uint256 remainingNet = IERC20WsNet(NET).balanceOf(address(this)) - netBefore;
        if (remainingNet != 0) _sellNetOnV2(remainingNet);

        uint256 usdgAfter = IERC20WsNet(USDG).balanceOf(address(this));
        uint256 required = usdgBefore + repaidAssets + minProfitUSDG;
        if (usdgAfter < required) revert ProfitBelowFloor(usdgAfter > usdgBefore ? usdgAfter - usdgBefore : 0, repaidAssets + minProfitUSDG);
        _forceApprove(USDG, MORPHO, repaidAssets);
    }

    /// @notice V4 receives a 62% initial tranche (measured from historical traces);
    ///         any unconsumed NET and the remaining 38% are taxed and sold on V2.
    /// @dev Uniswap V4 callback, reachable only during the fixed PoolManager unlock.
    function unlockCallback(bytes calldata rawData) external returns (bytes memory) {
        if (msg.sender != POOL_MANAGER || !_v4UnlockActive || keccak256(rawData) != _expectedV4DataHash) {
            revert CallbackNotExpected();
        }
        (WsNetPoolKey memory key, uint256 amountIn) = abi.decode(rawData, (WsNetPoolKey, uint256));
        if (!_validV4Key(key) || amountIn == 0 || amountIn > uint256(uint128(type(int128).max))) revert UnsupportedMarket();

        WsNetSwapParams memory params = WsNetSwapParams({
            zeroForOne: false,
            amountSpecified: -int256(amountIn),
            sqrtPriceLimitX96: MAX_SQRT_RATIO
        });
        int256 packedDelta = IWsNetPoolManager(POOL_MANAGER).swap(key, params, "");
        int128 delta0;
        int128 delta1;
        assembly ("memory-safe") {
            delta0 := sar(128, packedDelta)
            delta1 := signextend(15, packedDelta)
        }
        if (delta1 >= 0 || delta0 <= 0) revert InvalidV4Delta();

        uint256 amountToPay = uint256(uint128(-delta1));
        uint256 amountToTake = uint256(uint128(delta0));
        if (amountToPay > amountIn) revert InvalidV4Delta();
        IWsNetPoolManager(POOL_MANAGER).sync(NET);
        _safeTransfer(NET, POOL_MANAGER, amountToPay);
        if (IWsNetPoolManager(POOL_MANAGER).settle() != amountToPay) revert InvalidV4Delta();
        IWsNetPoolManager(POOL_MANAGER).take(USDG, address(this), amountToTake);
        return abi.encode(amountToTake);
    }

    function _swapV4(uint256 amountIn) private returns (uint256 amountOut) {
        bytes memory unlockData = abi.encode(_v4Key(), amountIn);
        _expectedV4DataHash = keccak256(unlockData);
        _v4UnlockActive = true;
        bytes memory result = IWsNetPoolManager(POOL_MANAGER).unlock(unlockData);
        _v4UnlockActive = false;
        _expectedV4DataHash = bytes32(0);
        amountOut = abi.decode(result, (uint256));
    }

    function _sellNetOnV2(uint256 amountIn) private returns (uint256 amountOut) {
        IWsNetV2Pair pair = IWsNetV2Pair(V2_PAIR);
        if (pair.token0() != USDG || pair.token1() != NET) revert InvalidV2PairState();
        (uint112 reserveUSDG, uint112 reserveNET,) = pair.getReserves();
        uint256 pairBalanceBefore = IERC20WsNet(NET).balanceOf(V2_PAIR);
        if (pairBalanceBefore != reserveNET) revert InvalidV2PairState();

        _safeTransfer(NET, V2_PAIR, amountIn);
        uint256 pairBalanceAfter = IERC20WsNet(NET).balanceOf(V2_PAIR);
        if (pairBalanceAfter <= pairBalanceBefore) revert InvalidV2PairState();
        uint256 actualInput = pairBalanceAfter - pairBalanceBefore;
        uint256 inputWithFee = actualInput * V2_FEE_NUMERATOR;
        amountOut = _mulDivDown(inputWithFee, reserveUSDG, uint256(reserveNET) * V2_FEE_DENOMINATOR + inputWithFee);
        if (amountOut == 0 || amountOut >= reserveUSDG) revert InvalidV2PairState();
        pair.swap(amountOut, 0, address(this), "");
    }

    function _v4Key() private pure returns (WsNetPoolKey memory) {
        return WsNetPoolKey({currency0: USDG, currency1: NET, fee: 9000, tickSpacing: 90, hooks: address(0)});
    }

    function _validV4Key(WsNetPoolKey memory key) private pure returns (bool) {
        return key.currency0 == USDG && key.currency1 == NET && key.fee == 9000 && key.tickSpacing == 90
            && key.hooks == address(0);
    }

    function _forceApprove(address token, address spender, uint256 amount) private {
        _safeApprove(token, spender, 0);
        _safeApprove(token, spender, amount);
    }

    function _safeApprove(address token, address spender, uint256 amount) private {
        (bool success, bytes memory result) = token.call(abi.encodeWithSelector(0x095ea7b3, spender, amount));
        if (!success || (result.length != 0 && !abi.decode(result, (bool)))) revert TokenTransferFailed();
    }

    function _safeTransfer(address token, address recipient, uint256 amount) private {
        (bool success, bytes memory result) = token.call(abi.encodeWithSelector(0xa9059cbb, recipient, amount));
        if (!success || (result.length != 0 && !abi.decode(result, (bool)))) revert TokenTransferFailed();
    }

    /// @notice Transfer an accidental or residual ERC-20 balance to the current owner.
    function sweep(address token) external onlyOwner nonReentrant {
        uint256 amount = IERC20WsNet(token).balanceOf(address(this));
        if (amount != 0 && !IERC20WsNet(token).transfer(owner, amount)) revert TokenTransferFailed();
        emit Swept(token, amount);
    }

    function _isSupportedMarket(IMorphoWsNet.MarketParams calldata params) private pure returns (bool) {
        if (
            params.loanToken != USDG || params.collateralToken != WSNET || params.oracle != ORACLE
                || params.irm != ADAPTIVE_CURVE_IRM || params.lltv != LLTV
        ) return false;
        return keccak256(abi.encode(params)) == WSNET_USDG_MARKET_ID;
    }
}
