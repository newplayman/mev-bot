// SPDX-License-Identifier: MIT
pragma solidity 0.8.26;

import {IERC20, IWETH, IUniswapV3Pool, IUniswapV2Pair, PoolKey, SwapParams, IPoolManager} from "./ExecSimArbV4.sol";

interface IMorphoBlueV3 { function flashLoan(address token, uint256 assets, bytes calldata data) external; }
interface IMorphoFlashLoanCallbackV3 { function onMorphoFlashLoan(uint256 assets, bytes calldata data) external; }
interface IArbSysV3 { function arbBlockNumber() external view returns (uint256); }

// ============================================================================
// WARNING: UNDEPLOYED_RESEARCH_ONLY
// Minimal Hook Gate Prototype for HOOK-M2 Research Audit.
// Not authorized, audited, or approved for production deployment.
// 0 RPC / 0 Deployment / 0 Signatures / 0 Keys / 0 Production Settings.
// ============================================================================

/// @notice Experimental 2-4 leg executor. Not audited or approved for deployment.
/// @dev UNDEPLOYED_RESEARCH_ONLY: strictly offline research prototype with minimal fail-closed gate.
contract ArbExecutorV3 is IMorphoFlashLoanCallbackV3 {
    address public constant MORPHO_BLUE = 0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010;
    address public constant WETH_ADDR = 0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73;
    address public constant ARBSYS = 0x0000000000000000000000000000000000000064;
    address private constant MODELED_C018_HOOK = 0x08E52564Bad99E05a694b4809F397edcA417A080;
    // C018 historical reference has no verified runtime codehash in S3 snapshot; explicitly disabled placeholder
    bytes32 private constant MODELED_C018_CODEHASH_PLACEHOLDER = bytes32(0);

    // Top5 candidate hooks (audited in S2/S3, currently DISABLED pending dynamic fee/return delta modeling)
    address private constant TOP5_HOOK0_ADDR = 0x048F2DC8a71A0321B5e119Cd577c56d0190920cc;
    address private constant TOP5_HOOK1_ADDR = 0x06a889870C8f83640D6816319f72e2aA579b6080;
    address private constant TOP5_HOOK2_ADDR = 0xC15b155a3094934171A15625d1a80Aba267B6080;
    address private constant TOP5_HOOK3_ADDR = 0xE5e702641Ea86F4ae6cC3cDaeD2B886f976Be044;
    address private constant TOP5_HOOK4_ADDR = 0xB85138cbcAe0F7ddE777138392F44fD0C995d4C0;
    uint160 private constant MIN_SQRT = 4295128740;
    uint160 private constant MAX_SQRT = 1461446703485210103287273052203988822378723970341;
    uint8 private constant V2 = 2;
    uint8 private constant V3 = 3;
    uint8 private constant V4 = 4;

    struct Leg { uint8 venue; address pool; bytes poolKey; address tokenIn; address tokenOut; bool zeroForOne; uint160 sqrtPriceLimitX96; uint256 minOut; }
    struct ArbPlanN { Leg[] legs; address tokenQuote; uint256 amountIn; uint256 minProfit; uint256 deadline; uint256 maxBlockNumber; }
    struct PoolGuard { uint8 legIndex; uint256 lo; uint256 hi; uint8 reserveIndex; }

    address public owner;
    address public pendingOwner;
    bool public paused;
    address public immutable poolManager;
    uint256 private locked = 1;
    bool private inFlash;
    bool private inUnlock;
    address private expectedV3;
    address private expectedV3Token;
    uint256 private expectedV3Amount;
    bool private expectedV3ZeroForOne;
    bool private v3Paid;

    event ArbExecutedN(uint256 legCount, uint256 amountIn, uint256 profit);
    event ArbSkipped(uint8 guardIndex, uint256 observed);
    event OwnershipTransferStarted(address indexed previousOwner, address indexed newOwner);
    event OwnershipTransferred(address indexed previousOwner, address indexed newOwner);
    event Withdrawn(address indexed token, address indexed recipient, uint256 amount);

    modifier onlyOwner() { require(msg.sender == owner, "ONLY_OWNER"); _; }
    modifier whenNotPaused() { require(!paused, "PAUSED"); _; }
    modifier nonReentrant() { require(locked == 1, "REENTRANT"); locked = 2; _; locked = 1; }

    constructor(address poolManager_) {
        require(poolManager_ != address(0), "ZERO_PM");
        owner = msg.sender;
        poolManager = poolManager_;
        emit OwnershipTransferred(address(0), msg.sender);
    }

    receive() external payable {}

    function setPaused(bool value) external onlyOwner { paused = value; }

    function transferOwnership(address newOwner) external onlyOwner {
        require(newOwner != address(0), "ZERO_OWNER");
        pendingOwner = newOwner;
        emit OwnershipTransferStarted(owner, newOwner);
    }

    function acceptOwnership() external {
        require(msg.sender == pendingOwner, "ONLY_PENDING_OWNER");
        address prev = owner;
        owner = pendingOwner;
        pendingOwner = address(0);
        emit OwnershipTransferred(prev, owner);
    }

    function withdraw(address token, uint256 amount) external onlyOwner nonReentrant {
        address recipient = owner;
        uint256 available = _balance(token);
        uint256 toSend = (amount == type(uint256).max) ? available : amount;
        require(toSend <= available, "INSUFFICIENT_BALANCE");

        if (token == address(0)) {
            (bool ok, ) = recipient.call{value: toSend}("");
            require(ok, "ETH_TRANSFER_FAILED");
        } else {
            _safeTransfer(token, recipient, toSend);
        }

        emit Withdrawn(token, recipient, toSend);
    }

    function executeArbN(ArbPlanN calldata p) external onlyOwner whenNotPaused nonReentrant {
        _validate(p);
        _execute(p);
    }

    /// @notice Failed state guard emits ArbSkipped and returns without initiating a loan.
    function executeArbNGuarded(ArbPlanN calldata p, PoolGuard[] calldata guards) external onlyOwner whenNotPaused nonReentrant {
        _validate(p);
        for (uint256 i; i < guards.length; ++i) {
            PoolGuard calldata g = guards[i];
            require(g.legIndex < p.legs.length && g.lo <= g.hi, "BAD_GUARD");
            Leg calldata leg = p.legs[g.legIndex];
            uint256 observed = type(uint256).max;
            bool ok;
            if (leg.venue == V2) {
                require(g.reserveIndex < 2, "BAD_RESERVE_INDEX");
                (bool success, bytes memory data) = leg.pool.staticcall{gas: 30000}(abi.encodeWithSelector(bytes4(0x0902f1ac)));
                if (success && data.length >= 64) {
                    uint256 r0; uint256 r1;
                    assembly { r0 := mload(add(data, 32)) r1 := mload(add(data, 64)) }
                    observed = g.reserveIndex == 0 ? r0 : r1;
                    ok = observed >= g.lo && observed <= g.hi;
                }
            } else if (leg.venue == V3) {
                (bool success, bytes memory data) = leg.pool.staticcall{gas: 30000}(abi.encodeWithSelector(bytes4(0x3850c7bd)));
                if (success && data.length >= 32) {
                    assembly { observed := and(mload(add(data, 32)), 0xffffffffffffffffffffffffffffffffffffffff) }
                    ok = observed >= g.lo && observed <= g.hi;
                }
            } else {
                PoolKey memory key = abi.decode(leg.poolKey, (PoolKey));
                bytes32 slot = keccak256(abi.encode(keccak256(abi.encode(key)), uint256(6)));
                (bool success, bytes memory data) = poolManager.staticcall{gas: 15000}(abi.encodeWithSelector(bytes4(0x1e2eaeaf), slot));
                if (success && data.length >= 32) {
                    assembly { observed := and(mload(add(data, 32)), 0xffffffffffffffffffffffffffffffffffffffff) }
                    ok = observed >= g.lo && observed <= g.hi;
                }
            }
            if (!ok) { emit ArbSkipped(uint8(i), observed); return; }
        }
        _execute(p);
    }

    function _validate(ArbPlanN calldata p) private view {
        uint256 n = p.legs.length;
        require(n >= 2 && n <= 4, "BAD_LEG_COUNT");
        require(p.amountIn > 0, "ZERO_AMOUNT");
        require(block.timestamp <= p.deadline, "EXPIRED");
        require(IArbSysV3(ARBSYS).arbBlockNumber() <= p.maxBlockNumber, "BLOCK_TOO_HIGH");
        require(p.legs[0].tokenIn == p.tokenQuote && p.legs[n-1].tokenOut == p.tokenQuote, "QUOTE_NOT_CLOSED");
        for (uint256 i; i < n; ++i) {
            Leg calldata l = p.legs[i];
            require(l.venue == V2 || l.venue == V3 || l.venue == V4, "BAD_VENUE");
            require(l.pool != address(0) || l.venue == V4, "ZERO_POOL");
            require(l.tokenIn != l.tokenOut, "SAME_TOKEN");
            if (l.venue == V4) {
                PoolKey memory key = abi.decode(l.poolKey, (PoolKey));
                _validateV4HookGate(key.hooks);
            }
            if (i + 1 < n) require(l.tokenOut == p.legs[i+1].tokenIn, "BROKEN_CHAIN");
        }
    }

    /// @notice Minimal hook admission gate: fail-closed on unknown or modified hooks.
    /// @dev Zero-hook (address(0)) is explicitly compatible.
    /// Nonzero hooks require code and verified codehash binding.
    /// All Top5 hooks and C018 currently disabled pending offline full modeling.
    function _validateV4HookGate(address hook) private view {
        if (hook == address(0)) {
            return; // zero-hook explicit compatible branch
        }
        require(hook.code.length > 0, "HOOK_NO_CODE");
        bytes32 expectedHash = _getApprovedHookCodeHash(hook);
        require(expectedHash != bytes32(0), "UNMODELED_HOOK");
        require(hook.codehash == expectedHash, "HOOK_CODEHASH_MISMATCH");
    }

    /// @notice Research registry: returns approved runtime codehash for hook address.
    /// @dev Returns bytes32(0) for unapproved or disabled hooks to trigger fail-closed revert.
    function _getApprovedHookCodeHash(address hook) private pure returns (bytes32) {
        // C018 lacks verified runtime codehash in snapshot; explicitly disabled (fail-closed)
        if (hook == MODELED_C018_HOOK) {
            return MODELED_C018_CODEHASH_PLACEHOLDER;
        }
        // Top5 candidates remain disabled (production_eligible=false) until full math/delta proof
        if (hook == TOP5_HOOK0_ADDR ||
            hook == TOP5_HOOK1_ADDR ||
            hook == TOP5_HOOK2_ADDR ||
            hook == TOP5_HOOK3_ADDR ||
            hook == TOP5_HOOK4_ADDR) {
            return bytes32(0); // Explicitly reject unverified Top5 hooks
        }
        return bytes32(0); // Fail-closed default rejection for all unknown hooks
    }

    function _execute(ArbPlanN calldata p) private {
        uint256 beforeBal = _balance(p.tokenQuote);
        address borrowedToken = p.tokenQuote == address(0) ? WETH_ADDR : p.tokenQuote;
        inFlash = true;
        IMorphoBlueV3(MORPHO_BLUE).flashLoan(borrowedToken, p.amountIn, abi.encode(p));
        inFlash = false;
        uint256 afterBal = _balance(p.tokenQuote);
        require(afterBal >= beforeBal + p.minProfit, "INSUFFICIENT_PROFIT");
        emit ArbExecutedN(p.legs.length, p.amountIn, afterBal - beforeBal);
    }

    function onMorphoFlashLoan(uint256 assets, bytes calldata data) external override {
        require(msg.sender == MORPHO_BLUE && inFlash, "ONLY_MORPHO");
        ArbPlanN memory p = abi.decode(data, (ArbPlanN));
        require(assets == p.amountIn, "AMOUNT_MISMATCH");
        if (p.tokenQuote == address(0) && p.legs[0].venue == V4) {
            IWETH(WETH_ADDR).withdraw(assets);
        }
        bool hasV4;
        for (uint256 i; i < p.legs.length; ++i) {
            if (p.legs[i].venue == V4) hasV4 = true;
        }
        if (hasV4) {
            inUnlock = true;
            IPoolManager(poolManager).unlock(abi.encode(p, assets));
            inUnlock = false;
        } else {
            uint256 amount = assets;
            for (uint256 i; i < p.legs.length; ++i) {
                amount = _runLeg(p.legs[i], amount);
            }
        }
        if (p.tokenQuote == address(0)) {
            IWETH(WETH_ADDR).deposit{value: assets}();
        }
        _safeApprove(flashToken(p.tokenQuote), MORPHO_BLUE, assets);
    }

    function unlockCallback(bytes calldata data) external returns (bytes memory) {
        require(msg.sender == poolManager && inUnlock, "ONLY_ACTIVE_PM");
        (ArbPlanN memory p, uint256 amount) = abi.decode(data, (ArbPlanN, uint256));
        for (uint256 i; i < p.legs.length; ++i) {
            amount = _runLeg(p.legs[i], amount);
        }
        return abi.encode(amount);
    }

    function _runLeg(Leg memory l, uint256 amount) private returns (uint256 out) {
        address balanceOutToken = l.tokenOut == address(0) && l.venue != V4 ? WETH_ADDR : l.tokenOut;
        uint256 beforeOut = _balance(balanceOutToken);
        if (l.tokenIn == address(0) && l.venue != V4) {
            uint256 wethBal = IERC20(WETH_ADDR).balanceOf(address(this));
            if (wethBal < amount) {
                uint256 need = amount - wethBal;
                require(address(this).balance >= need, "ETH_INPUT_SHORT");
                IWETH(WETH_ADDR).deposit{value: need}();
            }
        }
        if (l.venue == V2) {
            uint24 feeBps = abi.decode(l.poolKey, (uint24));
            require(feeBps < 10000, "BAD_FEE");
            address t0 = IUniswapV2Pair(l.pool).token0();
            address t1 = IUniswapV2Pair(l.pool).token1();
            address effectiveIn = l.tokenIn == address(0) ? WETH_ADDR : l.tokenIn;
            address effectiveOut = l.tokenOut == address(0) ? WETH_ADDR : l.tokenOut;
            require(effectiveIn == (l.zeroForOne ? t0 : t1) && effectiveOut == (l.zeroForOne ? t1 : t0), "V2_TOKEN");
            (uint112 r0, uint112 r1,) = IUniswapV2Pair(l.pool).getReserves();
            uint256 rin = l.zeroForOne ? r0 : r1;
            uint256 rout = l.zeroForOne ? r1 : r0;
            uint256 withFee = amount * (10000 - feeBps);
            uint256 expected = (withFee * rout) / (rin * 10000 + withFee);
            require(expected > 0 && amount <= uint256(type(int256).max), "V2_AMOUNT_RANGE");
            _safeTransfer(effectiveIn, l.pool, amount);
            IUniswapV2Pair(l.pool).swap(l.zeroForOne ? 0 : expected, l.zeroForOne ? expected : 0, address(this), "");
        } else if (l.venue == V3) {
            address t0 = IUniswapV3Pool(l.pool).token0();
            address t1 = IUniswapV3Pool(l.pool).token1();
            address effectiveIn = l.tokenIn == address(0) ? WETH_ADDR : l.tokenIn;
            address effectiveOut = l.tokenOut == address(0) ? WETH_ADDR : l.tokenOut;
            require(effectiveIn == (l.zeroForOne ? t0 : t1) && effectiveOut == (l.zeroForOne ? t1 : t0), "V3_DIRECTION");
            require(amount <= uint256(type(int256).max), "V3_AMOUNT_RANGE");
            expectedV3 = l.pool;
            expectedV3Token = effectiveIn;
            expectedV3Amount = amount;
            expectedV3ZeroForOne = l.zeroForOne;
            v3Paid = false;
            uint160 limit = l.sqrtPriceLimitX96 == 0 ? (l.zeroForOne ? MIN_SQRT : MAX_SQRT) : l.sqrtPriceLimitX96;
            IUniswapV3Pool(l.pool).swap(address(this), l.zeroForOne, int256(amount), limit, "");
            require(v3Paid, "V3_NO_CALLBACK");
            expectedV3 = address(0);
            expectedV3Amount = 0;
        } else {
            PoolKey memory key = abi.decode(l.poolKey, (PoolKey));
            require(
                l.tokenIn == (l.zeroForOne ? key.currency0 : key.currency1) &&
                l.tokenOut == (l.zeroForOne ? key.currency1 : key.currency0),
                "V4_DIRECTION"
            );
            require(amount <= uint256(type(int256).max), "V4_AMOUNT_RANGE");
            SwapParams memory params = SwapParams(l.zeroForOne, -int256(amount), l.sqrtPriceLimitX96 == 0 ? (l.zeroForOne ? MIN_SQRT : MAX_SQRT) : l.sqrtPriceLimitX96);
            int256 delta = IPoolManager(poolManager).swap(key, params, "");
            int128 d0; int128 d1;
            assembly { d0 := sar(128, delta) d1 := signextend(15, delta) }
            int128 di = l.zeroForOne ? d0 : d1;
            int128 dout = l.zeroForOne ? d1 : d0;
            require(di < 0, "V4_DELTA");
            uint256 payAmount = uint256(uint128(-di));
            require(payAmount <= _balance(l.tokenIn) && dout > 0, "V4_DELTA");
            if (l.tokenIn == address(0)) {
                IPoolManager(poolManager).settle{value: payAmount}();
            } else {
                IPoolManager(poolManager).sync(l.tokenIn);
                _safeTransfer(l.tokenIn, poolManager, payAmount);
                IPoolManager(poolManager).settle();
            }
            IPoolManager(poolManager).take(l.tokenOut, address(this), uint256(uint128(dout)));
        }
        uint256 afterOut = _balance(balanceOutToken);
        out = afterOut > beforeOut ? afterOut - beforeOut : 0;
        require(out > 0, "ZERO_LEG_OUTPUT");
        require(out >= l.minOut, "MIN_OUT");
        // V2/V3 pools use WETH when plan legs use native ETH. Convert only at the leg boundary.
        if (l.tokenOut == address(0) && l.venue != V4) {
            IWETH(WETH_ADDR).withdraw(out);
        }
    }

    function _handleV3Callback(int256 a0, int256 a1) private {
        require(msg.sender == expectedV3 && expectedV3 != address(0), "UNEXPECTED_V3_POOL");
        int256 pay = expectedV3ZeroForOne ? a0 : a1;
        int256 other = expectedV3ZeroForOne ? a1 : a0;
        require(pay > 0 && uint256(pay) <= expectedV3Amount && other <= 0, "V3_DELTA");
        require(_balance(expectedV3Token) >= uint256(pay), "INSUFFICIENT_V3_PAY_BALANCE");
        expectedV3Amount = 0;
        v3Paid = true;
        _safeTransfer(expectedV3Token, msg.sender, uint256(pay));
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
        require(msg.sender == expectedV3 && expectedV3 != address(0), "UNEXPECTED_V3_POOL");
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

    function _balance(address token) private view returns (uint256) {
        return token == address(0) ? address(this).balance : IERC20(token).balanceOf(address(this));
    }

    function flashToken(address token) private pure returns (address) {
        return token == address(0) ? WETH_ADDR : token;
    }

    function _safeTransfer(address token, address to, uint256 value) private {
        (bool ok, bytes memory d) = token.call(abi.encodeWithSelector(0xa9059cbb, to, value));
        require(ok && (d.length == 0 || abi.decode(d, (bool))), "TRANSFER_FAILED");
    }

    function _safeApprove(address token, address to, uint256 value) private {
        (bool ok, bytes memory d) = token.call(abi.encodeWithSelector(0x095ea7b3, to, value));
        require(ok && (d.length == 0 || abi.decode(d, (bool))), "APPROVE_FAILED");
    }
}
