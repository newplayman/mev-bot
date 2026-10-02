// SPDX-License-Identifier: MIT
pragma solidity 0.8.26;

import {
    PoolKey,
    SwapParams,
    IPoolManager,
    IUniswapV3Pool,
    IUniswapV2Pair,
    IWETH,
    IERC20
} from "./ExecSimArbV4.sol";

/// @notice Minimal Morpho Blue flash loan entry point interface (zero-fee ERC-20 flash loan).
interface IMorphoBlue {
    function flashLoan(address token, uint256 assets, bytes calldata data) external;
}

/// @notice Minimal Morpho Blue flash loan callback interface invoked on the borrower (`msg.sender`).
interface IMorphoFlashLoanCallback {
    function onMorphoFlashLoan(uint256 assets, bytes calldata data) external;
}

/// @notice Arbitrum Nitro/Orbit ArbSys precompile, fixed address 0x0000...0064 on every
///         Arbitrum-derived chain (RH included). `arbBlockNumber()` returns the true L2
///         sequencer block number.
interface IArbSys {
    function arbBlockNumber() external view returns (uint256);
}

/// @title ArbExecutorV2: Hardened Flash-Loan Two-Leg Arbitrage Executor with Pool State Guards
/// @notice Production-hardened two-leg arbitrage executor with cheap no-op reverts via `executeArbGuarded`.
///         Inherits all security properties from ArbExecutorV1, preserving unchanged storage layout
///         and backwards-compatible interfaces.
contract ArbExecutorV2 is IMorphoFlashLoanCallback {
    // -------------------------------------------------------------------------
    // Canonical Robinhood Chain (chain_id 4663) Constants
    // -------------------------------------------------------------------------

    address public constant POOL_MANAGER = 0x8366a39CC670B4001A1121B8F6A443A643e40951;
    address public constant WETH_ADDR = 0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73;
    address public constant MORPHO_BLUE = 0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010;

    /// @dev Fixed Arbitrum Nitro/Orbit precompile address (100 decimal).
    address public constant ARBSYS = 0x0000000000000000000000000000000000000064;

    uint160 internal constant MIN_SQRT_RATIO = 4295128739 + 1;
    uint160 internal constant MAX_SQRT_RATIO = 1461446703485210103287273052203988822378723970342 - 1;

    uint8 internal constant LEG_KIND_V2 = 2;
    uint256 internal constant V2_FEE_BPS_DENOMINATOR = 10000;

    uint256 private constant _NOT_ENTERED = 1;
    uint256 private constant _ENTERED = 2;

    // -------------------------------------------------------------------------
    // V2 Guard Constants
    // -------------------------------------------------------------------------

    uint8 internal constant GUARD_KIND_V2 = 1;
    uint8 internal constant GUARD_KIND_V3 = 2;
    uint8 internal constant GUARD_KIND_V4 = 3;
    uint256 internal constant MAX_GUARDS = 4;

    /// @dev Function selectors for low-level staticcalls.
    ///      getReserves(): 0x0902f1ac
    ///      slot0(): 0x3850c7bd
    ///      extsload(bytes32): 0x1e2eaeaf
    bytes4 internal constant V2_GET_RESERVES_SELECTOR = 0x0902f1ac;
    bytes4 internal constant V3_SLOT0_SELECTOR = 0x3850c7bd;
    bytes4 internal constant V4_EXTSLOAD_SELECTOR = 0x1e2eaeaf;

    /// @dev Uniswap v4 PoolManager `pools` mapping slot (slot 6).
    ///      Source: Uniswap v4-core StateLibrary (`POOLS_SLOT = bytes32(uint256(6))`).
    ///      `Pool.State.slot0` is packed at the start of `State` with `uint160 sqrtPriceX96` in the lower 160 bits.
    bytes32 internal constant POOLS_SLOT = bytes32(uint256(6));

    // -------------------------------------------------------------------------
    // State Variables (Identical layout to V1 slots 0..7)
    // -------------------------------------------------------------------------

    address public owner;
    bool public paused;

    /// @dev Reentrancy lock protecting owner entry points.
    uint256 private _locked;

    /// @dev Transient guard set to the exact V3 pool address immediately prior to calling `pool.swap`
    ///      and cleared immediately upon return.
    address private _expectedV3Callback;

    /// @dev Transient guard set only while `executeArb` or `executeArbGuarded` has an active flash loan in flight.
    bool private _inFlashLoan;

    /// @dev Transient guard set only while `_executeLeg` has an active V4 `POOL_MANAGER.unlock` in flight.
    bool private _inV4Unlock;

    /// @dev F1 security fields: exact token and max payment authorized for in-flight V3 swap.
    bool private _expectedV3ZeroForOne;
    address private _expectedV3TokenIn;
    uint256 private _expectedV3MaxPay;

    /// @dev F1 follow-up tracking: exactly one payment accepted per in-flight V3 swap.
    bool private _expectedV3Paid;

    /// @dev F5 two-step ownership transfer staged address.
    address public pendingOwner;

    // -------------------------------------------------------------------------
    // Structs & Events
    // -------------------------------------------------------------------------

    struct ArbPlan {
        bytes legA;
        bytes legB;
        address tokenQuote;     // flash-borrowed asset (or address(0) to borrow WETH and settle profit in ETH)
        address tokenBase;
        uint8 direction;        // 1 => legA then legB; otherwise legB then legA
        uint256 amountIn;       // must equal flash-loaned `assets`
        uint256 minProfit;      // hard floor: balanceAfter >= balanceBefore + minProfit
        uint256 deadline;       // require(block.timestamp <= deadline)
        uint256 maxBlockNumber; // require(IArbSys(ARBSYS).arbBlockNumber() <= maxBlockNumber)
    }

    struct PoolGuard {
        uint8 kind;        // 1 = V2 reserves, 2 = V3 sqrtPriceX96 (slot0), 3 = V4 sqrtPriceX96 (PoolManager.extsload)
        address target;    // kind1/2: pool address; kind3: PoolManager address
        bytes32 poolId;    // kind3 only: V4 PoolId (state slot derived on-chain: keccak256(abi.encode(poolId, POOLS_SLOT)))
        uint256 lo;        // inclusive lower bound of the observed value
        uint256 hi;        // inclusive upper bound
        uint8 which;       // kind1 only: 0 = reserve0, 1 = reserve1 (two guards for both reserves)
    }

    event ArbExecuted(
        address indexed tokenQuote,
        address indexed tokenBase,
        uint8 direction,
        uint256 amountIn,
        uint256 minProfit,
        uint256 realizedProfit
    );

    event ArbSkipped(uint8 guardIndex, uint256 observed);

    event PausedStateChanged(bool paused);
    event OwnershipTransferStarted(address indexed previousOwner, address indexed newOwner);
    event OwnershipTransferred(address indexed previousOwner, address indexed newOwner);
    event Withdrawn(address indexed token, address indexed recipient, uint256 amount);

    // -------------------------------------------------------------------------
    // Modifiers & Constructor
    // -------------------------------------------------------------------------

    modifier onlyOwner() {
        require(msg.sender == owner, "ONLY_OWNER");
        _;
    }

    modifier whenNotPaused() {
        require(!paused, "PAUSED");
        _;
    }

    /// @dev Prevents reentrant entry into `executeArb`, `executeArbGuarded`, or `withdraw`.
    modifier nonReentrant() {
        require(_locked == _NOT_ENTERED, "REENTRANT_CALL");
        _locked = _ENTERED;
        _;
        _locked = _NOT_ENTERED;
    }

    constructor() {
        owner = msg.sender;
        _locked = _NOT_ENTERED;
        emit OwnershipTransferred(address(0), msg.sender);
    }

    /// @notice Accepts native ETH during WETH unwraps (`IWETH.withdraw`) or V4 native ETH takes.
    receive() external payable {}

    // -------------------------------------------------------------------------
    // Owner Administration & Withdrawal
    // -------------------------------------------------------------------------

    /// @notice Emergency pause toggle restricting `executeArb` and `executeArbGuarded`.
    function setPaused(bool _paused) external onlyOwner {
        paused = _paused;
        emit PausedStateChanged(_paused);
    }

    /// @notice F5 FIX: Stages a two-step ownership transfer to a non-zero address.
    function transferOwnership(address newOwner) external onlyOwner {
        require(newOwner != address(0), "ZERO_ADDRESS");
        pendingOwner = newOwner;
        emit OwnershipTransferStarted(owner, newOwner);
    }

    /// @notice Finalizes ownership transfer once called by `pendingOwner`.
    function acceptOwnership() external {
        require(msg.sender == pendingOwner, "NOT_PENDING_OWNER");
        address oldOwner = owner;
        owner = msg.sender;
        pendingOwner = address(0);
        emit OwnershipTransferred(oldOwner, msg.sender);
    }

    /// @notice Withdraws accumulated profits or stray balances to the current owner.
    function withdraw(address token, uint256 amount) external onlyOwner nonReentrant {
        if (token == address(0)) {
            uint256 currentEth = address(this).balance;
            uint256 toSend = (amount == type(uint256).max) ? currentEth : amount;
            require(toSend <= currentEth, "INSUFFICIENT_BALANCE");
            (bool success, ) = owner.call{value: toSend}("");
            require(success, "ETH_TRANSFER_FAILED");
            emit Withdrawn(address(0), owner, toSend);
        } else {
            uint256 currentBal = IERC20(token).balanceOf(address(this));
            uint256 toSend = (amount == type(uint256).max) ? currentBal : amount;
            require(toSend <= currentBal, "INSUFFICIENT_BALANCE");
            _safeTransfer(token, owner, toSend);
            emit Withdrawn(token, owner, toSend);
        }
    }

    // -------------------------------------------------------------------------
    // Execution Entry Points (V1 executeArb + V2 executeArbGuarded)
    // -------------------------------------------------------------------------

    /// @notice Legacy unguarded arbitrage execution entry point (retained for backward compatibility).
    function executeArb(ArbPlan calldata plan) external onlyOwner whenNotPaused nonReentrant {
        require(block.timestamp <= plan.deadline, "EXPIRED");
        require(IArbSys(ARBSYS).arbBlockNumber() <= plan.maxBlockNumber, "BLOCK_TOO_HIGH");
        _executeArbCore(plan);
    }

    /// @notice Guarded arbitrage execution checking pre-conditions with cheap read-only calls.
    /// @dev If any guard fails, emits `ArbSkipped(guardIndex, observed)` and returns cleanly without flash loans or swaps.
    function executeArbGuarded(
        ArbPlan calldata plan,
        PoolGuard[] calldata guards
    ) external onlyOwner whenNotPaused nonReentrant {
        // 1. Validate deadline and maxBlockNumber first (reverts on failure, identical to V1).
        require(block.timestamp <= plan.deadline, "EXPIRED");
        require(IArbSys(ARBSYS).arbBlockNumber() <= plan.maxBlockNumber, "BLOCK_TOO_HIGH");

        // 2. Validate guard structure constraints (revert BAD_GUARD / GUARD_NOT_IN_PLAN).
        uint256 guardLen = guards.length;
        require(guardLen <= MAX_GUARDS, "BAD_GUARD");

        (address poolA, bytes32 poolIdA, bool isV4A) = _extractLegTarget(plan.legA);
        (address poolB, bytes32 poolIdB, bool isV4B) = _extractLegTarget(plan.legB);

        bool hasPoolA = !isV4A && poolA != address(0);
        bool hasPoolB = !isV4B && poolB != address(0);

        for (uint256 i = 0; i < guardLen; ) {
            PoolGuard calldata g = guards[i];
            uint8 kind = g.kind;
            if (kind < GUARD_KIND_V2 || kind > GUARD_KIND_V4 || g.lo > g.hi) {
                revert("BAD_GUARD");
            }
            if (kind == GUARD_KIND_V2 || kind == GUARD_KIND_V3) {
                if (kind == GUARD_KIND_V2 && g.which > 1) revert("BAD_GUARD");
                address tgt = g.target;
                if (!((hasPoolA && tgt == poolA) || (hasPoolB && tgt == poolB))) {
                    revert("GUARD_NOT_IN_PLAN");
                }
            } else {
                // GUARD_KIND_V4
                if (g.target != POOL_MANAGER) revert("GUARD_NOT_IN_PLAN");
                bytes32 pid = g.poolId;
                if (!((isV4A && pid == poolIdA) || (isV4B && pid == poolIdB))) {
                    revert("GUARD_NOT_IN_PLAN");
                }
            }
            unchecked { ++i; }
        }

        // 3. Sequentially evaluate each guard. Exit immediately with ArbSkipped on first failure.
        for (uint256 i = 0; i < guardLen; ) {
            (bool satisfied, uint256 observed) = _checkGuard(guards[i]);
            if (!satisfied) {
                emit ArbSkipped(uint8(i), observed);
                return;
            }
            unchecked { ++i; }
        }

        // 4. All guards satisfied: execute the exact same arbitrage core logic.
        _executeArbCore(plan);
    }

    /// @dev Internal execution logic shared by `executeArb` and `executeArbGuarded`.
    function _executeArbCore(ArbPlan calldata plan) internal {
        require(plan.amountIn > 0, "ZERO_AMOUNT_IN");

        uint256 balanceBefore = _balanceOf(plan.tokenQuote);
        uint256 baseBefore = _balanceOf(plan.tokenBase);

        address flashToken = (plan.tokenQuote == address(0)) ? WETH_ADDR : plan.tokenQuote;

        _inFlashLoan = true;
        IMorphoBlue(MORPHO_BLUE).flashLoan(flashToken, plan.amountIn, abi.encode(plan));
        _inFlashLoan = false;

        uint256 balanceAfter = _balanceOf(plan.tokenQuote);
        require(balanceAfter >= balanceBefore + plan.minProfit, "INSUFFICIENT_PROFIT");
        require(_balanceOf(plan.tokenBase) >= baseBefore, "BASE_BALANCE_DECREASED");

        uint256 realizedProfit = balanceAfter - balanceBefore;
        emit ArbExecuted(
            plan.tokenQuote,
            plan.tokenBase,
            plan.direction,
            plan.amountIn,
            plan.minProfit,
            realizedProfit
        );
    }

    // -------------------------------------------------------------------------
    // Morpho Blue Flash Loan Callback
    // -------------------------------------------------------------------------

    function onMorphoFlashLoan(uint256 assets, bytes calldata data) external override {
        require(msg.sender == MORPHO_BLUE, "ONLY_MORPHO");
        require(_inFlashLoan, "UNEXPECTED_FLASHLOAN");

        ArbPlan memory plan = abi.decode(data, (ArbPlan));
        require(assets == plan.amountIn, "AMOUNT_MISMATCH");

        if (plan.tokenQuote == address(0)) {
            require(IERC20(WETH_ADDR).balanceOf(address(this)) >= assets, "INSUFFICIENT_BORROWED_WETH");
            IWETH(WETH_ADDR).withdraw(assets);
        }

        bytes memory firstLeg = (plan.direction == 1) ? plan.legA : plan.legB;
        bytes memory secondLeg = (plan.direction == 1) ? plan.legB : plan.legA;

        // Leg 1: swap tokenQuote -> tokenBase
        uint256 out1 = _executeLeg(firstLeg, plan.tokenQuote, plan.tokenBase, assets);
        require(out1 > 0, "ZERO_LEG1_OUTPUT");

        // Leg 2: swap tokenBase -> tokenQuote
        uint256 out2 = _executeLeg(secondLeg, plan.tokenBase, plan.tokenQuote, out1);
        require(out2 > 0, "ZERO_LEG2_OUTPUT");

        address flashToken = (plan.tokenQuote == address(0)) ? WETH_ADDR : plan.tokenQuote;

        if (plan.tokenQuote == address(0)) {
            require(address(this).balance >= assets, "INSUFFICIENT_ETH_FOR_REPAY");
            IWETH(WETH_ADDR).deposit{value: assets}();
        } else {
            require(IERC20(flashToken).balanceOf(address(this)) >= assets, "INSUFFICIENT_QUOTE_FOR_REPAY");
        }

        _safeApprove(flashToken, MORPHO_BLUE, assets);
    }

    // -------------------------------------------------------------------------
    // Hardened V3 & V4 Swap Callbacks
    // -------------------------------------------------------------------------

    function _handleV3Callback(int256 amount0Delta, int256 amount1Delta) internal {
        address expectedPool = _expectedV3Callback;
        require(expectedPool != address(0) && msg.sender == expectedPool, "UNEXPECTED_CALLBACK_POOL");

        bool zeroForOne = _expectedV3ZeroForOne;
        address tokenIn = _expectedV3TokenIn;
        uint256 maxPay = _expectedV3MaxPay;

        int256 payDelta = zeroForOne ? amount0Delta : amount1Delta;
        int256 otherDelta = zeroForOne ? amount1Delta : amount0Delta;

        require(payDelta > 0, "V3_CALLBACK_NO_PAY_DELTA");
        require(uint256(payDelta) == maxPay, "V3_CALLBACK_AMOUNT_MISMATCH");
        require(otherDelta <= 0, "V3_CALLBACK_UNEXPECTED_OTHER_DELTA");

        _expectedV3MaxPay = 0;
        _expectedV3Paid = true;

        _safeTransfer(tokenIn, expectedPool, uint256(payDelta));
    }

    function uniswapV3SwapCallback(int256 a0, int256 a1, bytes calldata) external {
        _handleV3Callback(a0, a1);
    }

    function pancakeV3SwapCallback(int256 a0, int256 a1, bytes calldata) external {
        _handleV3Callback(a0, a1);
    }

    function algebraSwapCallback(int256 a0, int256 a1, bytes calldata) external {
        _handleV3Callback(a0, a1);
    }

    function ramsesV3SwapCallback(int256 a0, int256 a1, bytes calldata) external {
        _handleV3Callback(a0, a1);
    }

    function ramsesSwapCallback(int256 a0, int256 a1, bytes calldata) external {
        _handleV3Callback(a0, a1);
    }

    function swapCallback(int256 a0, int256 a1, bytes calldata) external {
        _handleV3Callback(a0, a1);
    }

    fallback(bytes calldata data) external returns (bytes memory) {
        address expectedPool = _expectedV3Callback;
        require(expectedPool != address(0) && msg.sender == expectedPool, "UNEXPECTED_CALLBACK_POOL");
        require(data.length >= 68, "INVALID_CALLBACK_DATA");

        int256 a0;
        int256 a1;
        assembly {
            a0 := calldataload(4)
            a1 := calldataload(36)
        }
        _handleV3Callback(a0, a1);
        return "";
    }

    function unlockCallback(bytes calldata rawData) external returns (bytes memory) {
        require(msg.sender == POOL_MANAGER, "ONLY_PM");
        require(_inV4Unlock, "UNEXPECTED_V4_UNLOCK");

        (PoolKey memory key, address tokenIn, uint256 amountIn) = abi.decode(
            rawData,
            (PoolKey, address, uint256)
        );

        bool zeroForOne = (tokenIn == key.currency0);
        require(zeroForOne || tokenIn == key.currency1, "TOKEN_NOT_IN_V4_KEY");

        SwapParams memory params = SwapParams({
            zeroForOne: zeroForOne,
            amountSpecified: -int256(amountIn),
            sqrtPriceLimitX96: zeroForOne ? MIN_SQRT_RATIO : MAX_SQRT_RATIO
        });

        int256 delta = IPoolManager(POOL_MANAGER).swap(key, params, "");
        int128 delta0;
        int128 delta1;
        assembly {
            delta0 := sar(128, delta)
            delta1 := signextend(15, delta)
        }

        int128 deltaIn = zeroForOne ? delta0 : delta1;
        int128 deltaOut = zeroForOne ? delta1 : delta0;

        require(deltaIn < 0, "V4_DELTA_IN_NOT_NEGATIVE");
        require(uint256(uint128(-deltaIn)) == amountIn, "V4_DELTA_IN_MISMATCH");
        require(deltaOut > 0, "V4_DELTA_OUT_NOT_POSITIVE");

        uint256 amountToPay = uint256(uint128(-deltaIn));
        uint256 amountToTake = uint256(uint128(deltaOut));

        address currencyIn = zeroForOne ? key.currency0 : key.currency1;
        address currencyOut = zeroForOne ? key.currency1 : key.currency0;

        if (amountToPay > 0) {
            if (currencyIn == address(0)) {
                require(address(this).balance >= amountToPay, "INSUFFICIENT_ETH_SETTLE");
                IPoolManager(POOL_MANAGER).settle{value: amountToPay}();
            } else {
                IPoolManager(POOL_MANAGER).sync(currencyIn);
                _safeTransfer(currencyIn, POOL_MANAGER, amountToPay);
                IPoolManager(POOL_MANAGER).settle();
            }
        }

        if (amountToTake > 0) {
            IPoolManager(POOL_MANAGER).take(currencyOut, address(this), amountToTake);
        }

        return abi.encode(amountToTake);
    }

    // -------------------------------------------------------------------------
    // Guard State Read Helper (Gas-optimized low-level staticcall)
    // -------------------------------------------------------------------------

    /// @dev Reads pool state via read-only staticcall and verifies it falls within [lo, hi].
    ///      Returns (false, 0) if staticcall fails or returns insufficient data.
    function _checkGuard(PoolGuard calldata g) internal view returns (bool satisfied, uint256 observed) {
        uint8 kind = g.kind;
        address target = g.target;
        uint256 lo = g.lo;
        uint256 hi = g.hi;

        if (kind == GUARD_KIND_V2) {
            uint8 which = g.which;
            bool ok;
            assembly {
                let ptr := mload(0x40)
                mstore(ptr, 0x0902f1ac00000000000000000000000000000000000000000000000000000000)
                ok := staticcall(gas(), target, ptr, 4, ptr, 96)
                if and(ok, gt(returndatasize(), 95)) {
                    let off := mul(which, 32)
                    observed := and(mload(add(ptr, off)), 0xffffffffffffffffffffffffffff)
                }
                if or(iszero(ok), lt(returndatasize(), 96)) {
                    ok := 0
                    observed := 0
                }
            }
            if (!ok) return (false, 0);
        } else if (kind == GUARD_KIND_V3) {
            bool ok;
            assembly {
                let ptr := mload(0x40)
                mstore(ptr, 0x3850c7bd00000000000000000000000000000000000000000000000000000000)
                ok := staticcall(gas(), target, ptr, 4, ptr, 32)
                if and(ok, gt(returndatasize(), 31)) {
                    observed := and(mload(ptr), 0xffffffffffffffffffffffffffffffffffffffff)
                }
                if or(iszero(ok), lt(returndatasize(), 32)) {
                    ok := 0
                    observed := 0
                }
            }
            if (!ok) return (false, 0);
        } else {
            // GUARD_KIND_V4
            bytes32 pId = g.poolId;
            bytes32 slot;
            bool ok;
            assembly {
                let ptr := mload(0x40)
                mstore(ptr, pId)
                mstore(add(ptr, 32), 6) // POOLS_SLOT = 6
                slot := keccak256(ptr, 64)

                mstore(ptr, 0x1e2eaeaf00000000000000000000000000000000000000000000000000000000)
                mstore(add(ptr, 4), slot)
                ok := staticcall(gas(), target, ptr, 36, ptr, 32)
                if and(ok, gt(returndatasize(), 31)) {
                    observed := and(mload(ptr), 0xffffffffffffffffffffffffffffffffffffffff)
                }
                if or(iszero(ok), lt(returndatasize(), 32)) {
                    ok := 0
                    observed := 0
                }
            }
            if (!ok) return (false, 0);
        }

        if (observed >= lo && observed <= hi) {
            return (true, observed);
        } else {
            return (false, observed);
        }
    }

    // -------------------------------------------------------------------------
    // Internal Leg Dispatch & Decoding Helpers
    // -------------------------------------------------------------------------

    function _isV4Leg(bytes memory legData) internal pure returns (bool) {
        return legData.length >= 160;
    }

    function _isV2Leg(bytes memory legData) internal pure returns (bool) {
        return legData.length == 96;
    }

    function _decodeV3Pool(bytes memory legData) internal pure returns (address) {
        if (legData.length == 20) {
            address pool;
            assembly {
                pool := shr(96, mload(add(legData, 32)))
            }
            return pool;
        } else if (legData.length == 32) {
            return abi.decode(legData, (address));
        }
        revert("INVALID_V3_LEG_LENGTH");
    }

    function _decodeV2Leg(bytes memory legData) internal pure returns (address pair, uint16 feeBps) {
        (uint8 kind, address p, uint16 f) = abi.decode(legData, (uint8, address, uint16));
        require(kind == LEG_KIND_V2, "INVALID_V2_LEG_KIND");
        require(f < V2_FEE_BPS_DENOMINATOR, "INVALID_V2_FEE_BPS");
        return (p, f);
    }

    function _extractLegTarget(bytes calldata legData) internal pure returns (address pool, bytes32 poolId, bool isV4) {
        uint256 len = legData.length;
        if (len >= 160) {
            poolId = keccak256(legData);
            isV4 = true;
        } else if (len == 96) {
            uint256 kind;
            uint256 pairVal;
            uint256 feeBps;
            assembly {
                let off := legData.offset
                kind := calldataload(off)
                pairVal := calldataload(add(off, 32))
                feeBps := calldataload(add(off, 64))
            }
            require(kind == LEG_KIND_V2, "INVALID_V2_LEG_KIND");
            require(feeBps < V2_FEE_BPS_DENOMINATOR, "INVALID_V2_FEE_BPS");
            pool = address(uint160(pairVal));
        } else if (len == 20) {
            assembly {
                pool := shr(96, calldataload(legData.offset))
            }
        } else if (len == 32) {
            assembly {
                pool := calldataload(legData.offset)
            }
        } else {
            revert("INVALID_V3_LEG_LENGTH");
        }
    }

    function _prepareTokenIn(address poolCurrency, address tokenIn, uint256 amountIn) internal {
        if (poolCurrency == address(0)) {
            if (address(this).balance < amountIn) {
                uint256 needed = amountIn - address(this).balance;
                require(IERC20(WETH_ADDR).balanceOf(address(this)) >= needed, "INSUFFICIENT_WETH_FOR_UNWRAP");
                IWETH(WETH_ADDR).withdraw(needed);
            }
        } else if (poolCurrency == WETH_ADDR && tokenIn == address(0)) {
            require(address(this).balance >= amountIn, "INSUFFICIENT_ETH_FOR_WRAP");
            IWETH(WETH_ADDR).deposit{value: amountIn}();
        }
    }

    function _adaptTokenOut(address poolCurrencyOut, address tokenExpected, uint256 amountOut) internal {
        if (poolCurrencyOut == address(0) && tokenExpected == WETH_ADDR) {
            require(address(this).balance >= amountOut, "INSUFFICIENT_ETH_FOR_OUTPUT_WRAP");
            IWETH(WETH_ADDR).deposit{value: amountOut}();
        } else if (poolCurrencyOut == WETH_ADDR && tokenExpected == address(0)) {
            require(IERC20(WETH_ADDR).balanceOf(address(this)) >= amountOut, "INSUFFICIENT_WETH_FOR_OUTPUT_UNWRAP");
            IWETH(WETH_ADDR).withdraw(amountOut);
        } else {
            require(poolCurrencyOut == tokenExpected, "LEG_TOKEN_OUT_MISMATCH");
        }
    }

    function _executeV2Leg(
        bytes memory legData,
        address tokenIn,
        address tokenOutExpected,
        uint256 amountIn
    ) internal returns (uint256 amountOut) {
        (address pair, uint16 feeBps) = _decodeV2Leg(legData);

        address t0 = IUniswapV2Pair(pair).token0();
        address t1 = IUniswapV2Pair(pair).token1();

        _prepareTokenIn(WETH_ADDR, tokenIn, amountIn);

        address effectiveIn = (tokenIn == address(0)) ? WETH_ADDR : tokenIn;
        require(effectiveIn == t0 || effectiveIn == t1, "TOKEN_NOT_IN_V2_PAIR");

        bool zeroForOne = (effectiveIn == t0);
        address v2Out = zeroForOne ? t1 : t0;

        (uint112 reserve0, uint112 reserve1, ) = IUniswapV2Pair(pair).getReserves();
        uint256 reserveIn = zeroForOne ? uint256(reserve0) : uint256(reserve1);
        uint256 reserveOut = zeroForOne ? uint256(reserve1) : uint256(reserve0);
        require(reserveIn > 0 && reserveOut > 0, "V2_ZERO_RESERVES");

        uint256 amountInWithFee = amountIn * (V2_FEE_BPS_DENOMINATOR - feeBps);
        uint256 numerator = amountInWithFee * reserveOut;
        uint256 denominator = (reserveIn * V2_FEE_BPS_DENOMINATOR) + amountInWithFee;
        uint256 expectedOut = denominator == 0 ? 0 : numerator / denominator;
        require(expectedOut > 0, "V2_ZERO_EXPECTED_OUT");

        uint256 balOutBefore = IERC20(v2Out).balanceOf(address(this));
        _safeTransfer(effectiveIn, pair, amountIn);

        uint256 amount0Out = zeroForOne ? 0 : expectedOut;
        uint256 amount1Out = zeroForOne ? expectedOut : 0;

        IUniswapV2Pair(pair).swap(amount0Out, amount1Out, address(this), "");

        uint256 balOutAfter = IERC20(v2Out).balanceOf(address(this));
        uint256 received = balOutAfter > balOutBefore ? balOutAfter - balOutBefore : 0;
        require(received > 0, "V2_ZERO_RECEIVED");

        _adaptTokenOut(v2Out, tokenOutExpected, received);
        return received;
    }

    function _executeLeg(
        bytes memory legData,
        address tokenIn,
        address tokenOutExpected,
        uint256 amountIn
    ) internal returns (uint256 amountOut) {
        if (_isV4Leg(legData)) {
            PoolKey memory key = abi.decode(legData, (PoolKey));

            bool isC0 = (tokenIn == key.currency0) || (key.currency0 == address(0) && tokenIn == WETH_ADDR);
            bool isC1 = (tokenIn == key.currency1) || (key.currency1 == address(0) && tokenIn == WETH_ADDR);
            require(isC0 || isC1, "TOKEN_NOT_IN_V4_KEY");

            address v4In = isC0 ? key.currency0 : key.currency1;
            address v4Out = isC0 ? key.currency1 : key.currency0;

            _prepareTokenIn(v4In, tokenIn, amountIn);

            bytes memory cbData = abi.encode(key, v4In, amountIn);
            _inV4Unlock = true;
            bytes memory ret = IPoolManager(POOL_MANAGER).unlock(cbData);
            _inV4Unlock = false;

            uint256 rawTaken = abi.decode(ret, (uint256));
            require(rawTaken > 0, "V4_ZERO_RECEIVED");
            _adaptTokenOut(v4Out, tokenOutExpected, rawTaken);
            return rawTaken;
        } else if (_isV2Leg(legData)) {
            return _executeV2Leg(legData, tokenIn, tokenOutExpected, amountIn);
        } else {
            address v3Pool = _decodeV3Pool(legData);
            address t0 = IUniswapV3Pool(v3Pool).token0();
            address t1 = IUniswapV3Pool(v3Pool).token1();

            _prepareTokenIn(WETH_ADDR, tokenIn, amountIn);

            address effectiveIn = (tokenIn == address(0)) ? WETH_ADDR : tokenIn;
            require(effectiveIn == t0 || effectiveIn == t1, "TOKEN_NOT_IN_V3_POOL");

            bool zeroForOne = (effectiveIn == t0);
            uint160 limit = zeroForOne ? MIN_SQRT_RATIO : MAX_SQRT_RATIO;
            address v3Out = zeroForOne ? t1 : t0;

            uint256 balOutBefore = IERC20(v3Out).balanceOf(address(this));

            require(_expectedV3Callback == address(0), "CALLBACK_ALREADY_ACTIVE");
            _expectedV3Callback = v3Pool;
            _expectedV3ZeroForOne = zeroForOne;
            _expectedV3TokenIn = effectiveIn;
            _expectedV3MaxPay = amountIn;
            _expectedV3Paid = false;
            IUniswapV3Pool(v3Pool).swap(
                address(this),
                zeroForOne,
                int256(amountIn),
                limit,
                ""
            );
            require(_expectedV3Paid, "V3_CALLBACK_NOT_CALLED");
            _expectedV3Callback = address(0);
            _expectedV3TokenIn = address(0);
            _expectedV3MaxPay = 0;
            _expectedV3Paid = false;

            uint256 balOutAfter = IERC20(v3Out).balanceOf(address(this));
            uint256 received = balOutAfter > balOutBefore ? balOutAfter - balOutBefore : 0;
            require(received > 0, "V3_ZERO_RECEIVED");

            _adaptTokenOut(v3Out, tokenOutExpected, received);
            return received;
        }
    }

    // -------------------------------------------------------------------------
    // Internal ERC-20 / Balance Helpers
    // -------------------------------------------------------------------------

    function _balanceOf(address token) internal view returns (uint256) {
        return (token == address(0)) ? address(this).balance : IERC20(token).balanceOf(address(this));
    }

    function _safeTransfer(address token, address to, uint256 value) internal {
        (bool success, bytes memory data) = token.call(
            abi.encodeWithSelector(0xa9059cbb, to, value)
        );
        require(success && (data.length == 0 || abi.decode(data, (bool))), "TRANSFER_FAILED");
    }

    function _safeApprove(address token, address spender, uint256 value) internal {
        (bool success, bytes memory data) = token.call(
            abi.encodeWithSelector(0x095ea7b3, spender, value)
        );
        require(success && (data.length == 0 || abi.decode(data, (bool))), "APPROVE_FAILED");
    }
}
