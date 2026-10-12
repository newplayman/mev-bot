// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

interface IERC20Minimal {
    function balanceOf(address account) external view returns (uint256);
    function transfer(address to, uint256 amount) external returns (bool);
    function transferFrom(address from, address to, uint256 amount) external returns (bool);
    function approve(address spender, uint256 amount) external returns (bool);
}

struct MarketParams {
    address loanToken;
    address collateralToken;
    address oracle;
    address irm;
    uint256 lltv;
}

struct RouteHop {
    uint8 kind; // 0 = Uniswap V3 ABI, 1 = Aerodrome V2, 2 = reserved
    address pool;
    bool zeroForOne;
    uint256 minOut;
}

struct Route {
    RouteHop[] hops;
}

struct MorphoMarketState {
    uint128 totalSupplyAssets;
    uint128 totalSupplyShares;
    uint128 totalBorrowAssets;
    uint128 totalBorrowShares;
    uint128 lastUpdate;
    uint128 fee;
}

struct MorphoPositionState {
    uint256 supplyShares;
    uint128 borrowShares;
    uint128 collateral;
}

interface IMorphoBlueMinimal {
    function accrueInterest(MarketParams calldata marketParams) external;
    function position(bytes32 id, address borrower) external view returns (
        uint256 supplyShares, uint128 borrowShares, uint128 collateral);
    function market(bytes32 id) external view returns (
        uint128 totalSupplyAssets, uint128 totalSupplyShares, uint128 totalBorrowAssets,
        uint128 totalBorrowShares, uint128 lastUpdate, uint128 fee);
    function liquidate(
        MarketParams calldata marketParams,
        address borrower,
        uint256 seizedAssets,
        uint256 repaidShares,
        bytes calldata data
    ) external returns (uint256 repaidAssets, uint256 repaidSharesOut);
}

interface IUniV3PoolMinimal {
    function token0() external view returns (address);
    function token1() external view returns (address);
    function swap(address recipient, bool zeroForOne, int256 amountSpecified,
        uint160 sqrtPriceLimitX96, bytes calldata data) external returns (int256 amount0, int256 amount1);
}

interface IAeroV2PoolMinimal {
    function token0() external view returns (address);
    function token1() external view returns (address);
    function getAmountOut(uint256 amountIn, address tokenIn) external view returns (uint256 amountOut);
    function swap(uint256 amount0Out, uint256 amount1Out, address to, bytes calldata data) external;
}

interface IOracleMinimal {
    function price() external view returns (uint256);
}

/// @notice Owner-operated Morpho Blue liquidator. It has no arbitrary-call or upgrade path.
/// @dev Owner is immutable; the owner must supply only pools from its offchain route whitelist.
contract MorphoLiquidator {
    address public immutable owner;
    address public immutable morpho;

    uint160 private constant MIN_SQRT_RATIO_PLUS_ONE = 4295128740;
    uint160 private constant MAX_SQRT_RATIO_MINUS_ONE = 1461446703485210103287273052203988822378723970341;

    bool private inLiquidation;
    bool private callbackConsumed;
    bytes32 private expectedCallbackDataHash;
    uint256 private initialLoanBalance;
    uint256 private initialCollateralBalance;
    address private activePool;
    address private activeInputToken;
    uint256 private activeInputAmount;

    error Unauthorized();
    error InvalidState();
    error InvalidRoute();
    error InvalidPoolCallback();
    error InsufficientProfit();
    error TokenOperationFailed();
    error InvalidMinProfit();
    error MinOutNotMet();
    error ResidualCollateral();
    error NotLiquidatable();

    uint256 private constant MAX_COLLATERAL_DUST = 1;
    uint256 private constant VIRTUAL_SHARES = 1e6;
    uint256 private constant VIRTUAL_ASSETS = 1;
    uint256 private constant ORACLE_PRICE_SCALE = 1e36;


    event Liquidated(bytes32 indexed marketId, address indexed borrower, uint256 seized,
        uint256 repaid, uint256 profit, uint256 collateralDust);

    constructor(address owner_, address morpho_) {
        require(owner_ != address(0) && morpho_ != address(0), "zero address");
        owner = owner_;
        morpho = morpho_;
    }

    modifier onlyOwner() {
        if (msg.sender != owner) revert Unauthorized();
        _;
    }

    function liquidate(MarketParams calldata mp, address borrower, uint256 seizedAssets,
        Route calldata route, uint256 minProfit) external onlyOwner {
        if (minProfit == 0) revert InvalidMinProfit();
        if (inLiquidation || borrower == address(0) || route.hops.length == 0 || route.hops.length > 3) {
            revert InvalidRoute();
        }
        _requireTokenCode(mp.loanToken);
        _requireTokenCode(mp.collateralToken);
        // Mirror Morpho Blue's liquidation health calculation from accrued storage state.
        bytes32 id = keccak256(abi.encode(mp));
        IMorphoBlueMinimal blue = IMorphoBlueMinimal(morpho);
        blue.accrueInterest(mp);
        (, uint128 borrowShares, uint128 collateral) = blue.position(id, borrower);
        (, , uint128 totalBorrowAssets, uint128 totalBorrowShares, , ) = blue.market(id);
        uint256 debtAssets = borrowShares == 0 ? 0 : _mulDivUp(
            borrowShares, uint256(totalBorrowAssets) + VIRTUAL_ASSETS,
            uint256(totalBorrowShares) + VIRTUAL_SHARES);
        uint256 price = IOracleMinimal(mp.oracle).price();
        uint256 collateralValue = _mulDivDown(collateral, price, ORACLE_PRICE_SCALE);
        uint256 maxBorrow = _mulDivDown(collateralValue, mp.lltv, 1e18);
        if (debtAssets <= maxBorrow) revert NotLiquidatable();
        inLiquidation = true;
        callbackConsumed = false;
        initialLoanBalance = IERC20Minimal(mp.loanToken).balanceOf(address(this));
        initialCollateralBalance = IERC20Minimal(mp.collateralToken).balanceOf(address(this));
        bytes memory callbackData = abi.encode(route, minProfit, mp, borrower, seizedAssets);
        expectedCallbackDataHash = keccak256(callbackData);
        IMorphoBlueMinimal(morpho).liquidate(mp, borrower, seizedAssets, 0, callbackData);
        if (!callbackConsumed) revert InvalidState();
        _safeApprove(mp.loanToken, morpho, 0);
        inLiquidation = false;
        expectedCallbackDataHash = bytes32(0);
    }

    function onMorphoLiquidate(uint256 repaidAssets, bytes calldata data) external {
        if (msg.sender != morpho || !inLiquidation || callbackConsumed ||
            keccak256(data) != expectedCallbackDataHash) revert InvalidState();
        callbackConsumed = true;
        (Route memory route, uint256 minProfit, MarketParams memory mp, address borrower,
            uint256 seizedAssets) = abi.decode(data, (Route, uint256, MarketParams, address, uint256));

        address currentToken = mp.collateralToken;
        uint256 amount = IERC20Minimal(currentToken).balanceOf(address(this)) - initialCollateralBalance;
        if (amount == 0) revert InvalidRoute();
        for (uint256 i; i < route.hops.length; ++i) {
            RouteHop memory hop = route.hops[i];
            if (hop.pool == address(0) || hop.pool.code.length == 0 || hop.minOut == 0 ||
                (hop.kind != 0 && hop.kind != 1)) revert InvalidRoute();
            if (hop.kind == 0) {
                (currentToken, amount) = _swapUniV3(hop, currentToken, amount);
            } else {
                (currentToken, amount) = _swapAeroV2(hop, currentToken, amount);
            }
        }
        if (currentToken != mp.loanToken) revert InvalidRoute();
        uint256 collateralBalance = IERC20Minimal(mp.collateralToken).balanceOf(address(this));
        if (collateralBalance < initialCollateralBalance) revert InvalidState();
        uint256 collateralDust = collateralBalance - initialCollateralBalance;
        if (collateralDust > MAX_COLLATERAL_DUST) revert ResidualCollateral();
        uint256 required = initialLoanBalance + repaidAssets + minProfit;
        uint256 loanBalance = IERC20Minimal(mp.loanToken).balanceOf(address(this));
        if (loanBalance < required) revert InsufficientProfit();
        _safeApprove(mp.loanToken, morpho, 0);
        _safeApprove(mp.loanToken, morpho, repaidAssets);
        emit Liquidated(keccak256(abi.encode(mp)), borrower, seizedAssets, repaidAssets,
            loanBalance - initialLoanBalance - repaidAssets, collateralDust);
    }

    function uniswapV3SwapCallback(int256 amount0Delta, int256 amount1Delta, bytes calldata) external {
        _paySwapCallback(amount0Delta, amount1Delta);
    }

    function slipstreamSwapCallback(int256 amount0Delta, int256 amount1Delta, bytes calldata) external {
        _paySwapCallback(amount0Delta, amount1Delta);
    }

    function withdraw(address token, address to, uint256 amount) external onlyOwner {
        if (inLiquidation || to == address(0)) revert InvalidState();
        _requireTokenCode(token);
        _safeTransfer(token, to, amount);
    }

    function _swapUniV3(RouteHop memory hop, address currentToken, uint256 amount)
        private returns (address outputToken, uint256 outputAmount)
    {
        address token0 = IUniV3PoolMinimal(hop.pool).token0();
        address token1 = IUniV3PoolMinimal(hop.pool).token1();
        address inputToken = hop.zeroForOne ? token0 : token1;
        outputToken = hop.zeroForOne ? token1 : token0;
        _requireTokenCode(inputToken);
        _requireTokenCode(outputToken);
        if (inputToken != currentToken || inputToken == outputToken) revert InvalidRoute();
        if (amount > uint256(type(int256).max)) revert InvalidRoute();
        uint256 beforeBalance = IERC20Minimal(outputToken).balanceOf(address(this));
        activePool = hop.pool;
        activeInputToken = inputToken;
        activeInputAmount = amount;
        IUniV3PoolMinimal(hop.pool).swap(address(this), hop.zeroForOne, int256(amount),
            hop.zeroForOne ? MIN_SQRT_RATIO_PLUS_ONE : MAX_SQRT_RATIO_MINUS_ONE, "");
        activePool = address(0);
        activeInputToken = address(0);
        activeInputAmount = 0;
        outputAmount = IERC20Minimal(outputToken).balanceOf(address(this)) - beforeBalance;
        if (outputAmount < hop.minOut) revert MinOutNotMet();
    }

    function _paySwapCallback(int256 amount0Delta, int256 amount1Delta) private {
        if (msg.sender != activePool || activePool == address(0)) revert InvalidPoolCallback();
        if (!((amount0Delta > 0 && amount1Delta < 0) ||
              (amount1Delta > 0 && amount0Delta < 0))) revert InvalidPoolCallback();
        address token0 = IUniV3PoolMinimal(msg.sender).token0();
        address token1 = IUniV3PoolMinimal(msg.sender).token1();
        address owedToken = amount0Delta > 0 ? token0 : token1;
        uint256 owed = uint256(amount0Delta > 0 ? amount0Delta : amount1Delta);
        if (owedToken != activeInputToken || owed > activeInputAmount) revert InvalidPoolCallback();
        _safeTransfer(owedToken, msg.sender, owed);
        activeInputAmount -= owed;
    }

    function _swapAeroV2(RouteHop memory hop, address currentToken, uint256 amount)
        private returns (address outputToken, uint256 outputAmount)
    {
        address token0 = IAeroV2PoolMinimal(hop.pool).token0();
        address token1 = IAeroV2PoolMinimal(hop.pool).token1();
        address inputToken = hop.zeroForOne ? token0 : token1;
        outputToken = hop.zeroForOne ? token1 : token0;
        _requireTokenCode(inputToken);
        _requireTokenCode(outputToken);
        if (inputToken != currentToken) revert InvalidRoute();
        uint256 quotedOutput = IAeroV2PoolMinimal(hop.pool).getAmountOut(amount, inputToken);
        if (quotedOutput == 0) revert InvalidRoute();
        uint256 beforeBalance = IERC20Minimal(outputToken).balanceOf(address(this));
        _safeTransfer(inputToken, hop.pool, amount);
        IAeroV2PoolMinimal(hop.pool).swap(hop.zeroForOne ? 0 : quotedOutput,
            hop.zeroForOne ? quotedOutput : 0, address(this), "");
        outputAmount = IERC20Minimal(outputToken).balanceOf(address(this)) - beforeBalance;
        if (outputAmount < hop.minOut) revert MinOutNotMet();
    }

    function _safeApprove(address token, address spender, uint256 amount) private {
        _requireTokenCode(token);
        (bool ok, bytes memory data) = token.call(abi.encodeCall(IERC20Minimal.approve, (spender, amount)));
        if (!ok || (data.length != 0 && !abi.decode(data, (bool)))) revert TokenOperationFailed();
    }

    function _safeTransfer(address token, address to, uint256 amount) private {
        _requireTokenCode(token);
        (bool ok, bytes memory data) = token.call(abi.encodeCall(IERC20Minimal.transfer, (to, amount)));
        if (!ok || (data.length != 0 && !abi.decode(data, (bool)))) revert TokenOperationFailed();
    }

    function _requireTokenCode(address token) private view {
        if (token.code.length == 0) revert TokenOperationFailed();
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
}
